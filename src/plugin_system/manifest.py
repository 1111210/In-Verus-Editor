"""插件清单：解析并校验 plugin.json，不让清单错误影响编辑器启动。"""

from __future__ import annotations

import json
import keyword
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from . import API_VERSION, MANIFEST_VERSION
from .errors import PluginError, STAGE_MANIFEST
from .parameters import ParamSpec, _check_keys, _is_int, _parse_param, _text


_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


@dataclass(frozen=True)
class FunctionSpec:
    id: str
    label: str
    handler: str
    params: Sequence[ParamSpec] = ()
    selection_min: int = 0
    selection_max: Optional[int] = None


@dataclass(frozen=True)
class PluginManifest:
    manifest_version: int
    api_version: int
    id: str
    name: str
    version: str
    author: str
    entry: str
    functions: Sequence[FunctionSpec]


@dataclass(frozen=True)
class LoadedPlugin:
    manifest: PluginManifest
    directory: str
    entry_path: str

    def function(self, function_id: str) -> Optional[FunctionSpec]:
        return next(
            (item for item in self.manifest.functions if item.id == function_id),
            None,
        )


def _fail(message: str, details: str = "") -> PluginError:
    return PluginError(STAGE_MANIFEST, message, details)


def _parse_selection(raw: Any, function_prefix: str) -> tuple[int, Optional[int]]:
    if raw is None:
        return 0, None
    if not isinstance(raw, Mapping):
        raise _fail(f"{function_prefix} 的 selection 必须是对象。")
    _check_keys(raw, set(), {"min", "max"}, f"{function_prefix} 的 selection")
    minimum = raw.get("min", 0)
    maximum = raw.get("max")
    if not _is_int(minimum) or minimum < 0:
        raise _fail(f"{function_prefix} 的 selection.min 必须是非负整数。")
    if maximum is not None and (not _is_int(maximum) or maximum < minimum):
        raise _fail(f"{function_prefix} 的 selection.max 必须是不小于 min 的整数。")
    return int(minimum), None if maximum is None else int(maximum)


def _parse_function(raw: Any, function_prefix: str) -> FunctionSpec:
    if not isinstance(raw, Mapping):
        raise _fail(f"{function_prefix} 必须是对象。")
    _check_keys(
        raw,
        {"id", "label", "handler"},
        {"params", "selection"},
        function_prefix,
    )
    function_id = _text(raw.get("id"), f"{function_prefix} 的 id ")
    if not _TOKEN_RE.fullmatch(function_id):
        raise _fail(f"{function_prefix} 的 id 含有不支持的字符。")
    label = _text(raw.get("label"), f"{function_prefix} 的 label ")
    handler = _text(raw.get("handler"), f"{function_prefix} 的 handler ")
    if not handler.isidentifier() or keyword.iskeyword(handler) or handler == "chart":
        raise _fail(f"{function_prefix} 的 handler 不是可用的函数名。")
    selection_min, selection_max = _parse_selection(raw.get("selection"), function_prefix)

    raw_params = raw.get("params", [])
    if not isinstance(raw_params, list):
        raise _fail(f"{function_prefix} 的 params 必须是数组。")
    params = []
    seen_names = set()
    for param_raw in raw_params:
        spec = _parse_param(param_raw, function_prefix)
        if spec.name in seen_names:
            raise _fail(f"{function_prefix} 的参数名 {spec.name!r} 重复。")
        seen_names.add(spec.name)
        params.append(spec)
    return FunctionSpec(
        id=function_id,
        label=label,
        handler=handler,
        params=tuple(params),
        selection_min=selection_min,
        selection_max=selection_max,
    )


def parse_manifest(data: Any, directory: Path) -> LoadedPlugin:
    """校验已读入的清单对象，并定位仍位于插件目录内的入口文件。"""

    if not isinstance(data, Mapping):
        raise _fail("plugin.json 的根节点必须是对象。")
    _check_keys(
        data,
        {"manifest_version", "api_version", "id", "name", "version", "functions"},
        {"author", "entry"},
        "plugin.json ",
    )
    if data.get("manifest_version") != MANIFEST_VERSION:
        raise _fail(
            f"不支持的清单版本：{data.get('manifest_version')!r}（当前支持 {MANIFEST_VERSION}）。"
        )
    if data.get("api_version") != API_VERSION:
        raise _fail(
            f"不支持的插件接口版本：{data.get('api_version')!r}（当前支持 {API_VERSION}）。"
        )
    plugin_id = _text(data.get("id"), "插件 id ")
    if not _TOKEN_RE.fullmatch(plugin_id):
        raise _fail("插件 id 含有不支持的字符。")
    name = _text(data.get("name"), "插件名称")
    version = _text(data.get("version"), "插件版本")
    author = data.get("author", "")
    if not isinstance(author, str):
        raise _fail("author 必须是字符串。")
    entry = data.get("entry", "main.py")
    if not isinstance(entry, str) or not entry.strip():
        raise _fail("entry 必须是非空相对路径。")

    raw_functions = data.get("functions")
    if not isinstance(raw_functions, list) or not raw_functions:
        raise _fail("functions 必须是非空数组。")
    functions = []
    seen_functions = set()
    for raw_function in raw_functions:
        function = _parse_function(raw_function, "functions ")
        if function.id in seen_functions:
            raise _fail(f"函数 id {function.id!r} 重复。")
        seen_functions.add(function.id)
        functions.append(function)

    root = os.path.realpath(str(directory))
    entry_path = os.path.realpath(os.path.join(root, entry))
    try:
        inside = os.path.commonpath((root, entry_path)) == root
    except ValueError:
        inside = False
    if not inside or entry_path == root:
        raise _fail("entry 必须指向插件目录内的文件。")
    if not os.path.isfile(entry_path):
        raise _fail(f"找不到插件入口文件：{entry}")
    return LoadedPlugin(
        manifest=PluginManifest(
            manifest_version=MANIFEST_VERSION,
            api_version=API_VERSION,
            id=plugin_id,
            name=name,
            version=version,
            author=author,
            entry=entry,
            functions=tuple(functions),
        ),
        directory=root,
        entry_path=entry_path,
    )


def load_plugin(plugin_dir: Path) -> LoadedPlugin:
    """读取并校验一个插件目录；所有失败都转换为带环节的 PluginError。"""

    manifest_path = plugin_dir / "plugin.json"
    try:
        if manifest_path.stat().st_size > 1024 * 1024:
            raise _fail("plugin.json 超过 1 MB 上限。")
        with manifest_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except PluginError:
        raise
    except FileNotFoundError as exc:
        raise _fail("缺少 plugin.json。", str(exc)) from exc
    except (OSError, UnicodeError) as exc:
        raise _fail(f"无法读取 plugin.json：{exc}", str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise _fail(
            f"plugin.json 不是有效的 JSON：第 {exc.lineno} 行第 {exc.colno} 列，{exc.msg}",
            str(exc),
        ) from exc
    return parse_manifest(data, plugin_dir)
