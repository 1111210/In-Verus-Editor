"""全局设置的版本化迁移脚本。

只负责把已读出的设置数据升级到当前版本，不读写文件、不创建界面。
通常设置结构变化时递增当前版本，并追加一条从旧版本到新版本的迁移步骤；
不递增版本的字段清理并入已有迁移。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable, Dict

import config

CURRENT_SETTINGS_VERSION = 3

# 以下常量描述设置版本 2 定型时的结构。已有迁移步骤只依赖这些历史快照；
# 以后新增设置项时递增版本并追加新步骤，不改写旧步骤的数据定义。
_V2_HIT_KINDS = (
    "tap",
    "hold_head",
    "hold_tail",
    "region_head",
    "region_inter",
    "forbidden_head",
    "forbidden_inter",
    "slide",
)
_V2_HIT_DEFAULTS = {
    kind: kind != "hold_tail" for kind in _V2_HIT_KINDS
}


@dataclass(frozen=True)
class SettingsMigration:
    """一次设置读取的迁移结果。"""

    editor: Dict[str, Any]
    version: int
    from_version: int
    migrated: bool
    should_write: bool


def _migrate_lane_count_mode(editor: Dict[str, Any]) -> None:
    """移除旧 9K 模式开关与快捷键，并把旧开关值换算为轨道数选项。"""
    legacy_mode = editor.pop("nine_key_mode", None)
    if "lane_count_mode" not in editor and isinstance(legacy_mode, bool):
        editor["lane_count_mode"] = (
            config.LANE_COUNT_MODE_9K
            if legacy_mode
            else config.LANE_COUNT_MODE_6K
        )
    shortcuts = editor.get("shortcuts")
    if isinstance(shortcuts, dict):
        shortcuts.pop("nine_key", None)


def _v1_to_v2(editor: Dict[str, Any]) -> None:
    """把旧打击音总开关拆为八项开关，保留已有开关值并清理旧 9K 模式字段。"""
    raw_enabled = editor.get("hit_enabled", True)
    legacy_enabled = raw_enabled if isinstance(raw_enabled, bool) else True
    sounds = (
        dict(_V2_HIT_DEFAULTS)
        if legacy_enabled
        else {kind: False for kind in _V2_HIT_KINDS}
    )
    existing = editor.get("hit_sounds")
    if isinstance(existing, dict):
        for kind in _V2_HIT_KINDS:
            if kind in existing and isinstance(existing[kind], bool):
                sounds[kind] = existing[kind]
    editor["hit_sounds"] = sounds
    editor.pop("hit_enabled", None)
    _migrate_lane_count_mode(editor)


def _v2_to_v3(editor: Dict[str, Any]) -> None:
    """加入测试谱面的本机设置：播放器路径留空，倍速沿用编辑器播放设置。"""
    editor.setdefault("test_player_path", "")
    # 测试倍速沿用编辑器播放设置，设置文件中不保留独立字段。
    editor.pop("test_rate", None)


# 键为源版本；每一步只负责升级相邻的一个版本。
_MIGRATIONS: Dict[int, Callable[[Dict[str, Any]], None]] = {
    1: _v1_to_v2,
    2: _v2_to_v3,
}


def _source_version(loaded: Dict[str, Any]) -> int:
    raw = loaded.get("version", 1)
    try:
        version = int(raw)
    except (TypeError, ValueError, OverflowError):
        return 1
    return max(1, version)


def migrate_loaded_settings(loaded: Dict[str, Any]) -> SettingsMigration:
    """迁移已读出的设置外层对象，不修改输入，也不自行写回文件。

    缺少版本或版本早于当前版本时逐步升级；当前或更新版本保持原数据，
    避免旧程序自动改写未来版本写入的设置。
    """
    if not isinstance(loaded, dict):
        loaded = {}
    editor_raw = loaded.get("editor")
    source_version = _source_version(loaded)
    if not isinstance(editor_raw, dict):
        return SettingsMigration({}, source_version, source_version, False, False)
    editor = copy.deepcopy(editor_raw)
    if source_version >= CURRENT_SETTINGS_VERSION:
        return SettingsMigration(editor, source_version, source_version, False, False)
    version = source_version
    while version < CURRENT_SETTINGS_VERSION:
        migrate = _MIGRATIONS.get(version)
        if migrate is None:
            return SettingsMigration(editor, version, source_version, False, False)
        migrate(editor)
        version += 1
    return SettingsMigration(editor, version, source_version, True, True)
