"""文档：谱面 + 选择状态 + 剪贴板 + 撤销/重做（差量记录式）。

撤销机制：
元数据修改与物件修改共用一条撤销 / 重做栈。每条命令提交一条 UndoRecord，
记录“怎么撤销、怎么重做”；一条记录可以只改元数据、只改物件，或同时包含两者。
记录只保存被改动的数据，避免 O(物件数) 的全量快照。

* 放置 / 粘贴 → 撤销 = 删除这些新 id；重做 = 用保存的数据重建；
* 删除 → 撤销 = 把被删物件的数据写回来；重做 = 再删一次；
* 剪切 → 先复制到剪贴板再删除（复用“删除”的记录：撤销恢复物件与选择，重做再删一次）；
* 镜像 / 编辑物件 / 改速度组归属 → 记录这些物件的“改动前 / 改动后”数据并互相替换；
* 元数据 / BPM 与偏移 / 轨道数改变 / 速度组面板 → 只记录这些轻量结构的改动前值；
* 同时修改元数据与物件 → 由 ``apply_combined`` 合并为一条撤销记录。

与谱面无关的视图 / 其他设置（缩放、网格、延迟、音量、节拍音、侧轨高亮、
显示更早的物件……）不进撤销栈，也不标记谱面已修改：它们保存在全局 settings.json，
撤销谱面改动时也不会顺带把它们回退。

于是每次编辑的成本只与“改动量”成正比（10000 物件下实测 <1 ms），
撤销栈内存保持在 KB 级。
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .chart import Chart, DEFAULT_TITLE
from .notes import (
    LaneNote,
    Note,
    clip_head,
    note_from_dict,
)


CHANGE_METADATA = "metadata"
CHANGE_NOTES = "notes"


@dataclass
class UndoRecord:
    """一条撤销记录：只描述“改动前后”，不持有整张谱面。"""

    label: str
    undo: Callable[[], None]
    redo: Callable[[], None]
    selection_before: Tuple[str, ...] = ()
    selection_after: Tuple[str, ...] = ()
    size: int = 1          # 估算影响到的物件数量（诊断用）
    # 这一条记录涉及的部分：metadata、notes，或两者都有
    kinds: Tuple[str, ...] = ()


def _combine_undo_records(
    label: str,
    records: Sequence[UndoRecord],
    selection_before: Iterable[str],
    selection_after: Iterable[str],
) -> UndoRecord:
    """把同一次操作的几段撤销记录合成一条，撤销逆序、重做正序执行。"""

    parts = tuple(records)
    kinds = tuple(dict.fromkeys(kind for record in parts for kind in record.kinds))

    def undo() -> None:
        for record in reversed(parts):
            record.undo()

    def redo() -> None:
        for record in parts:
            record.redo()

    return UndoRecord(
        label=label,
        undo=undo,
        redo=redo,
        selection_before=tuple(sorted(selection_before)),
        selection_after=tuple(sorted(selection_after)),
        size=sum(record.size for record in parts),
        kinds=kinds,
    )


class Document:
    def __init__(self, chart: Optional[Chart] = None, path: Optional[str] = None) -> None:
        self.chart = chart or Chart()
        self.path = path
        self.dirty = False
        self.selection: Set[str] = set()
        # 选择集的版本号（渲染脏帧判断用）
        self.selection_revision = 0
        self.clipboard: List[Dict[str, Any]] = []
        self._undo: List[UndoRecord] = []
        self._redo: List[UndoRecord] = []
        self.max_undo = 500
        # 谱面数据的版本号：每次编辑 / 撤销 / 重做 / 换谱面都 +1（供音效时刻表等缓存失效）
        self.revision = 0

    # ------------------------------------------------------------------ 文件
    @property
    def title(self) -> str:
        name = self.chart.metadata.title or DEFAULT_TITLE
        if not self.path:
            return f"{name} *"
        base = os.path.basename(self.path)
        return f"{name} — {base}{' *' if self.dirty else ''}"

    def set_chart(self, chart: Chart, path: Optional[str] = None) -> None:
        self.chart = chart
        self.path = path
        self.dirty = False
        self.revision += 1
        self.selection.clear()
        self.selection_revision += 1
        self._undo.clear()
        self._redo.clear()

    # ------------------------------------------------------------------ 记录
    def commit(self, record: UndoRecord) -> None:
        """提交一条撤销记录（所有编辑命令的唯一入口）。"""
        self._undo.append(record)
        if len(self._undo) > self.max_undo:
            self._undo.pop(0)
        self._redo.clear()
        self.dirty = True
        self.revision += 1          # 谱面数据变了（供缓存失效用）

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str:
        return self._undo[-1].label if self._undo else ""

    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""

    @property
    def content_version(self) -> tuple[int, int, int, int, int, int]:
        """谱面内容、时间轴、轨道数改变和文档命令的统一失效版本。"""

        return (
            self.revision,
            self.chart.revision,
            self.chart.timing.revision,
            id(self.chart.timing),
            self.chart.lane_changes.revision,
            id(self.chart.lane_changes),
        )

    def undo(self) -> bool:
        if not self._undo:
            return False
        record = self._undo.pop()
        record.undo()
        self.selection = {sid for sid in record.selection_before if self.chart.find(sid)}
        self.selection_revision += 1
        self._redo.append(record)
        self.dirty = True
        self.revision += 1
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        record = self._redo.pop()
        record.redo()
        self.selection = {sid for sid in record.selection_after if self.chart.find(sid)}
        self.selection_revision += 1
        self._undo.append(record)
        self.dirty = True
        self.revision += 1
        return True

    # -------------------------------------------------------- 轻量结构编辑
    def _light_state(self) -> Tuple[Any, Any, List[Any], Any]:
        """可撤销的谱面数据：元数据 / 时间轴 / 速度组 / 轨道数改变。"""
        chart = self.chart
        return (
            chart.metadata.to_dict(),
            chart.timing.to_dict(),
            [group.to_dict() for group in chart.speed_groups],
            chart.lane_changes.to_dict(),
        )

    def _restore_light_state(self, state: Tuple[Any, Any, List[Any], Any]) -> None:
        from .chart import Metadata
        from .lanes import LaneChangeMap
        from .speed import SpeedGroup
        from .timing import TimingMap

        metadata, timing, groups, lane_changes = state
        self.chart.metadata = Metadata.from_dict(copy.deepcopy(metadata))
        self.chart.timing = TimingMap.from_dict(copy.deepcopy(timing))
        self.chart.replace_speed_groups(
            [SpeedGroup.from_dict(copy.deepcopy(g)) for g in groups]
        )
        self.chart.lane_changes = LaneChangeMap.from_dict(copy.deepcopy(lane_changes))
        if not any(g.is_default for g in self.chart.speed_groups):
            self.chart.speed_groups.insert(0, SpeedGroup.default())
        self.chart.speed_groups.sort(key=lambda g: g.id)
        self.chart._repair_groups()
        self.chart.invalidate_order()

    def _light_record(
        self,
        label: str,
        before: Tuple[Any, Any, List[Any], Any],
        after: Tuple[Any, Any, List[Any], Any],
        selection_before: Iterable[str],
        selection_after: Iterable[str],
    ) -> UndoRecord:
        return UndoRecord(
            label,
            undo=lambda: self._restore_light_state(before),
            redo=lambda: self._restore_light_state(after),
            selection_before=tuple(sorted(selection_before)),
            selection_after=tuple(sorted(selection_after)),
            size=1,
            kinds=(CHANGE_METADATA,),
        )

    def apply(self, label: str, func: Callable[[], Any]) -> Any:
        """修改元数据 / BPM / 速度组等谱面数据（只记录这些结构的改动前值）。

        与谱面无关的视图 / 其他设置请直接改值 —— 它们不进撤销栈。
        """
        before = self._light_state()
        snapshot_before = copy.deepcopy(before)
        result = func()
        after = self._light_state()
        if after == snapshot_before:
            return result
        # 时序 / 速度组 / 轨道数改变会影响物件位置与形状，统一递增谱面内容版本。
        self.chart.invalidate_order()
        selection_before = tuple(sorted(self.selection))
        record = self._light_record(
            label, snapshot_before, after, selection_before, selection_before
        )
        self.commit(record)
        return result

    # ------------------------------------------------------------------ 物件工具
    def _insert_note_data(self, data: Dict[str, Any]) -> Note:
        note = note_from_dict(copy.deepcopy(data))
        self.chart.add(note)
        return note

    def _apply_notes_state(
        self, remove_ids: Sequence[str], insert_data: Sequence[Dict[str, Any]]
    ) -> None:
        """先把这些 id 删掉，再按数据重建（撤销/重做共用）。"""
        if remove_ids:
            self.chart.remove(list(remove_ids))
        for item in insert_data:
            self._insert_note_data(item)
        self.chart.invalidate_order()

    def _notes_record(
        self,
        label: str,
        before: Sequence[Dict[str, Any]],
        after: Sequence[Dict[str, Any]],
        selection_before: Iterable[str],
        selection_after: Iterable[str],
    ) -> UndoRecord:
        before_data = [copy.deepcopy(dict(item)) for item in before]
        after_data = [copy.deepcopy(dict(item)) for item in after]
        before_ids = [str(item["id"]) for item in before_data]
        after_ids = [str(item["id"]) for item in after_data]
        return UndoRecord(
            label,
            undo=lambda: self._apply_notes_state(after_ids, before_data),
            redo=lambda: self._apply_notes_state(before_ids, after_data),
            selection_before=tuple(sorted(selection_before)),
            selection_after=tuple(sorted(selection_after)),
            size=len(before_data) + len(after_data),
            kinds=(CHANGE_NOTES,),
        )

    def apply_combined(
        self,
        label: str,
        *,
        metadata_update: Optional[Callable[[], None]] = None,
        remove_ids: Iterable[str] = (),
        add_notes: Sequence[Note] = (),
        select_added: bool = True,
    ) -> List[Note]:
        """在同一撤销步骤内修改谱面级数据并删除 / 新增物件。

        ``metadata_update`` 只应修改元数据、时间轴、速度组或轨道数改变；
        ``add_notes`` 中的 id 被忽略，由文档分配新 id。默认把新增物件并入选择。
        没有实际差异时不提交撤销记录。返回实际新增的物件列表。
        """

        additions = list(add_notes)
        for note in additions:
            if not isinstance(note, Note):
                raise TypeError("新增物件必须是 Note。")
        addition_data = [
            ("L" if isinstance(note, LaneNote) else "M", copy.deepcopy(note.to_dict()))
            for note in additions
        ]

        remove_id_list: List[str] = []
        seen_remove: Set[str] = set()
        for raw_id in remove_ids:
            note_id = str(raw_id)
            if note_id not in seen_remove:
                seen_remove.add(note_id)
                remove_id_list.append(note_id)
        removed_notes = [
            note
            for note_id in remove_id_list
            if (note := self.chart.find(note_id)) is not None
        ]
        removed_ids = [note.id for note in removed_notes]
        removed_data = [note.to_dict() for note in removed_notes]
        selection_before = tuple(sorted(self.selection))
        before_state = self._light_state()

        metadata_changed = False
        if metadata_update is not None:
            try:
                metadata_update()
            except BaseException:
                self._restore_light_state(copy.deepcopy(before_state))
                raise
            metadata_changed = self._light_state() != before_state

        created: List[Note] = []
        try:
            if removed_ids:
                self.chart.remove(removed_ids)
            for prefix, data in addition_data:
                data["id"] = self.chart.new_note_id(prefix)
                created.append(self._insert_note_data(data))
        except BaseException:
            self._apply_notes_state(
                [note.id for note in created],
                removed_data,
            )
            self._restore_light_state(copy.deepcopy(before_state))
            raise

        selection_after = set(selection_before)
        selection_after.difference_update(removed_ids)
        if select_added:
            selection_after.update(note.id for note in created)
        selection_after_tuple = tuple(sorted(selection_after))

        if not metadata_changed and not removed_data and not created:
            return []
        # 元数据更新可能同时替换时序 / 速度组 / 轨道数改变，重建几何缓存版本。
        self.chart.invalidate_order()

        if selection_after != set(selection_before):
            self.selection = selection_after
            self.selection_revision += 1
        records: List[UndoRecord] = []
        if metadata_changed:
            # 记录完整终态：速度组的 note_ids 还包含本次新增物件的归属。
            records.append(
                self._light_record(
                    label,
                    before_state,
                    self._light_state(),
                    selection_before,
                    selection_after_tuple,
                )
            )
        if removed_data or created:
            records.append(
                self._notes_record(
                    label,
                    removed_data,
                    [note.to_dict() for note in created],
                    selection_before,
                    selection_after_tuple,
                )
            )
        record = _combine_undo_records(
            label, records, selection_before, selection_after_tuple
        )
        self.commit(record)
        return created

    # ------------------------------------------------------------------ 选择
    def select_only(self, note_ids: Iterable[str]) -> None:
        self.selection = {str(i) for i in note_ids}
        self.selection_revision += 1

    def select_all(self) -> None:
        self.selection = {n.id for n in self.chart.all_notes()}
        self.selection_revision += 1

    def clear_selection(self) -> None:
        self.selection.clear()
        self.selection_revision += 1

    def xor_selection(self, note_ids: Iterable[str]) -> None:
        """Ctrl 选择：把新选择并入，两个集合的交集被移出（对称差）。"""
        self.selection ^= {str(i) for i in note_ids}
        self.selection_revision += 1

    def selected_notes(self) -> List[Note]:
        return self.chart.find_many(self.selection)

    def single_selected(self) -> Optional[Note]:
        if len(self.selection) != 1:
            return None
        return self.chart.find(next(iter(self.selection)))

    # ------------------------------------------------------------------ 编辑
    def add_note(self, note: Note, label: str = "放置物件", select: bool = True) -> Note:
        selection_before = set(self.selection)
        self.chart.add(note)
        data = note.to_dict()
        if select:
            self.select_only([note.id])
        self.commit(
            self._notes_record(label, [], [data], selection_before, self.selection)
        )
        return note

    def delete_notes(self, note_ids: Iterable[str], label: str = "删除物件") -> List[Note]:
        ids = [str(i) for i in note_ids]
        if not ids:
            return []
        selection_before = set(self.selection)
        removed = self.chart.remove(ids)
        self.selection -= set(ids)
        self.selection_revision += 1
        data = [note.to_dict() for note in removed]
        self.commit(
            self._notes_record(label, data, [], selection_before, self.selection)
        )
        return removed

    def copy_selection(self) -> int:
        notes = self.selected_notes()
        self.clipboard = [n.to_dict() for n in notes]
        return len(self.clipboard)

    def cut_selection(self, label: str = "剪切物件") -> int:
        """剪切 = 复制到剪贴板 + 删除选中物件（整体只占一步撤销）。

        复制只写剪贴板，不进撤销栈；删除提交一条记录，因此撤销会把物件与当时的
        选择一起恢复，重做再删一次，剪贴板内容不受撤销影响。
        """
        count = self.copy_selection()
        if count:
            self.delete_notes(list(self.selection), label=label)
        return count

    def paste_clipboard(self, base_beat: float, label: str = "粘贴物件") -> List[Note]:
        """把剪贴板内容粘贴到 base_beat：轨道/水平位置不动，只平移时间。"""
        if not self.clipboard:
            return []
        heads = [clip_head(d) for d in self.clipboard]
        offset = float(base_beat) - min(heads)
        selection_before = set(self.selection)
        created: List[Note] = []
        for data in self.clipboard:
            note = note_from_dict(copy.deepcopy(data))
            note.id = self.chart.new_note_id("L" if isinstance(note, LaneNote) else "M")
            note.shift(offset)
            if isinstance(note, LaneNote):
                note.normalize()
            self.chart.add(note)
            created.append(note)
        self.select_only([n.id for n in created])
        self.commit(
            self._notes_record(
                label,
                [],
                [n.to_dict() for n in created],
                selection_before,
                self.selection,
            )
        )
        return created

    def mirror_notes(self, note_ids: Iterable[str], label: str = "镜像") -> int:
        ids = [str(i) for i in note_ids]
        notes = self.chart.find_many(ids)
        if not notes:
            return 0
        before = [note.to_dict() for note in notes]
        for note in notes:
            note.mirrored()
        after = [note.to_dict() for note in notes]
        self.commit(
            self._notes_record(label, before, after, self.selection, self.selection)
        )
        self.chart.invalidate_order()
        return len(notes)

    def replace_note(
        self, note_id: str, data: Dict[str, Any], label: str = "编辑物件"
    ) -> Optional[Note]:
        """用新的数据替换一个物件；保持 id，未提供 group 时沿用原组。"""
        old = self.chart.find(note_id)
        if old is None:
            return None
        before = old.to_dict()
        new_data = dict(data)
        new_data["id"] = old.id
        new_data.setdefault("group", old.group)
        self._apply_notes_state([old.id], [new_data])
        self.chart.invalidate_order()
        self.commit(
            self._notes_record(label, [before], [new_data], self.selection, self.selection)
        )
        return self.chart.find(note_id)

    def set_selection_group(self, gid: int, label: str = "设置速度组") -> int:
        ids = list(self.selection)
        if not ids:
            return 0
        notes = self.chart.find_many(ids)
        before = [note.to_dict() for note in notes]
        self.chart.assign_group(ids, gid)
        after = [note.to_dict() for note in notes]
        self.commit(
            self._notes_record(label, before, after, self.selection, self.selection)
        )
        return len(ids)
