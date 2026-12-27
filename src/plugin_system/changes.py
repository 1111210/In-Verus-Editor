"""插件返回值检查：只接受声明式数据，在修改文档前完成全部检查。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Dict, Optional, Sequence, Tuple

import config
from model.chart import METADATA_FIELDS
from model.lanes import LaneChangeEvent, LaneChangeMap, is_lane_position
from model.notes import (
    BoundaryCurve,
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
from model.speed import SpeedGroup, SpeedSegment
from model.timing import TimingMap
from model.validate import Issue, validate_chart_metadata

from .errors import PluginError, STAGE_RESULT


WRITABLE_METADATA_FIELDS = METADATA_FIELDS
WRITABLE_CHART_FIELDS = (
    "metadata",
    "timing",
    "speed_groups",
    "lane_changes",
)


@dataclass
class ChangePlan:
    metadata: Dict[str, str]
    remove_ids: Tuple[str, ...]
    add_notes: Tuple[Note, ...]
    timing: Optional[TimingMap] = None
    speed_groups: Optional[Tuple[SpeedGroup, ...]] = None
    lane_changes: Optional[LaneChangeMap] = None

    @property
    def changed(self) -> bool:
        return bool(
            self.metadata
            or self.remove_ids
            or self.add_notes
            or self.timing is not None
            or self.speed_groups is not None
            or self.lane_changes is not None
        )


def _error(message: str, details: str = "") -> PluginError:
    return PluginError(STAGE_RESULT, message, details)


def _number(value: Any, prefix: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _error(f"{prefix} 必须是数值。")
    number = config.finite_number(value)
    if number is None:
        raise _error(f"{prefix} 必须是有限数值。")
    return number


def _exact_keys(value: Mapping[str, Any], required: set[str], prefix: str) -> None:
    missing = sorted(required - set(value))
    if missing:
        raise _error(f"{prefix} 缺少字段：{', '.join(missing)}。")
    extra = sorted(set(value) - required)
    if extra:
        raise _error(f"{prefix} 包含未识别字段：{', '.join(extra)}。")


def _boundary(raw: Any, prefix: str) -> BoundaryCurve:
    if not isinstance(raw, Mapping):
        raise _error(f"{prefix} 必须是包含 start、end、ease 的对象。")
    _exact_keys(raw, {"start", "end", "ease"}, prefix)
    start = _number(raw.get("start"), f"{prefix}.start")
    end = _number(raw.get("end"), f"{prefix}.end")
    ease = raw.get("ease")
    if ease not in config.EASE_CHOICES:
        raise _error(f"{prefix}.ease 不是支持的缓动类型：{ease!r}。")
    return BoundaryCurve(start, end, str(ease))


def _new_note(raw: Any, index: int, group_ids: set[int]) -> Note:
    prefix = f"add[{index}]"
    if not isinstance(raw, Mapping):
        raise _error(f"{prefix} 必须是物件对象。")
    # id 不参与新增物件身份；即使提供也一律忽略。
    data = {key: value for key, value in raw.items() if key != "id"}
    kind = data.get("kind")
    if kind not in (NOTE_LANE, NOTE_REGION, NOTE_FORBIDDEN, NOTE_SLIDE):
        raise _error(f"{prefix}.kind 不是支持的物件种类：{kind!r}。")
    group = data.get("group")
    if isinstance(group, bool) or not isinstance(group, int) or group not in group_ids:
        raise _error(f"{prefix}.group 引用了不存在的速度组：{group!r}。")
    temp_id = f"__plugin_new_{index}"

    if kind == NOTE_LANE:
        _exact_keys(
            data,
            {"kind", "group", "beat_start", "beat_end", "lane_start", "lane_end"},
            prefix,
        )
        beat_start = _number(data.get("beat_start"), f"{prefix}.beat_start")
        beat_end = _number(data.get("beat_end"), f"{prefix}.beat_end")
        lane_start = _number(data.get("lane_start"), f"{prefix}.lane_start")
        lane_end = _number(data.get("lane_end"), f"{prefix}.lane_end")
        if beat_end < beat_start:
            raise _error(f"{prefix}: beat_end 不能小于 beat_start。")
        if lane_end < lane_start:
            raise _error(f"{prefix}: lane_end 不能小于 lane_start。")
        if not is_lane_position(lane_start):
            raise _error(f"{prefix}.lane_start 不是合法轨道位置：{lane_start:g}。")
        if not is_lane_position(lane_end):
            raise _error(f"{prefix}.lane_end 不是合法轨道位置：{lane_end:g}。")
        return LaneNote(temp_id, lane_start, lane_end, beat_start, beat_end, group)

    if kind in (NOTE_REGION, NOTE_FORBIDDEN):
        _exact_keys(
            data,
            {"kind", "group", "beat_start", "beat_end", "left", "right"},
            prefix,
        )
        beat_start = _number(data.get("beat_start"), f"{prefix}.beat_start")
        beat_end = _number(data.get("beat_end"), f"{prefix}.beat_end")
        if beat_end < beat_start:
            raise _error(f"{prefix}: beat_end 不能小于 beat_start。")
        left = _boundary(data.get("left"), f"{prefix}.left")
        right = _boundary(data.get("right"), f"{prefix}.right")
        note_class = ForbiddenRegion if kind == NOTE_FORBIDDEN else MouseRegion
        return note_class(temp_id, beat_start, beat_end, left, right, group)

    _exact_keys(data, {"kind", "group", "beat", "x_start", "x_end"}, prefix)
    beat = _number(data.get("beat"), f"{prefix}.beat")
    x_start = _number(data.get("x_start"), f"{prefix}.x_start")
    x_end = _number(data.get("x_end"), f"{prefix}.x_end")
    return MouseSlide(temp_id, beat, x_start, x_end, group)


def _raw_timing(value: Any, prefix: str) -> Dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _error(f"{prefix} 必须是包含 offset_ms、bpm 的对象。")
    _exact_keys(value, {"offset_ms", "bpm"}, prefix)
    records = value.get("bpm")
    if not isinstance(records, list):
        raise _error(f"{prefix}.bpm 必须是数组。")
    raw_segments = []
    for index, record in enumerate(records):
        item_prefix = f"{prefix}.bpm[{index}]"
        if not isinstance(record, Mapping):
            raise _error(f"{item_prefix} 必须是对象。")
        _exact_keys(record, {"beat", "bpm", "beats_per_bar"}, item_prefix)
        raw_segments.append(
            {
                "start_beat": record.get("beat"),
                "bpm": record.get("bpm"),
                "beats_per_bar": record.get("beats_per_bar"),
            }
        )
    return {"offset_ms": value.get("offset_ms"), "bpm_segments": raw_segments}


def _raw_speed_groups(value: Any) -> list[Dict[str, Any]]:
    if not isinstance(value, list):
        raise _error("changes.chart.speed_groups 必须是数组。")
    raw_groups = []
    for index, raw_group in enumerate(value):
        prefix = f"changes.chart.speed_groups[{index}]"
        if not isinstance(raw_group, Mapping):
            raise _error(f"{prefix} 必须是对象。")
        _exact_keys(raw_group, {"id", "name", "segments"}, prefix)
        segments = raw_group.get("segments")
        if not isinstance(segments, list):
            raise _error(f"{prefix}.segments 必须是数组。")
        raw_segments = []
        for seg_index, segment in enumerate(segments):
            item_prefix = f"{prefix}.segments[{seg_index}]"
            if not isinstance(segment, Mapping):
                raise _error(f"{item_prefix} 必须是对象。")
            _exact_keys(segment, {"beat", "multiplier"}, item_prefix)
            raw_segments.append(
                {
                    "start_beat": segment.get("beat"),
                    "multiplier": segment.get("multiplier"),
                }
            )
        raw_groups.append(
            {
                "id": raw_group.get("id"),
                "name": raw_group.get("name"),
                "segments": raw_segments,
                "note_ids": [],
            }
        )
    return raw_groups


def _raw_lane_changes(value: Any) -> list[Dict[str, Any]]:
    if not isinstance(value, list):
        raise _error("changes.chart.lane_changes 必须是数组。")
    raw_events = []
    for index, event in enumerate(value):
        prefix = f"changes.chart.lane_changes[{index}]"
        if not isinstance(event, Mapping):
            raise _error(f"{prefix} 必须是对象。")
        _exact_keys(event, {"type", "start_beat", "end_beat"}, prefix)
        raw_events.append(
            {
                "type": event.get("type"),
                "start_beat": event.get("start_beat"),
                "end_beat": event.get("end_beat"),
            }
        )
    return raw_events


def _timing_view(timing: TimingMap) -> Dict[str, Any]:
    return {
        "offset_ms": float(timing.offset_ms),
        "bpm": [
            {
                "beat": float(segment.start_beat),
                "bpm": float(segment.bpm),
                "beats_per_bar": int(segment.beats_per_bar),
            }
            for segment in timing.segments
        ],
    }


def _speed_groups_view(groups: Sequence[SpeedGroup]) -> list[Dict[str, Any]]:
    return [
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
        for group in groups
    ]


def _lane_changes_view(changes: LaneChangeMap) -> list[Dict[str, Any]]:
    return [
        {
            "type": str(event.kind),
            "start_beat": float(event.start_beat),
            "end_beat": float(event.end_beat),
        }
        for event in changes.events
    ]


def _raise_validation_failure(issues: Sequence[Issue]) -> None:
    lines = [f"[{issue.kind}] {issue.message}" for issue in issues]
    raise _error(
        f"谱面数据未通过检查（{len(issues)} 项）：{issues[0].message}",
        "\n".join(lines),
    )


def prepare_changes(
    snapshot: Mapping[str, Any],
    changes: Any,
    chart_path: Optional[str] = None,
) -> ChangePlan:
    """严格检查返回值、合并候选谱面并调用元数据检查；本函数不修改当前谱面。"""

    if not isinstance(changes, Mapping):
        raise _error("插件返回值必须是包含 chart、remove、add 的普通对象。")
    if "grid_division" in changes:
        raise _error("grid_division 是编辑器只读数据，插件不能修改。")
    extra_top = sorted(set(changes) - {"chart", "remove", "add"})
    if extra_top:
        raise _error(f"返回值包含未识别字段：{', '.join(map(str, extra_top))}。")

    base_metadata = snapshot.get("metadata", {})
    metadata_patch: Dict[str, str] = {}
    raw_timing = _raw_timing(snapshot.get("timing"), "当前快照 timing")
    raw_groups = _raw_speed_groups(snapshot.get("speed_groups", []))
    raw_events = _raw_lane_changes(snapshot.get("lane_changes", []))
    chart_patch: Mapping[str, Any] = {}
    if "chart" in changes:
        chart_patch = changes.get("chart")
        if not isinstance(chart_patch, Mapping):
            raise _error("changes.chart 必须是对象。")
        if "grid_division" in chart_patch:
            raise _error("changes.chart.grid_division 是编辑器只读数据，插件不能修改。")
        extra_chart = sorted(set(chart_patch) - set(WRITABLE_CHART_FIELDS))
        if extra_chart:
            raise _error(
                "changes.chart 包含未识别字段："
                + "、".join(map(str, extra_chart))
                + "。"
            )
        if "metadata" in chart_patch:
            raw_metadata = chart_patch.get("metadata")
            if not isinstance(raw_metadata, Mapping):
                raise _error("changes.chart.metadata 必须是对象。")
            for key, value in raw_metadata.items():
                if key not in WRITABLE_METADATA_FIELDS:
                    raise _error(f"changes.chart.metadata 包含未识别字段：{key}。")
                if not isinstance(value, str):
                    raise _error(f"changes.chart.metadata.{key} 必须是字符串。")
                if base_metadata.get(key) != value:
                    metadata_patch[key] = value
        if "timing" in chart_patch:
            raw_timing = _raw_timing(chart_patch.get("timing"), "changes.chart.timing")
        if "speed_groups" in chart_patch:
            raw_groups = _raw_speed_groups(chart_patch.get("speed_groups"))
        if "lane_changes" in chart_patch:
            raw_events = _raw_lane_changes(chart_patch.get("lane_changes"))

    existing_ids = {
        str(note["id"])
        for section in ("selected", "unselected")
        for note in snapshot.get(section, [])
    }
    raw_remove = changes.get("remove", [])
    if not isinstance(raw_remove, list):
        raise _error("changes.remove 必须是物件 id 数组。")
    remove_ids = []
    seen_remove = set()
    for index, raw_id in enumerate(raw_remove):
        if not isinstance(raw_id, str):
            raise _error(f"remove[{index}] 必须是字符串 id。")
        if raw_id in seen_remove:
            raise _error(f"remove 中重复出现物件 id：{raw_id}。")
        if raw_id not in existing_ids:
            raise _error(f"remove 引用了不存在的物件 id：{raw_id}。")
        seen_remove.add(raw_id)
        remove_ids.append(raw_id)

    raw_add = changes.get("add", [])
    if not isinstance(raw_add, list):
        raise _error("changes.add 必须是新增物件数组。")
    group_ids = {
        int(group["id"])
        for group in raw_groups
        if isinstance(group.get("id"), int) and not isinstance(group.get("id"), bool)
    }
    added_notes = tuple(
        _new_note(item, index, group_ids) for index, item in enumerate(raw_add)
    )

    candidate_metadata = dict(base_metadata)
    candidate_metadata.update(metadata_patch)
    candidate: Dict[str, Any] = {
        "metadata": candidate_metadata,
        "timing": raw_timing,
        "speed_groups": raw_groups,
        "lane_changes": {"events": raw_events},
    }
    issues = validate_chart_metadata(candidate, chart_path)
    if issues:
        _raise_validation_failure(issues)

    # 候选谱面的速度组归属由最终物件集合决定，note_ids 不接受插件直接填写。
    removed_set = set(remove_ids)
    final_refs = [
        (str(note["id"]), int(note["group"]))
        for section in ("selected", "unselected")
        for note in snapshot.get(section, [])
        if str(note["id"]) not in removed_set
    ]
    final_refs.extend((note.id, int(note.group)) for note in added_notes)
    by_group = {int(group["id"]): group for group in raw_groups}
    for group in raw_groups:
        group["note_ids"] = []
    for note_id, group_id in final_refs:
        target_group = by_group.get(group_id)
        if target_group is not None:
            target_group["note_ids"].append(note_id)
    candidate["lanes"] = [
        {"id": note_id, "group": group_id} for note_id, group_id in final_refs
    ]
    candidate["mouse"] = []
    issues = validate_chart_metadata(candidate, chart_path)
    if issues:
        _raise_validation_failure(issues)

    timing = None
    if "timing" in chart_patch:
        new_timing = TimingMap.from_dict(raw_timing)
        if _timing_view(new_timing) != snapshot.get("timing"):
            timing = new_timing

    speed_groups = None
    if "speed_groups" in chart_patch:
        new_groups = tuple(
            sorted(
                (
                    SpeedGroup(
                        int(group["id"]),
                        str(group["name"]),
                        [
                            SpeedSegment(segment["start_beat"], segment["multiplier"])
                            for segment in group["segments"]
                        ],
                        [],
                    )
                    for group in raw_groups
                ),
                key=lambda group: group.id,
            )
        )
        if _speed_groups_view(new_groups) != snapshot.get("speed_groups"):
            speed_groups = new_groups

    lane_changes = None
    if "lane_changes" in chart_patch:
        new_changes = LaneChangeMap(
            LaneChangeEvent(event["type"], float(event["start_beat"]), float(event["end_beat"]))
            for event in raw_events
        )
        if _lane_changes_view(new_changes) != snapshot.get("lane_changes"):
            lane_changes = new_changes
    return ChangePlan(
        metadata=metadata_patch,
        remove_ids=tuple(remove_ids),
        add_notes=added_notes,
        timing=timing,
        speed_groups=speed_groups,
        lane_changes=lane_changes,
    )
