"""插件发现：只扫描插件目录并解析清单，不在主进程导入插件代码。"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from settings_store import app_dir

from .errors import PluginError, STAGE_MANIFEST
from .manifest import FunctionSpec, LoadedPlugin, load_plugin


ENV_PLUGINS_DIR = "INVERUS_PLUGINS_DIR"


def default_plugins_dir() -> str:
    override = os.environ.get(ENV_PLUGINS_DIR)
    if override:
        return os.path.abspath(override)
    return os.path.join(app_dir(), "plugins")


@dataclass(frozen=True)
class PluginLoadError:
    folder: str
    error: PluginError


class PluginRegistry:
    def __init__(self, root: Optional[str] = None) -> None:
        self.root = os.path.abspath(root or default_plugins_dir())
        self.plugins: tuple[LoadedPlugin, ...] = ()
        self.errors: tuple[PluginLoadError, ...] = ()
        self.reload()

    def reload(self) -> None:
        loaded: list[LoadedPlugin] = []
        errors: list[PluginLoadError] = []
        if os.path.isdir(self.root):
            try:
                names = sorted(os.listdir(self.root))
            except OSError as exc:
                names = []
                errors.append(
                    PluginLoadError(
                        os.path.basename(self.root),
                        PluginError(STAGE_MANIFEST, f"无法读取插件目录：{exc}", str(exc)),
                    )
                )
            for name in names:
                folder = os.path.join(self.root, name)
                if name.startswith(".") or name == "__pycache__" or not os.path.isdir(folder):
                    continue
                try:
                    loaded.append(load_plugin(Path(folder)))
                except PluginError as exc:
                    errors.append(PluginLoadError(name, exc))
                except Exception as exc:  # 清单解析不应让主程序启动失败
                    errors.append(
                        PluginLoadError(
                            name,
                            PluginError(
                                STAGE_MANIFEST,
                                f"读取插件清单时发生异常：{exc}",
                                repr(exc),
                            ),
                        )
                    )

        counts = Counter(plugin.manifest.id for plugin in loaded)
        duplicates = {plugin_id for plugin_id, count in counts.items() if count > 1}
        if duplicates:
            valid = []
            for plugin in loaded:
                if plugin.manifest.id in duplicates:
                    folders = "、".join(
                        os.path.basename(other.directory)
                        for other in loaded
                        if other.manifest.id == plugin.manifest.id
                    )
                    errors.append(
                        PluginLoadError(
                            os.path.basename(plugin.directory),
                            PluginError(
                                STAGE_MANIFEST,
                                f"插件 id {plugin.manifest.id!r} 重复：{folders}。",
                            ),
                        )
                    )
                else:
                    valid.append(plugin)
            loaded = valid

        self.plugins = tuple(
            sorted(loaded, key=lambda item: (item.manifest.name.casefold(), item.manifest.id))
        )
        self.errors = tuple(errors)

    def get(self, plugin_id: str, function_id: str) -> Optional[tuple[LoadedPlugin, FunctionSpec]]:
        for plugin in self.plugins:
            if plugin.manifest.id != plugin_id:
                continue
            function = plugin.function(function_id)
            if function is not None:
                return plugin, function
        return None
