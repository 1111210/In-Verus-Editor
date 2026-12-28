"""谱面：元数据 + BPM/偏移 + 轨道数改变 + 速度组 + 物件集合。"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

import config
from editor_settings import EditorSettings
from .notes import (
    ForbiddenRegion,
    LaneNote,
    MouseNote,
    MouseRegion,
    MouseSlide,
    NOTE_FORBIDDEN,
    NOTE_LANE,
    NOTE_REGION,
    NOTE_SLIDE,
    Note,
    note_from_dict,
    region_head_ids as _region_head_ids,
    sort_key,
)
from .lanes import LaneChangeEvent, LaneChangeMap, validate_lane_change_events
from .speed import SpeedGroup, SpeedSegment
from .timing import TimingMap


METADATA_DEFAULTS = {
    "title": "未命名曲目",
    "artist": "未知歌手",
    "difficulty_name": "普通",
    "difficulty_level": "1",
    "author": "作者",
    "audio_file": "",
}
METADATA_FIELDS = tuple(METADATA_DEFAULTS)
DEFAULT_TITLE = METADATA_DEFAULTS["title"]


@dataclass
class Metadata:
    title: str = METADATA_DEFAULTS["title"]
    artist: str = METADATA_DEFAULTS["artist"]
    difficulty_name: str = METADATA_DEFAULTS["difficulty_name"]
    difficulty_level: str = METADATA_DEFAULTS["difficulty_level"]
    author: str = METADATA_DEFAULTS["author"]
    audio_file: str = METADATA_DEFAULTS["audio_file"]

    def to_dict(self) -> Dict[str, Any]:
        return {field: getattr(self, field) for field in METADATA_FIELDS}

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "Metadata":
        data = data if isinstance(data, dict) else {}
        defaults = cls()
        return cls(
            **{
                field: str(data.get(field, getattr(defaults, field)))
                for field in METADATA_FIELDS
            }
        )


def _list_item_key(item: Any) -> Optional[tuple]:
    if not isinstance(item, dict):
        return None
    if "id" in item:
        return ("id", str(item.get("id")))
    if "start_beat" in item:
        try:
            return ("start_beat", round(float(item.get("start_beat")), 9))
        except (TypeError, ValueError):
            return None
    return None


def _can_preserve_by_position(generated: Any, raw: Any) -> bool:
    """只有不含 id 的列表项才按位置承接附加字段。"""
    return (
        isinstance(generated, dict)
        and isinstance(raw, dict)
        and "id" not in generated
        and "id" not in raw
    )


def _merge_preserved(generated: Any, raw: Any) -> Any:
    """把原始 JSON 中未识别的字段合回规范输出，不复活已删除的已知对象。"""
    if isinstance(generated, dict) and isinstance(raw, dict):
        merged = copy.deepcopy(generated)
        for key, value in raw.items():
            if key in merged:
                merged[key] = _merge_preserved(merged[key], value)
            else:
                merged[key] = copy.deepcopy(value)
        return merged
    if isinstance(generated, list) and isinstance(raw, list):
        raw_by_key = {}
        for item in raw:
            key = _list_item_key(item)
            if key is not None:
                raw_by_key[key] = item
        merged = []
        for index, item in enumerate(generated):
            key = _list_item_key(item)
            source = raw_by_key.get(key) if key is not None else None
            if (
                source is None
                and len(generated) == len(raw)
                and index < len(raw)
                and _can_preserve_by_position(item, raw[index])
            ):
                # BPM 段等无 id 的列表项在标识字段变化后，可按位置保留附加值。
                source = raw[index]
            merged.append(_merge_preserved(item, source))
        return merged
    return copy.deepcopy(generated)


class Chart:
    """一张谱面。"""

    def __init__(
        self,
        metadata: Optional[Metadata] = None,
        timing: Optional[TimingMap] = None,
        settings: Optional[EditorSettings] = None,
    ) -> None:
        self.metadata = metadata or Metadata()
        self.timing = timing or TimingMap()
        # Editor state is owned by EditorApp.editor_settings; this attribute
        # can reference the same object for callers that use Chart directly.
        self.settings = settings or EditorSettings()
        self.lane_notes: List[LaneNote] = []
        self.mouse_notes: List[MouseNote] = []
        self.speed_groups: List[SpeedGroup] = [SpeedGroup.default()]
        # 轨道数改变：三条临时轨道的淡入 / 淡出事件（空 = 全程 6K）
        self.lane_changes = LaneChangeMap()
        # 读取时保留未识别 / 类型异常的字段，保存时合回到规范结构。
        self._source_data: Optional[Dict[str, Any]] = None
        self._unparsed_entries: Dict[str, List[Any]] = {}
        self.load_warnings: List[str] = []
        self._id_counters: Dict[str, int] = {"L": 0, "M": 0}
        # 按判定时刻排好序的物件列表缓存：只在增删 / 编辑后重建，避免每帧排序
        self._sorted_cache: Optional[List[Note]] = None
        self._sorted_heads: Optional[List[float]] = None
        self._max_note_span: Optional[float] = None
        self._note_counts: Optional[Dict[str, int]] = None
        self._beat_bounds: Optional[tuple[float, float]] = None
        self._beat_bounds_for: Optional[TimingMap] = None
        self._beat_bounds_key: Optional[tuple] = None
        # 谱面内容版本号（物件增删 / 编辑 / 时间变动都会 +1；渲染与命中缓存用）
        self.revision = 0
        # 下列都是派生索引（不参与序列化）：按需建立，增删物件时同步维护
        self._id_index: Optional[Dict[str, Note]] = None
        self._used_ids: Optional[set] = None
        self._group_index: Optional[Dict[int, SpeedGroup]] = None
        # 空域与禁区的组归属各自派生：只随物件 / 时间改动版本重建，不参与序列化。
        self._region_group_heads: Dict[str, frozenset[str]] = {}
        self._region_group_revision = -1

    # ------------------------------------------------------------------ 物件
    def all_notes(self) -> List[Note]:
        return [*self.lane_notes, *self.mouse_notes]

    def sorted_notes(self) -> List[Note]:
        """按 (判定时刻, 结束时刻, id) 排序的物件列表（带缓存）。

        调用方不要修改返回的列表。缓存会在 add / remove /
        invalidate_order() 之后自动重建；Document.apply 每次编辑也会调用它，
        所以就地修改物件（镜像 / 平移 / 改时间）后同样会刷新。
        """
        if self._sorted_cache is None:
            self._sorted_cache = sorted(self.all_notes(), key=sort_key)
            self._sorted_heads = [float(n.head_beat) for n in self._sorted_cache]
        return self._sorted_cache

    def sorted_head_beats(self) -> List[float]:
        """与 sorted_notes 平行的开头拍列表（用于二分可视窗口）。"""
        if self._sorted_heads is None:
            self.sorted_notes()
        assert self._sorted_heads is not None
        return self._sorted_heads

    def max_note_span(self) -> float:
        """全谱最长的 tail_beat − head_beat（可视窗口回扫用，带缓存）。"""
        if self._max_note_span is None:
            self._max_note_span = max(
                (float(n.tail_beat) - float(n.head_beat) for n in self.all_notes()),
                default=0.0,
            )
        return self._max_note_span

    def invalidate_order(self) -> None:
        """标记排序缓存失效（增删物件、修改物件时间后调用）。"""
        self._sorted_cache = None
        self._sorted_heads = None
        self._max_note_span = None
        self._note_counts = None
        self._beat_bounds = None
        self.revision += 1

    def notes_by_id(self) -> Dict[str, Note]:
        if self._id_index is None:
            self._id_index = {n.id: n for n in self.all_notes()}
        return dict(self._id_index)

    def find(self, note_id: str) -> Optional[Note]:
        if self._id_index is None:
            self._id_index = {n.id: n for n in self.all_notes()}
        return self._id_index.get(note_id)

    def find_many(self, note_ids: Iterable[str]) -> List[Note]:
        if self._id_index is None:
            self._id_index = {n.id: n for n in self.all_notes()}
        index = self._id_index
        out: List[Note] = []
        for note_id in note_ids:
            note = index.get(note_id)
            if note is not None:
                out.append(note)
        out.sort(key=sort_key)      # 与 sorted_notes() 的顺序一致
        return out

    def new_note_id(self, prefix: str) -> str:
        if self._used_ids is None:
            self._used_ids = {n.id for n in self.all_notes()}
        used = self._used_ids
        index = self._id_counters.get(prefix, 0)
        while True:
            index += 1
            candidate = f"{prefix}{index}"
            if candidate not in used:
                self._id_counters[prefix] = index
                used.add(candidate)
                return candidate

    def register_note_id(self, note_id: str) -> None:
        """读档后同步 id 计数器，避免新建物件与已有 id 冲突。"""
        prefix = note_id[:1]
        if not prefix:
            return
        digits = note_id[1:]
        if not digits.isdigit():
            return
        self._id_counters[prefix] = max(self._id_counters.get(prefix, 0), int(digits))

    def add(  # noqa: A003 - 简单直观的命名
        self, note: Note, group: int | None = None
    ) -> Note:
        if group is not None:
            note.group = int(group)
        if isinstance(note, LaneNote):
            note.normalize()
            self.lane_notes.append(note)
        elif isinstance(note, MouseNote):
            self.mouse_notes.append(note)
        else:  # pragma: no cover - 防御性
            raise TypeError(f"unsupported note: {note!r}")
        self.register_note_id(note.id)
        if self._id_index is not None:
            self._id_index[note.id] = note
        if self._used_ids is not None:
            self._used_ids.add(note.id)
        group_obj = self.group_by_id(note.group)
        group_obj.add_notes([note.id])
        self.invalidate_order()
        return note

    def remove(self, note_ids: Iterable[str]) -> List[Note]:
        drop = {str(i) for i in note_ids}
        removed: List[Note] = []
        keep_lane: List[LaneNote] = []
        for note in self.lane_notes:
            if note.id in drop:
                removed.append(note)
            else:
                keep_lane.append(note)
        keep_mouse: List[MouseNote] = []
        for note in self.mouse_notes:
            if note.id in drop:
                removed.append(note)
            else:
                keep_mouse.append(note)
        self.lane_notes = keep_lane
        self.mouse_notes = keep_mouse
        if self._id_index is not None:
            for note in removed:
                self._id_index.pop(note.id, None)
        if self._used_ids is not None:
            self._used_ids.difference_update(note.id for note in removed)
        for group in self.speed_groups:
            group.remove_notes(drop)
        if removed:
            self.invalidate_order()
        return removed

    # ------------------------------------------------------------------ 速度组
    def group_by_id(self, gid: int) -> SpeedGroup:
        if self._group_index is None:
            self._group_index = {group.id: group for group in self.speed_groups}
        return self._group_index.get(int(gid), self.speed_groups[0])

    def next_group_id(self) -> int:
        return max((g.id for g in self.speed_groups), default=config.DEFAULT_GROUP_ID) + 1

    def renumber_speed_groups(self) -> Dict[int, int]:
        """按现有编号顺序把速度组重排为 0..n-1，并同步物件的组归属。

        默认组保持编号 0 并排在最前。返回旧编号到新编号的映射；重复旧编号不在
        正常谱面状态中出现，重排后以组内 ``note_ids`` 为准修复物件归属。
        """

        groups = list(self.speed_groups)
        default_group = next(
            (group for group in groups if group.id == config.DEFAULT_GROUP_ID), None
        )
        ordered = []
        if default_group is not None:
            ordered.append(default_group)
        ordered.extend(
            sorted(
                (group for group in groups if group is not default_group),
                key=lambda group: group.id,
            )
        )
        mapping: Dict[int, int] = {}
        for new_id, group in enumerate(ordered):
            old_id = group.id
            mapping.setdefault(old_id, new_id)
            group.id = new_id
        self.speed_groups = ordered
        self._group_index = None
        self._repair_groups()
        self.invalidate_order()
        return mapping

    def assign_group(self, note_ids: Iterable[str], gid: int) -> None:
        ids = [str(i) for i in note_ids]
        idset = set(ids)
        target = self.group_by_id(gid)
        changed = False
        for note in self.all_notes():
            if note.id in idset and note.group != target.id:
                note.group = target.id
                changed = True
        for group in self.speed_groups:
            if group.id == target.id:
                changed = group.add_notes(ids) or changed
            else:
                changed = group.remove_notes(ids) or changed
        if changed:
            self.invalidate_order()

    def add_group(self, name: str, segments: Sequence[SpeedSegment] | None = None) -> SpeedGroup:
        group = SpeedGroup(self.next_group_id(), name, segments, [])
        self.speed_groups.append(group)
        if self._group_index is not None:
            self._group_index[group.id] = group
        self.invalidate_order()
        return group

    def replace_speed_groups(self, groups: Iterable[SpeedGroup]) -> None:
        """整体替换速度组列表（读档 / 撤销恢复用）并重建组索引。"""
        self.speed_groups = sorted(groups, key=lambda g: g.id)
        self._group_index = None
        self.invalidate_order()

    def delete_group(self, gid: int) -> bool:
        """删除速度组并把组内物件放回默认组（默认组不可删除）。"""
        if int(gid) == config.DEFAULT_GROUP_ID:
            return False
        group = self.group_by_id(int(gid))
        if group.id == config.DEFAULT_GROUP_ID:
            return False
        self.assign_group(list(group.note_ids), config.DEFAULT_GROUP_ID)
        self.speed_groups = [g for g in self.speed_groups if g.id != group.id]
        self._group_index = None
        self.renumber_speed_groups()
        return True

    # ------------------------------------------------------------------ 统计
    def beat_bounds(self) -> tuple[float, float]:
        key = (
            self.timing.revision,
            self.revision,
            self.lane_changes.revision,
            id(self.lane_changes),
        )
        if (
            self._beat_bounds is None
            or self._beat_bounds_for is not self.timing
            or self._beat_bounds_key != key
        ):
            beats = [0.0, 1.0]
            for note in self.all_notes():
                beats.append(note.head_beat)
                beats.append(note.tail_beat)
            for seg in self.timing.segments:
                beats.append(seg.start_beat)
            beats.extend(self.lane_changes.event_beats())
            self._beat_bounds = (min(beats), max(beats))
            self._beat_bounds_for = self.timing
            self._beat_bounds_key = key
        return self._beat_bounds

    def region_group_head_ids(self, kind: str) -> frozenset[str]:
        """返回指定区域种类的组头 id（空域与禁区只在各自集合内比较）。"""
        if kind not in (NOTE_REGION, NOTE_FORBIDDEN):
            raise ValueError(f"unsupported region kind: {kind!r}")
        if self._region_group_revision != self.revision:
            self._region_group_heads.clear()
            self._region_group_revision = self.revision
        heads = self._region_group_heads.get(kind)
        if heads is None:
            regions = (
                note for note in self.sorted_notes() if note.kind == kind
            )
            heads = _region_head_ids(regions)
            self._region_group_heads[kind] = heads
        return heads

    def region_head_ids(self) -> frozenset[str]:
        """返回当前组头空域的 id 集合（缓存在当前物件版本上，按需计算）。"""
        return self.region_group_head_ids(NOTE_REGION)

    def forbidden_region_head_ids(self) -> frozenset[str]:
        """返回当前组头禁区的 id 集合，与空域归属互不影响。"""
        return self.region_group_head_ids(NOTE_FORBIDDEN)

    def note_counts(self) -> Dict[str, int]:
        if self._note_counts is None:
            self._note_counts = {
                NOTE_LANE: len(self.lane_notes),
                NOTE_REGION: sum(
                    1 for n in self.mouse_notes
                    if isinstance(n, MouseRegion) and not isinstance(n, ForbiddenRegion)
                ),
                NOTE_FORBIDDEN: sum(
                    1 for n in self.mouse_notes if isinstance(n, ForbiddenRegion)
                ),
                NOTE_SLIDE: sum(1 for n in self.mouse_notes if isinstance(n, MouseSlide)),
            }
        return dict(self._note_counts)

    # ------------------------------------------------------------------ 序列化
    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "format": config.CHART_FORMAT,
            "version": config.CHART_FORMAT_VERSION,
            "metadata": self.metadata.to_dict(),
            "timing": self.timing.to_dict(),
        }
        # 旧谱面没有轨道数改变时保持原结构，不额外写入空字段；已经有该字段的谱面
        # 即使事件被全部删除也要写回空对象，避免保存时把删除撤销掉。
        if not self.lane_changes.is_empty or (
            self._source_data is not None and "lane_changes" in self._source_data
        ):
            data["lane_changes"] = self.lane_changes.to_dict()
        data.update(
            {
                # 注意：其他设置（视图 / 音效 / 其他设置）不写进谱面，
                # 它们保存在全局配置文件里（见 global_settings.py）。
                "speed_groups": [g.to_dict() for g in self.speed_groups],
                "lanes": [
                    n.to_dict() for n in self.sorted_notes() if isinstance(n, LaneNote)
                ],
                "mouse": [
                    n.to_dict() for n in self.sorted_notes() if isinstance(n, MouseNote)
                ],
            }
        )
        if self._source_data is not None:
            data = _merge_preserved(data, self._source_data)
        for section, entries in self._unparsed_entries.items():
            target = data.get(section)
            if isinstance(target, list):
                target.extend(copy.deepcopy(entries))
            elif isinstance(target, dict) and isinstance(target.get("events"), list):
                # lane_changes 等对象型分区：无法解析的事件按原样保留在 events 里
                target["events"].extend(copy.deepcopy(entries))
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any] | None) -> "Chart":
        raw = data if isinstance(data, dict) else {}
        chart = cls()
        chart._source_data = copy.deepcopy(raw)

        metadata = raw.get("metadata")
        if isinstance(metadata, dict):
            chart.metadata = Metadata.from_dict(metadata)
        elif metadata is not None:
            chart.load_warnings.append(
                "<root>.metadata：不是对象，已使用默认元数据。"
            )

        timing = raw.get("timing")
        if isinstance(timing, dict):
            try:
                chart.timing = TimingMap.from_dict(timing)
            except Exception as exc:
                chart.load_warnings.append(
                    f"<root>.timing：无法解析，已使用默认时间轴：{exc}"
                )
        elif timing is not None:
            chart.load_warnings.append("<root>.timing：不是对象，已使用默认时间轴。")

        lane_changes = raw.get("lane_changes")
        if isinstance(lane_changes, dict):
            events_raw = lane_changes.get("events", [])
            if isinstance(events_raw, list):
                events = []
                for index, event_data in enumerate(events_raw):
                    if not isinstance(event_data, dict):
                        chart._unparsed_entries.setdefault("lane_changes", []).append(
                            event_data
                        )
                        chart.load_warnings.append(
                            f"lane_changes.events[{index}]：不是对象，已跳过。"
                        )
                        continue
                    try:
                        events.append(LaneChangeEvent.from_dict(event_data))
                    except Exception as exc:
                        chart._unparsed_entries.setdefault("lane_changes", []).append(
                            event_data
                        )
                        chart.load_warnings.append(
                            f"lane_changes.events[{index}]：无法解析，已跳过：{exc}"
                        )
                # 旧版把同一条事件分别写在三条临时轨道上；读入后合并为统一时间线。
                # 三份完全一致时是无损迁移，不一致时提示谱师重新确认。
                legacy_schedules: Dict[float, List[tuple]] = {}
                has_legacy_lane = False
                for event_data in events_raw:
                    if not isinstance(event_data, dict) or "lane" not in event_data:
                        continue
                    has_legacy_lane = True
                    try:
                        lane = round(float(event_data.get("lane")), 6)
                        start = round(float(event_data.get("start_beat")), 9)
                        end = round(float(event_data.get("end_beat")), 9)
                    except (TypeError, ValueError):
                        continue
                    legacy_schedules.setdefault(lane, []).append(
                        (str(event_data.get("type", "")), start, end)
                    )
                if has_legacy_lane:
                    # 旧版 lane 字段在保存时迁移掉；其余未识别字段仍由 _merge_preserved 保留。
                    source_changes = (
                        chart._source_data.get("lane_changes")
                        if isinstance(chart._source_data, dict)
                        else None
                    )
                    source_events = (
                        source_changes.get("events")
                        if isinstance(source_changes, dict)
                        else None
                    )
                    if isinstance(source_events, list):
                        for source_event in source_events:
                            if isinstance(source_event, dict):
                                source_event.pop("lane", None)
                if legacy_schedules:
                    signatures = {
                        tuple(sorted(schedule))
                        for schedule in legacy_schedules.values()
                    }
                    if (
                        len(signatures) > 1
                        or len(legacy_schedules) < len(config.TEMPORARY_LANE_POSITIONS)
                    ):
                        chart.load_warnings.append(
                            "<root>.lane_changes：旧版逐轨事件已合并为统一事件表；"
                            "三条临时轨道始终同时淡入 / 淡出。"
                        )
                chart.lane_changes = LaneChangeMap(events)
                error = validate_lane_change_events(chart.lane_changes.events)
                if error:
                    chart.load_warnings.append(f"<root>.lane_changes：{error}")
            else:
                chart.load_warnings.append("lane_changes.events：不是数组，已忽略。")
        elif lane_changes is not None:
            chart.load_warnings.append("<root>.lane_changes：不是对象，已忽略。")

        groups_raw = raw.get("speed_groups")
        if groups_raw is None:
            groups_raw = [SpeedGroup.default().to_dict()]
        if not isinstance(groups_raw, list):
            chart.load_warnings.append(
                "<root>.speed_groups：不是数组，已使用默认速度组。"
            )
            groups_raw = [SpeedGroup.default().to_dict()]

        groups = []
        for index, group_data in enumerate(groups_raw):
            if not isinstance(group_data, dict):
                chart._unparsed_entries.setdefault("speed_groups", []).append(group_data)
                chart.load_warnings.append(f"speed_groups[{index}]：不是对象，已跳过。")
                continue
            try:
                groups.append(SpeedGroup.from_dict(group_data))
            except Exception as exc:
                chart._unparsed_entries.setdefault("speed_groups", []).append(group_data)
                chart.load_warnings.append(f"speed_groups[{index}]：无法解析：{exc}")
        chart.replace_speed_groups(groups or [SpeedGroup.default()])
        if not any(g.id == config.DEFAULT_GROUP_ID for g in chart.speed_groups):
            chart.speed_groups.insert(0, SpeedGroup.default())
        chart.speed_groups.sort(key=lambda g: g.id)

        for section in ("lanes", "mouse"):
            section_raw = raw.get(section, [])
            if section_raw is None:
                section_raw = []
            if not isinstance(section_raw, list):
                chart.load_warnings.append(f"<root>.{section}：不是数组，已跳过。")
                continue
            for index, note_data in enumerate(section_raw):
                if not isinstance(note_data, dict):
                    chart._unparsed_entries.setdefault(section, []).append(note_data)
                    chart.load_warnings.append(f"{section}[{index}]：不是对象，已跳过。")
                    continue
                try:
                    note = note_from_dict(note_data)
                    chart._attach(note)
                except Exception as exc:
                    chart._unparsed_entries.setdefault(section, []).append(note_data)
                    chart.load_warnings.append(
                        f"{section}[{index}]：无法解析，已跳过：{exc}"
                    )
        chart._repair_groups()
        return chart

    def _attach(self, note: Note) -> Note:
        if isinstance(note, LaneNote):
            self.lane_notes.append(note)
        else:
            self.mouse_notes.append(note)
        self.register_note_id(note.id)
        if self._id_index is not None:
            self._id_index[note.id] = note
        if self._used_ids is not None:
            self._used_ids.add(note.id)
        self.invalidate_order()
        return note

    def _repair_groups(self) -> None:
        """保证物件与速度组的从属关系双向一致。"""
        known = self.notes_by_id()
        assigned: Set[str] = set()
        valid_ids = {g.id for g in self.speed_groups}
        owner: Dict[str, int] = {}
        for group in self.speed_groups:
            group.set_note_ids([nid for nid in group.note_ids if nid in known and nid not in assigned])
            for nid in group.note_ids:
                owner.setdefault(nid, group.id)
            assigned.update(group.note_ids)
        default = self.group_by_id(config.DEFAULT_GROUP_ID)
        for note in self.all_notes():
            if note.group not in valid_ids:
                note.group = config.DEFAULT_GROUP_ID
            if note.id not in assigned:
                default.add_notes([note.id])
                note.group = config.DEFAULT_GROUP_ID
                assigned.add(note.id)
            else:
                note.group = owner.get(note.id, note.group)
