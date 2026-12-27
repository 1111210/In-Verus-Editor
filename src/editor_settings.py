"""编辑器全局设置：视图、音效、快捷键与测试谱面。

这些设置随程序保存，独立于谱面文件，不属于谱面的可序列化数据模型。
``Chart.settings`` 可以引用同一份设置对象；应用内部通过
``EditorApp.editor_settings`` 或 ``ViewState.settings`` 访问。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict

import config
from metronome import (
    HIT_KINDS,
    METRONOME_MODES,
    MODE_OFF,
    default_hit_sounds,
    normalize_hit_sounds,
)
from shortcuts import normalize_shortcuts


def _number_setting(
    value: object,
    default: float,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    number = config.finite_number(value)
    if number is None:
        return float(default)
    if minimum is not None and number < minimum:
        return float(default)
    if maximum is not None and number > maximum:
        return float(default)
    return float(number)


def _int_setting(value: object, default: int, minimum: int, maximum: int) -> int:
    number = config.strict_int(value)
    if number is None or number < minimum or number > maximum:
        return int(default)
    return int(number)


def normalize_split_ratio(value: object) -> float:
    """把 6K 区域占比规整为可安全保存和恢复的有限小数。"""
    ratio = config.finite_number(value)
    if ratio is None:
        return config.SPLIT_6K_RATIO
    return min(config.SPLIT_RATIO_MAX, max(config.SPLIT_RATIO_MIN, ratio))


def normalize_focus_layer(value: object) -> str:
    """把焦点图层规整为受支持的取值；未知值回落到全部。"""
    if isinstance(value, str) and value in config.FOCUS_ORDER:
        return value
    return config.DEFAULT_FOCUS_LAYER


def normalize_opacity(value: object, default: float) -> float:
    """把填充不透明度规整为 0..1 的有限小数。"""
    opacity = config.finite_number(value)
    if opacity is None:
        return float(default)
    return min(1.0, max(0.0, opacity))


def normalize_lane_count_mode(value: object) -> str:
    """把轨道数选项规整为受支持的取值；未知值回落到默认的 6K。"""
    if isinstance(value, str) and value in config.LANE_COUNT_MODES:
        return value
    return config.DEFAULT_LANE_COUNT_MODE


def normalize_test_player_path(value: object) -> str:
    """把播放器程序路径规整为规范绝对路径；空值表示尚未配置。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text:
        return ""
    try:
        expanded = os.path.expandvars(os.path.expanduser(text))
        return os.path.normpath(os.path.abspath(expanded))
    except (OSError, ValueError):
        return text


@dataclass
class EditorSettings:
    """全局“其他设置”。"""

    zoom_seconds: float = config.DEFAULT_ZOOM_SECONDS
    grid_division: int = config.DEFAULT_GRID_DIVISION
    horizontal_divisions: int = config.DEFAULT_HORIZONTAL_DIVISIONS
    split_ratio: float = config.SPLIT_6K_RATIO
    overlay_split_ratio: float = config.SPLIT_6K_RATIO
    audio_latency_ms: float = config.DEFAULT_AUDIO_LATENCY_MS
    metronome: str = MODE_OFF
    hit_sounds: Dict[str, bool] = field(default_factory=default_hit_sounds)
    side_lane_highlight: bool = False
    show_past_notes: bool = False
    ignore_speed_groups: bool = False
    lane_count_mode: str = config.DEFAULT_LANE_COUNT_MODE
    overlay_view: bool = False
    focus_layer: str = config.DEFAULT_FOCUS_LAYER
    region_opacity: float = config.DEFAULT_REGION_OPACITY
    forbidden_opacity: float = config.DEFAULT_FORBIDDEN_OPACITY
    temporary_lane_highlight: bool = False
    invert_wheel_scroll: bool = False
    invert_wheel_zoom: bool = False
    music_volume: float = config.DEFAULT_MUSIC_VOLUME
    metronome_volume: float = config.DEFAULT_METRONOME_VOLUME
    hit_volume: float = config.DEFAULT_HIT_VOLUME
    shortcuts: Dict[str, str] = field(default_factory=lambda: normalize_shortcuts(None))
    last_chart_path: str = ""
    test_player_path: str = ""

    def normalize(self) -> None:
        defaults = type(self)()
        zoom = config.finite_number(self.zoom_seconds)
        if zoom is None:
            zoom = defaults.zoom_seconds
        self.zoom_seconds = min(config.ZOOM_MAX_SECONDS, max(config.ZOOM_MIN_SECONDS, zoom))
        grid_division = config.strict_int(self.grid_division)
        if grid_division is None or grid_division > config.GRID_DIVISION_MAX:
            grid_division = defaults.grid_division
        self.grid_division = max(config.GRID_DIVISION_MIN, grid_division)
        horizontal_divisions = config.strict_int(self.horizontal_divisions)
        if (
            horizontal_divisions is None
            or horizontal_divisions > config.HORIZONTAL_DIVISIONS_MAX
        ):
            horizontal_divisions = defaults.horizontal_divisions
        self.horizontal_divisions = max(0, horizontal_divisions)
        self.split_ratio = normalize_split_ratio(self.split_ratio)
        self.overlay_split_ratio = normalize_split_ratio(self.overlay_split_ratio)
        latency = config.finite_number(self.audio_latency_ms)
        if latency is None:
            latency = defaults.audio_latency_ms
        self.audio_latency_ms = min(
            config.AUDIO_LATENCY_MAX_MS,
            max(config.AUDIO_LATENCY_MIN_MS, latency),
        )
        if not isinstance(self.metronome, str) or self.metronome not in METRONOME_MODES:
            self.metronome = MODE_OFF
        self.hit_sounds = normalize_hit_sounds(self.hit_sounds)
        for name in (
            "side_lane_highlight",
            "show_past_notes",
            "ignore_speed_groups",
            "overlay_view",
            "temporary_lane_highlight",
            "invert_wheel_scroll",
            "invert_wheel_zoom",
        ):
            if not isinstance(getattr(self, name), bool):
                setattr(self, name, getattr(defaults, name))
        self.lane_count_mode = normalize_lane_count_mode(self.lane_count_mode)
        self.focus_layer = normalize_focus_layer(self.focus_layer)
        self.region_opacity = normalize_opacity(
            self.region_opacity, config.DEFAULT_REGION_OPACITY
        )
        self.forbidden_opacity = normalize_opacity(
            self.forbidden_opacity, config.DEFAULT_FORBIDDEN_OPACITY
        )
        for name in ("music_volume", "metronome_volume", "hit_volume"):
            volume = config.finite_number(getattr(self, name))
            if volume is None:
                volume = getattr(defaults, name)
            setattr(self, name, max(0.0, min(1.0, volume)))
        self.shortcuts = normalize_shortcuts(self.shortcuts)
        if isinstance(self.last_chart_path, str):
            self.last_chart_path = self.last_chart_path.strip()
        else:
            self.last_chart_path = defaults.last_chart_path
        self.test_player_path = normalize_test_player_path(self.test_player_path)

    @property
    def horizontal_grid_enabled(self) -> bool:
        return self.horizontal_divisions > 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "zoom_seconds": self.zoom_seconds,
            "grid_division": self.grid_division,
            "horizontal_divisions": self.horizontal_divisions,
            "split_ratio": self.split_ratio,
            "overlay_split_ratio": self.overlay_split_ratio,
            "audio_latency_ms": self.audio_latency_ms,
            "metronome": self.metronome,
            "hit_sounds": {
                kind: bool(self.hit_sounds.get(kind, False)) for kind in HIT_KINDS
            },
            "side_lane_highlight": bool(self.side_lane_highlight),
            "show_past_notes": bool(self.show_past_notes),
            "ignore_speed_groups": bool(self.ignore_speed_groups),
            "lane_count_mode": self.lane_count_mode,
            "overlay_view": bool(self.overlay_view),
            "focus_layer": self.focus_layer,
            "region_opacity": self.region_opacity,
            "forbidden_opacity": self.forbidden_opacity,
            "temporary_lane_highlight": bool(self.temporary_lane_highlight),
            "invert_wheel_scroll": bool(self.invert_wheel_scroll),
            "invert_wheel_zoom": bool(self.invert_wheel_zoom),
            "music_volume": self.music_volume,
            "metronome_volume": self.metronome_volume,
            "hit_volume": self.hit_volume,
            "shortcuts": dict(self.shortcuts),
            "last_chart_path": self.last_chart_path,
            "test_player_path": self.test_player_path,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "EditorSettings":
        data = data if isinstance(data, dict) else {}
        defaults = cls()
        raw_hit_enabled = data.get("hit_enabled", True)
        legacy_hit_enabled = (
            raw_hit_enabled if isinstance(raw_hit_enabled, bool) else True
        )
        legacy_split_ratio = _number_setting(
            data.get("split_ratio", config.SPLIT_6K_RATIO),
            config.SPLIT_6K_RATIO,
            config.SPLIT_RATIO_MIN,
            config.SPLIT_RATIO_MAX,
        )
        obj = cls(
            zoom_seconds=_number_setting(
                data.get("zoom_seconds", defaults.zoom_seconds),
                defaults.zoom_seconds,
                config.ZOOM_MIN_SECONDS,
                config.ZOOM_MAX_SECONDS,
            ),
            grid_division=_int_setting(
                data.get("grid_division", defaults.grid_division),
                defaults.grid_division,
                config.GRID_DIVISION_MIN,
                config.GRID_DIVISION_MAX,
            ),
            horizontal_divisions=_int_setting(
                data.get("horizontal_divisions", defaults.horizontal_divisions),
                defaults.horizontal_divisions,
                0,
                config.HORIZONTAL_DIVISIONS_MAX,
            ),
            split_ratio=legacy_split_ratio,
            # 旧设置只有一个分栏占比：首次读取时叠加视图沿用该值，
            # 之后两种视图各自独立保存。
            overlay_split_ratio=_number_setting(
                data.get("overlay_split_ratio", legacy_split_ratio),
                config.SPLIT_6K_RATIO,
                config.SPLIT_RATIO_MIN,
                config.SPLIT_RATIO_MAX,
            ),
            audio_latency_ms=_number_setting(
                data.get("audio_latency_ms", defaults.audio_latency_ms),
                defaults.audio_latency_ms,
                config.AUDIO_LATENCY_MIN_MS,
                config.AUDIO_LATENCY_MAX_MS,
            ),
            metronome=data.get("metronome", defaults.metronome),
            hit_sounds=normalize_hit_sounds(data.get("hit_sounds"), legacy_hit_enabled),
            side_lane_highlight=data.get(
                "side_lane_highlight", defaults.side_lane_highlight
            ),
            show_past_notes=data.get("show_past_notes", defaults.show_past_notes),
            ignore_speed_groups=data.get(
                "ignore_speed_groups", defaults.ignore_speed_groups
            ),
            lane_count_mode=data.get("lane_count_mode", defaults.lane_count_mode),
            overlay_view=data.get("overlay_view", defaults.overlay_view),
            focus_layer=data.get("focus_layer", defaults.focus_layer),
            region_opacity=_number_setting(
                data.get("region_opacity", defaults.region_opacity),
                defaults.region_opacity,
                0.0,
                1.0,
            ),
            forbidden_opacity=_number_setting(
                data.get("forbidden_opacity", defaults.forbidden_opacity),
                defaults.forbidden_opacity,
                0.0,
                1.0,
            ),
            temporary_lane_highlight=data.get(
                "temporary_lane_highlight", defaults.temporary_lane_highlight
            ),
            invert_wheel_scroll=data.get(
                "invert_wheel_scroll", defaults.invert_wheel_scroll
            ),
            invert_wheel_zoom=data.get(
                "invert_wheel_zoom", defaults.invert_wheel_zoom
            ),
            music_volume=_number_setting(
                data.get("music_volume", defaults.music_volume),
                defaults.music_volume,
                0.0,
                1.0,
            ),
            metronome_volume=_number_setting(
                data.get("metronome_volume", defaults.metronome_volume),
                defaults.metronome_volume,
                0.0,
                1.0,
            ),
            hit_volume=_number_setting(
                data.get("hit_volume", defaults.hit_volume),
                defaults.hit_volume,
                0.0,
                1.0,
            ),
            shortcuts=data.get("shortcuts"),
            last_chart_path=data.get("last_chart_path", defaults.last_chart_path),
            test_player_path=data.get("test_player_path", defaults.test_player_path),
        )
        obj.normalize()
        return obj
