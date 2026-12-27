"""供插件读取的只读谱面快照：使用与内部模型分离的公共数据格式。"""

from __future__ import annotations

from typing import Any, Dict, Iterable

import config
from model.chart import Chart
from model.notes import (
    ForbiddenRegion,
    LaneNote,
    MouseRegion,
    MouseSlide,
    NOTE_FORBIDDEN,
    NOTE_LANE,
    NOTE_REGION,
    NOTE_SLIDE,
    Note,
)

from . import API_VERSION


def note_view(note: Note) -> Dict[str, Any]:
    """把内部物件转换为仅含适用字段的公共字典，未知扩展字段不暴露。"""

    common: Dict[str, Any] = {
        "id": str(note.id),
        "group": int(note.group),
    }
    if isinstance(note, LaneNote):
        return {
            "kind": NOTE_LANE,
            **common,
            "beat_start": float(note.beat_start),
            "beat_end": float(note.beat_end),
            "lane_start": float(note.lane_start),
            "lane_end": float(note.lane_end),
        }
    if isinstance(note, ForbiddenRegion):
        return {
            "kind": NOTE_FORBIDDEN,
            **common,
            "beat_start": float(note.beat_start),
            "beat_end": float(note.beat_end),
            "left": note.left.to_dict(),
            "right": note.right.to_dict(),
        }
    if isinstance(note, MouseRegion):
        return {
            "kind": NOTE_REGION,
            **common,
            "beat_start": float(note.beat_start),
            "beat_end": float(note.beat_end),
            "left": note.left.to_dict(),
            "right": note.right.to_dict(),
        }
    if isinstance(note, MouseSlide):
        return {
            "kind": NOTE_SLIDE,
            **common,
            "beat": float(note.beat),
            "x_start": float(note.x_start),
            "x_end": float(note.x_end),
        }
    raise TypeError(f"不支持的物件类型：{type(note).__name__}")


def chart_snapshot(
    chart: Chart,
    selection: Iterable[str],
    grid_division: int | None = None,
) -> Dict[str, Any]:
    """生成可 JSON 序列化的谱面级数据、选中物件、未选中物件与当前时间网格。

    ``grid_division`` 是编辑器右上角时间网格的分母；省略时读取谱面关联的
    编辑器设置。它只作为只读快照数据提供给插件，不写入谱面。
    """

    selected_ids = {str(note_id) for note_id in selection}
    if grid_division is None:
        settings = getattr(chart, "settings", None)
        grid_division = getattr(
            settings, "grid_division", config.DEFAULT_GRID_DIVISION
        )
    division = int(grid_division)
    if division < config.GRID_DIVISION_MIN:
        raise ValueError("时间网格划分必须大于等于 1。")
    selected = []
    unselected = []
    for note in chart.sorted_notes():
        view = note_view(note)
        (selected if view["id"] in selected_ids else unselected).append(view)
    return {
        "api_version": API_VERSION,
        "grid_division": division,
        "metadata": chart.metadata.to_dict(),
        "timing": {
            "offset_ms": float(chart.timing.offset_ms),
            "bpm": [
                {
                    "beat": float(segment.start_beat),
                    "bpm": float(segment.bpm),
                    "beats_per_bar": int(segment.beats_per_bar),
                }
                for segment in chart.timing.segments
            ],
        },
        "speed_groups": [
            {
                "id": int(group.id),
                "name": str(group.name),
                "segments": [
                    {
                        "beat": float(segment.start_beat),
                        "multiplier": float(segment.multiplier),
                    }
                    for segment in group.segments
                ],
            }
            for group in chart.speed_groups
        ],
        "lane_changes": [
            {
                "type": str(event.kind),
                "start_beat": float(event.start_beat),
                "end_beat": float(event.end_beat),
            }
            for event in chart.lane_changes.events
        ],
        "selected": selected,
        "unselected": unselected,
    }
