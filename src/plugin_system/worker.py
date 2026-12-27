"""插件工作进程：由主程序以隐藏参数启动，不创建任何 Tk 窗口。"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import sys
import traceback
from collections.abc import Mapping
from types import ModuleType
from typing import Any, Optional, Sequence

from . import API_VERSION
from .sdk import PluginChart


def _run_handler(request: Mapping[str, Any]) -> Any:
    if request.get("api_version") != API_VERSION:
        raise ValueError(f"不支持的插件接口版本：{request.get('api_version')!r}")
    plugin_dir = request.get("plugin_dir")
    entry = request.get("entry")
    handler_name = request.get("handler")
    snapshot = request.get("snapshot")
    params = request.get("params", {})
    if not all(isinstance(value, str) and value for value in (plugin_dir, entry, handler_name)):
        raise ValueError("调用请求缺少插件目录、入口文件或处理函数。")
    if not isinstance(plugin_dir, str) or not isinstance(entry, str) or not isinstance(handler_name, str):
        raise ValueError("插件调用信息类型错误。")
    if not isinstance(snapshot, Mapping) or not isinstance(params, Mapping):
        raise ValueError("调用请求缺少谱面快照或参数对象。")

    root = os.path.realpath(plugin_dir)
    entry_path = os.path.realpath(os.path.join(root, entry))
    try:
        inside = os.path.commonpath((root, entry_path)) == root
    except ValueError:
        inside = False
    if not inside or not os.path.isfile(entry_path):
        raise ValueError("插件入口必须位于插件目录内。")
    os.chdir(root)
    if root not in sys.path:
        sys.path.insert(0, root)

    module_name = "_inverus_plugin_entry"
    spec = importlib.util.spec_from_file_location(module_name, entry_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载插件入口：{entry}")
    module: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    handler = getattr(module, handler_name, None)
    if not callable(handler):
        raise AttributeError(f"插件入口没有可调用的函数：{handler_name}")
    chart = PluginChart(snapshot)
    inspect.signature(handler).bind(chart, **dict(params))
    return handler(chart, **dict(params))


def _write_response(path: str, payload: Mapping[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        return 2
    request_path, response_path = args
    try:
        with open(request_path, "r", encoding="utf-8") as handle:
            request = json.load(handle)
        if not isinstance(request, Mapping):
            raise ValueError("插件请求必须是对象。")
        result = _run_handler(request)
        payload: dict[str, Any] = {"ok": True, "changes": result}
        # 提前检查能否序列化，序列化错误也作为插件执行异常返回。
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except BaseException as exc:
        payload = {
            "ok": False,
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            },
        }
    try:
        _write_response(response_path, payload)
    except BaseException:
        try:
            sys.stderr.write(
                "插件工作进程无法写入响应文件：\n" + traceback.format_exc()
            )
            sys.stderr.flush()
        except BaseException:
            # 标准错误也不可用时已没有其他诊断通道，退出码仍会让宿主报告失败。
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
