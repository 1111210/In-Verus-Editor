"""谱面级检查：元数据、时间轴、速度组、轨道变化、音频与总入口。"""

from __future__ import annotations
from collections.abc import Mapping
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Sequence,
    Tuple,
)
import config
from ..audio_file import (
    audio_file_problem,
    resolve_audio_path,
)
from ..chart import (
    Chart,
    METADATA_FIELDS,
)
from ..lanes import (
    LaneChangeEvent,
    validate_lane_change_events,
)
from .common import (
    ISSUE_METADATA,
    ISSUE_BPM,
    ISSUE_SPEED_GROUP,
    ISSUE_LANE_CHANGE,
    ISSUE_AUDIO,
    Issue,
)
from .notes import check_lane_notes, check_temporary_lane_notes, check_slides, check_forbidden


def _check_metadata_fields(metadata: Mapping[str, Any], issues: List[Issue]) -> None:
    for key in METADATA_FIELDS:
        if key in metadata and not isinstance(metadata.get(key), str):
            issues.append(
                Issue(ISSUE_METADATA, f"metadata.{key}：必须是字符串。", ())
            )


def _check_timing_data(timing: Any, issues: List[Issue]) -> None:
    if not isinstance(timing, Mapping):
        issues.append(Issue(ISSUE_BPM, "timing：必须是对象。", ()))
        return
    if config.finite_number(timing.get("offset_ms")) is None:
        issues.append(Issue(ISSUE_BPM, "timing.offset_ms：必须是有限数值。", ()))

    raw_segments = timing.get("bpm_segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        issues.append(Issue(ISSUE_BPM, "BPM 列表不能为空，且必须是数组。", ()))
        return

    points: Dict[float, Tuple[float, int]] = {}
    all_records_valid = True
    for index, segment in enumerate(raw_segments):
        prefix = f"timing.bpm_segments[{index}]"
        if not isinstance(segment, Mapping):
            issues.append(Issue(ISSUE_BPM, f"{prefix}：必须是对象。", ()))
            all_records_valid = False
            continue

        start = config.finite_number(segment.get("start_beat"))
        bpm = config.finite_number(segment.get("bpm"))
        beats_per_bar = config.strict_int(segment.get("beats_per_bar"))
        valid = True
        if start is None or start < 0.0:
            issues.append(Issue(ISSUE_BPM, f"{prefix}.start_beat：必须是大于等于 0 的有限数值。", ()))
            valid = False
        if bpm is None or not config.is_valid_bpm(bpm):
            issues.append(
                Issue(
                    ISSUE_BPM,
                    f"{prefix}.bpm：必须是大于 {config.BPM_MIN:g} 且不超过 "
                    f"{config.BPM_MAX:g} 的有限数值。",
                    (),
                )
            )
            valid = False
        if beats_per_bar is None or beats_per_bar < 0:
            issues.append(Issue(ISSUE_BPM, f"{prefix}.beats_per_bar：必须是大于等于 0 的整数。", ()))
            valid = False
        if not valid or start is None or bpm is None or beats_per_bar is None:
            all_records_valid = False
            continue

        beat_key = round(start, 9)
        value = (bpm, beats_per_bar)
        previous = points.get(beat_key)
        if previous is not None and previous != value:
            issues.append(
                Issue(
                    ISSUE_BPM,
                    f"第 {beat_key:g} 拍同时设置了多个 BPM 值："
                    f"{previous[0]:g}（每小节 {previous[1]} 拍）与 "
                    f"{value[0]:g}（每小节 {value[1]} 拍）。",
                    (),
                )
            )
        else:
            points[beat_key] = value

    if all_records_valid and points and 0.0 not in points:
        issues.append(Issue(ISSUE_BPM, "BPM 列表必须从第 0 拍开始。", ()))


def _check_speed_segments(
    segments: Any, group_index: int, issues: List[Issue]
) -> None:
    prefix = f"speed_groups[{group_index}].segments"
    if not isinstance(segments, list) or not segments:
        issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}：流速列表不能为空，且必须是数组。", ()))
        return

    points: Dict[float, float] = {}
    all_records_valid = True
    for index, segment in enumerate(segments):
        item_prefix = f"{prefix}[{index}]"
        if not isinstance(segment, Mapping):
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{item_prefix}：必须是对象。", ()))
            all_records_valid = False
            continue
        start = config.finite_number(segment.get("start_beat"))
        multiplier = config.finite_number(segment.get("multiplier"))
        valid = True
        if start is None or start < 0.0:
            issues.append(
                Issue(ISSUE_SPEED_GROUP, f"{item_prefix}.start_beat：必须是大于等于 0 的有限数值。", ())
            )
            valid = False
        if multiplier is None:
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{item_prefix}.multiplier：必须是有限数值。", ()))
            valid = False
        if not valid or start is None or multiplier is None:
            all_records_valid = False
            continue

        beat_key = round(start, 9)
        previous = points.get(beat_key)
        if previous is not None and previous != multiplier:
            issues.append(
                Issue(
                    ISSUE_SPEED_GROUP,
                    f"{prefix} 在第 {beat_key:g} 拍同时设置了多个流速倍率："
                    f"{previous:g} 与 {multiplier:g}。",
                    (),
                )
            )
        else:
            points[beat_key] = multiplier

    if all_records_valid and points and 0.0 not in points:
        issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix} 必须从第 0 拍开始。", ()))


def _check_speed_groups(groups: Any, issues: List[Issue]) -> None:
    if not isinstance(groups, list) or not groups:
        issues.append(Issue(ISSUE_SPEED_GROUP, "速度组必须是非空数组。", ()))
        return

    seen_ids: set[int] = set()
    for index, group in enumerate(groups):
        prefix = f"speed_groups[{index}]"
        if not isinstance(group, Mapping):
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}：必须是对象。", ()))
            continue

        group_id = config.strict_int(group.get("id"))
        if group_id is None or group_id < 0:
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}.id：必须是大于等于 0 的整数。", ()))
        elif group_id in seen_ids:
            issues.append(Issue(ISSUE_SPEED_GROUP, f"速度组编号 {group_id} 重复。", ()))
        else:
            seen_ids.add(group_id)

        if not isinstance(group.get("name"), str):
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}.name：必须是字符串。", ()))
        _check_speed_segments(group.get("segments"), index, issues)

        raw_note_ids = group.get("note_ids", [])
        if not isinstance(raw_note_ids, list):
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}.note_ids：必须是数组。", ()))
        elif any(not isinstance(note_id, str) for note_id in raw_note_ids):
            issues.append(Issue(ISSUE_SPEED_GROUP, f"{prefix}.note_ids：每一项都必须是字符串。", ()))

    if config.DEFAULT_GROUP_ID not in seen_ids:
        issues.append(
            Issue(
                ISSUE_SPEED_GROUP,
                f"缺少默认速度组（编号 {config.DEFAULT_GROUP_ID}）。",
                (),
            )
        )


def _check_group_memberships(
    groups: Any,
    notes: Optional[Sequence[Tuple[str, int]]],
    issues: List[Issue],
) -> None:
    """检查物件归属与速度组 ``note_ids`` 是否双向一致。"""

    if notes is None or not isinstance(groups, list):
        return
    known_group_ids = set()
    owners: Dict[str, List[int]] = {}
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        group_id = config.strict_int(group.get("id"))
        if group_id is None or group_id < 0:
            continue
        known_group_ids.add(group_id)
        raw_ids = group.get("note_ids", [])
        if not isinstance(raw_ids, list):
            continue
        for note_id in raw_ids:
            if isinstance(note_id, str):
                owners.setdefault(note_id, []).append(group_id)

    note_groups = {note_id: group_id for note_id, group_id in notes}
    for note_id, group_ids in owners.items():
        if len(set(group_ids)) > 1:
            issues.append(
                Issue(ISSUE_SPEED_GROUP, f"物件 {note_id} 同时出现在多个速度组的 note_ids 中。", ())
            )
        if note_id not in note_groups:
            issues.append(
                Issue(ISSUE_SPEED_GROUP, f"速度组 {sorted(set(group_ids))} 引用了不存在的物件 {note_id}。", ())
            )

    for note_id, group_id in notes:
        if group_id not in known_group_ids:
            issues.append(
                Issue(ISSUE_SPEED_GROUP, f"物件 {note_id} 引用了不存在的速度组 {group_id}。", ())
            )
        group_ids = set(owners.get(note_id, ()))
        if not group_ids:
            issues.append(
                Issue(ISSUE_SPEED_GROUP, f"物件 {note_id} 没有出现在所属速度组的 note_ids 中。", ())
            )
        elif len(group_ids) == 1 and next(iter(group_ids)) != group_id:
            issues.append(
                Issue(
                    ISSUE_SPEED_GROUP,
                    f"物件 {note_id} 标记为速度组 {group_id}，但只登记在速度组 "
                    f"{next(iter(group_ids))} 的 note_ids 中。",
                    (),
                )
            )


def _notes_for_group_check(data: Mapping[str, Any]) -> Optional[List[Tuple[str, int]]]:
    """从完整谱面数据中只取归属检查所需的 id、group；未提供物件分区时不检查。"""

    if "lanes" not in data and "mouse" not in data:
        return None
    notes: List[Tuple[str, int]] = []
    for section in ("lanes", "mouse"):
        if section not in data:
            continue
        raw_notes = data.get(section)
        if not isinstance(raw_notes, list):
            return None
        for item in raw_notes:
            if not isinstance(item, Mapping):
                return None
            note_id = item.get("id")
            group_id = config.strict_int(item.get("group"))
            if not isinstance(note_id, str) or group_id is None:
                return None
            notes.append((note_id, group_id))
    return notes


def _check_lane_changes_data(raw_changes: Any, issues: List[Issue]) -> None:
    if raw_changes is None:
        return
    if isinstance(raw_changes, Mapping):
        events = raw_changes.get("events", [])
    else:
        events = raw_changes
    if not isinstance(events, list):
        issues.append(Issue(ISSUE_LANE_CHANGE, "lane_changes.events：必须是数组。", ()))
        return

    parsed: List[LaneChangeEvent] = []
    all_records_valid = True
    for index, event in enumerate(events):
        prefix = f"lane_changes.events[{index}]"
        if not isinstance(event, Mapping):
            issues.append(Issue(ISSUE_LANE_CHANGE, f"{prefix}：必须是对象。", ()))
            all_records_valid = False
            continue
        kind = event.get("type")
        start = config.finite_number(event.get("start_beat"))
        end = config.finite_number(event.get("end_beat"))
        valid = True
        if kind not in config.LANE_CHANGE_TYPES:
            issues.append(Issue(ISSUE_LANE_CHANGE, f"{prefix}.type：未识别的事件类型 {kind!r}。", ()))
            valid = False
        if start is None or end is None:
            issues.append(Issue(ISSUE_LANE_CHANGE, f"{prefix}：开始拍和结束拍必须是有限数值。", ()))
            valid = False
        elif end <= start + 1e-9:
            issues.append(Issue(ISSUE_LANE_CHANGE, f"{prefix}：结束拍必须大于开始拍。", ()))
            valid = False
        if not valid or start is None or end is None or not isinstance(kind, str):
            all_records_valid = False
            continue
        parsed.append(LaneChangeEvent(kind, start, end))

    if not all_records_valid or not parsed:
        return
    ordered = sorted(parsed, key=lambda item: (item.start_beat, item.end_beat))
    overlap = False
    for previous, current in zip(ordered, ordered[1:]):
        if current.start_beat < previous.end_beat - 1e-9:
            issues.append(
                Issue(
                    ISSUE_LANE_CHANGE,
                    f"轨道数改变事件不能重叠：第 {previous.start_beat:g} 拍至 "
                    f"{previous.end_beat:g} 拍的事件与第 {current.start_beat:g} 拍开始的事件重叠。",
                    (),
                )
            )
            overlap = True
    if not overlap:
        error = validate_lane_change_events(parsed)
        if error:
            issues.append(Issue(ISSUE_LANE_CHANGE, error, ()))


def _check_audio_file(
    metadata: Mapping[str, Any], chart_path: Optional[str], issues: List[Issue]
) -> None:
    audio_file = metadata.get("audio_file")
    if not isinstance(audio_file, str) or not audio_file.strip():
        return
    resolved = resolve_audio_path(audio_file, chart_path)
    if resolved is None:
        issues.append(Issue(ISSUE_AUDIO, f"找不到音频文件：{audio_file}", ()))
        return
    problem = audio_file_problem(resolved)
    if problem:
        issues.append(Issue(ISSUE_AUDIO, f"无法打开音频文件：{audio_file}（{problem}）", ()))


def validate_chart_metadata(
    chart_or_data: Chart | Mapping[str, Any],
    chart_path: Optional[str] = None,
) -> List[Issue]:
    """检查谱面级元数据、时间轴、速度组、轨道数改变和音频引用。

    输入可以是当前 ``Chart`` 对象，也可以是包含 ``metadata``、``timing``、
    ``speed_groups``、``lane_changes`` 的完整字典（例如插件合并后的候选数据）。
    字典中的 BPM / 流速记录在规范化前检查，同一规范时刻出现不同值会报告为冲突。
    音频检查验证文件可定位、可打开且非空；实际解码由播放后端负责。
    返回的问题没有关联物件 ID，``note_ids`` 为空。
    """

    issues: List[Issue] = []
    if isinstance(chart_or_data, Chart):
        chart = chart_or_data
        data: Mapping[str, Any] = {
            "metadata": chart.metadata.to_dict(),
            "timing": chart.timing.to_dict(),
            "speed_groups": [group.to_dict() for group in chart.speed_groups],
            "lane_changes": chart.lane_changes.to_dict(),
        }
        notes: Optional[List[Tuple[str, int]]] = [
            (note.id, note.group) for note in chart.all_notes()
        ]
    elif isinstance(chart_or_data, Mapping):
        data = chart_or_data
        notes = _notes_for_group_check(data)
    else:
        return [Issue(ISSUE_METADATA, "谱面级数据必须是对象。", ())]

    metadata = data.get("metadata")
    if not isinstance(metadata, Mapping):
        issues.append(Issue(ISSUE_METADATA, "metadata：必须是对象。", ()))
    else:
        _check_metadata_fields(metadata, issues)
        _check_audio_file(metadata, chart_path, issues)

    _check_timing_data(data.get("timing"), issues)
    groups = data.get("speed_groups")
    _check_speed_groups(groups, issues)
    _check_group_memberships(groups, notes, issues)
    _check_lane_changes_data(data.get("lane_changes"), issues)
    return issues


def validate_chart(chart: Chart, chart_path: Optional[str] = None) -> List[Issue]:
    """执行全部检查，返回问题列表（空列表 = 通过）。"""
    return (
        validate_chart_metadata(chart, chart_path)
        + check_lane_notes(chart)
        + check_temporary_lane_notes(chart)
        + check_slides(chart)
        + check_forbidden(chart)
    )
