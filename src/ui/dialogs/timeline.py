"""时间轴、轨道数改变与速度组对话框。"""

from __future__ import annotations
import math
from typing import (
    List,
    Optional,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)
import config
from model.document import Document
from model.lanes import (
    LaneChangeEvent,
    LaneChangeMap,
    validate_lane_change_events,
)
from model.speed import (
    SpeedGroup,
    SpeedSegment,
)
from model.timing import (
    BpmSegment,
    TimingMap,
)
from .bpm_wizard import BpmWizardDialog
from ..theme import Theme
from .common import (
    parse_float,
    parse_int,
    show_error,
    show_warning,
    show_info,
    ask_yes_no,
    dim_label,
    heading_label,
    _table,
    _set_table_row,
    BaseDialog,
    run_dialog,
    TextInputDialog,
)


class BpmDialog(BaseDialog):
    title_text = "BPM 与偏移设定"

    def __init__(
        self,
        parent,
        theme: Theme,
        timing: TimingMap,
        beat_hint: str = "",
        audio_path: Optional[str] = None,
    ):
        self.timing = timing
        self.beat_hint = beat_hint
        self.audio_path = audio_path
        self.segments: List[BpmSegment] = [
            BpmSegment(s.start_beat, s.bpm, s.beats_per_bar) for s in timing.segments
        ]
        super().__init__(parent, theme)

    def _build(self) -> None:
        head = QFormLayout()
        self.e_offset = QLineEdit(f"{self.timing.offset_ms:.3f}")
        self.e_offset.setMaximumWidth(160)
        head.addRow("偏移（毫秒）", self.e_offset)
        self.body_layout.addLayout(head)

        self.tree = _table()
        self.tree.setColumnCount(3)
        self.tree.setHorizontalHeaderLabels(["起始拍", "BPM", "每小节拍数"])
        self.tree.setMinimumHeight(230)
        self.tree.itemSelectionChanged.connect(self._on_select)
        self.body_layout.addWidget(self.tree, 1)

        form_box = QGroupBox("编辑选中项")
        form = QHBoxLayout(form_box)
        form.setContentsMargins(8, 10, 8, 8)
        self.e_start = QLineEdit("0")
        self.e_bpm = QLineEdit("120")
        self.e_bar = QLineEdit("4")
        for label, widget in (
            ("起始拍", self.e_start),
            ("BPM", self.e_bpm),
            ("每小节拍数", self.e_bar),
        ):
            widget.setFixedWidth(100)
            form.addWidget(QLabel(label))
            form.addWidget(widget)
        form.addStretch(1)
        self.body_layout.addWidget(form_box)

        buttons = QHBoxLayout()
        upsert = QPushButton("新增/更新")
        upsert.clicked.connect(self._upsert)
        delete = QPushButton("删除选中")
        delete.clicked.connect(self._delete)
        detect = QPushButton("自动测定 BPM…")
        detect.clicked.connect(self._auto_detect)
        buttons.addWidget(upsert)
        buttons.addWidget(delete)
        buttons.addStretch(1)
        buttons.addWidget(detect)
        self.body_layout.addLayout(buttons)
        if self.beat_hint:
            self.body_layout.addWidget(dim_label(self.beat_hint))
        self._refresh()

    def _refresh(self) -> None:
        self.tree.blockSignals(True)
        self.tree.setRowCount(len(self.segments))
        for row, seg in enumerate(self.segments):
            _set_table_row(
                self.tree,
                row,
                (f"{seg.start_beat:g}", f"{seg.bpm:g}", seg.beats_per_bar),
            )
        self.tree.blockSignals(False)
        if self.segments:
            self.tree.selectRow(0)
            self._load(0)

    def _load(self, index: int) -> None:
        if not 0 <= index < len(self.segments):
            return
        seg = self.segments[index]
        self.e_start.setText(f"{seg.start_beat:g}")
        self.e_bpm.setText(f"{seg.bpm:g}")
        self.e_bar.setText(str(seg.beats_per_bar))

    def _selected_index(self) -> Optional[int]:
        row = self.tree.currentRow()
        return row if 0 <= row < len(self.segments) else None

    def _on_select(self) -> None:
        index = self._selected_index()
        if index is not None:
            self._load(index)

    def _read_form(self) -> Optional[BpmSegment]:
        start = parse_float(self.e_start.text(), -1.0)
        bpm = parse_float(self.e_bpm.text(), -1.0)
        bar = parse_int(self.e_bar.text(), -1)
        if start < 0 or not config.is_valid_bpm(bpm) or bar < 0:
            show_error(
                self,
                "数值错误",
                f"起始拍需 ≥ 0，BPM 需为大于 {config.BPM_MIN:g} 且不超过 "
                f"{config.BPM_MAX:g} 的有限数，每小节拍数需 ≥ 0。",
            )
            return None
        return BpmSegment(start, bpm, bar)

    def _upsert(self) -> None:
        seg = self._read_form()
        if seg is None:
            return
        self.segments = [
            s for s in self.segments if abs(s.start_beat - seg.start_beat) > 1e-9
        ]
        self.segments.append(seg)
        self._sort_and_refresh(seg.start_beat)

    def _delete(self) -> None:
        index = self._selected_index()
        if index is None:
            return
        if index == 0 or abs(self.segments[index].start_beat) < 1e-9:
            show_warning(self, "不可删除", "从第 0 拍开始的一项不允许删除，只能修改。")
            return
        del self.segments[index]
        self._sort_and_refresh()

    def _sort_and_refresh(self, focus_beat: Optional[float] = None) -> None:
        self.segments.sort(key=lambda s: s.start_beat)
        unique: List[BpmSegment] = []
        for seg in self.segments:
            if unique and abs(unique[-1].start_beat - seg.start_beat) < 1e-9:
                unique[-1] = seg
            else:
                unique.append(seg)
        self.segments = unique or [
            BpmSegment(0.0, config.DEFAULT_BPM, config.DEFAULT_BEATS_PER_BAR)
        ]
        self.segments[0].start_beat = 0.0
        self._refresh()
        if focus_beat is None:
            return
        for index, seg in enumerate(self.segments):
            if abs(seg.start_beat - focus_beat) < 1e-9:
                self.tree.selectRow(index)
                self._load(index)
                break

    def _auto_detect(self) -> None:
        if not self.audio_path:
            show_error(self, "自动测定 BPM", "当前谱面没有可用的音频文件。")
            return
        candidate = run_dialog(BpmWizardDialog, self, self.theme, self.audio_path)
        if candidate is None:
            return
        self.segments = [
            BpmSegment(0.0, round(float(candidate.bpm), 3), config.DEFAULT_BEATS_PER_BAR)
        ]
        self.e_offset.setText(f"{candidate.offset_ms:.3f}")
        self._sort_and_refresh(0.0)

    def _ok(self) -> None:
        offset = parse_float(self.e_offset.text(), 0.0)
        self.result = TimingMap(
            [BpmSegment(s.start_beat, s.bpm, s.beats_per_bar) for s in self.segments],
            offset,
        )
        self.accept()


class LaneChangeDialog(BaseDialog):
    title_text = "轨道数改变设置"

    def __init__(
        self,
        parent,
        theme: Theme,
        lane_changes: LaneChangeMap,
        beat_hint: str = "",
    ) -> None:
        self.events: List[LaneChangeEvent] = list(lane_changes.events)
        self.beat_hint = beat_hint
        self._kind_labels = [
            config.LANE_CHANGE_TYPE_LABELS[kind] for kind in config.LANE_CHANGE_TYPES
        ]
        super().__init__(parent, theme)

    def _build(self) -> None:
        self.tree = _table()
        self.tree.setColumnCount(3)
        self.tree.setHorizontalHeaderLabels(["类型", "开始拍", "结束拍"])
        self.tree.setMinimumHeight(220)
        self.tree.itemSelectionChanged.connect(self._on_select)
        self.body_layout.addWidget(self.tree, 1)

        box = QGroupBox("编辑选中项")
        form = QHBoxLayout(box)
        form.setContentsMargins(8, 10, 8, 8)
        self.c_kind = QComboBox()
        self.c_kind.addItems(self._kind_labels)
        self.e_start = QLineEdit("0")
        self.e_end = QLineEdit("2")
        for label, widget in (
            ("类型", self.c_kind),
            ("开始拍", self.e_start),
            ("结束拍", self.e_end),
        ):
            form.addWidget(QLabel(label))
            form.addWidget(widget)
        form.addStretch(1)
        self.body_layout.addWidget(box)

        buttons = QHBoxLayout()
        upsert = QPushButton("新增/更新")
        upsert.clicked.connect(self._upsert)
        delete = QPushButton("删除选中")
        delete.clicked.connect(self._delete)
        buttons.addWidget(upsert)
        buttons.addWidget(delete)
        buttons.addStretch(1)
        self.body_layout.addLayout(buttons)
        self.body_layout.addWidget(
            dim_label(
                "三条临时轨道始终同时淡入 / 淡出。首个事件之前它们不存在，"
                "所以第一个事件必须是淡入；淡入与淡出必须交替且不能重叠。"
                "顺序在点「确定」时检查。"
            )
        )
        if self.beat_hint:
            self.body_layout.addWidget(dim_label(self.beat_hint))
        self._refresh()

    def _refresh(self, focus_start: Optional[float] = None) -> None:
        self.tree.blockSignals(True)
        self.tree.setRowCount(len(self.events))
        for row, event in enumerate(self.events):
            _set_table_row(
                self.tree,
                row,
                (
                    config.LANE_CHANGE_TYPE_LABELS.get(event.kind, event.kind),
                    f"{event.start_beat:g}",
                    f"{event.end_beat:g}",
                ),
            )
        self.tree.blockSignals(False)
        if not self.events:
            return
        target = 0
        if focus_start is not None:
            for index, event in enumerate(self.events):
                if abs(event.start_beat - focus_start) <= 1e-9:
                    target = index
                    break
        self.tree.selectRow(target)
        self._load(target)

    def _load(self, index: int) -> None:
        event = self.events[index]
        self.c_kind.setCurrentText(
            config.LANE_CHANGE_TYPE_LABELS.get(event.kind, self._kind_labels[0])
        )
        self.e_start.setText(f"{event.start_beat:g}")
        self.e_end.setText(f"{event.end_beat:g}")

    def _selected_index(self) -> Optional[int]:
        row = self.tree.currentRow()
        return row if 0 <= row < len(self.events) else None

    def _on_select(self) -> None:
        index = self._selected_index()
        if index is not None:
            self._load(index)

    def _read_form(self) -> Optional[LaneChangeEvent]:
        kind_index = self.c_kind.currentIndex()
        kind = (
            config.LANE_CHANGE_TYPES[kind_index]
            if 0 <= kind_index < len(config.LANE_CHANGE_TYPES)
            else config.LANE_CHANGE_IN
        )
        start = parse_float(self.e_start.text(), float("nan"))
        end = parse_float(self.e_end.text(), float("nan"))
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or end <= start + 1e-9
        ):
            show_error(
                self,
                "数值错误",
                "开始拍和结束拍需为有限数值，结束拍必须大于开始拍。",
            )
            return None
        return LaneChangeEvent(kind, start, end)

    def _upsert(self) -> None:
        event = self._read_form()
        if event is None:
            return
        candidate = [
            item for item in self.events if abs(item.start_beat - event.start_beat) > 1e-9
        ]
        candidate.append(event)
        self.events = sorted(candidate, key=lambda item: (item.start_beat, item.end_beat))
        self._refresh(event.start_beat)

    def _delete(self) -> None:
        index = self._selected_index()
        if index is None:
            return
        self.events = [item for pos, item in enumerate(self.events) if pos != index]
        self._refresh()

    def _ok(self) -> None:
        error = validate_lane_change_events(self.events)
        if error:
            show_error(self, "事件顺序错误", error)
            return
        self.result = LaneChangeMap(self.events)
        self.accept()


class SpeedGroupDialog(BaseDialog):
    title_text = "速度组"
    ok_text = "关闭"

    def __init__(self, parent, theme: Theme, document: Document, beat_hint: str = "") -> None:
        self.document = document
        self.beat_hint = beat_hint
        self.changed = False
        super().__init__(parent, theme)
        self.resize(940, 560)

    def _build(self) -> None:
        layout = QHBoxLayout()
        left = QVBoxLayout()
        right = QVBoxLayout()
        layout.addLayout(left, 1)
        layout.addLayout(right, 1)

        left.addWidget(heading_label("速度组列表"))
        self.tree = _table()
        self.tree.setColumnCount(3)
        self.tree.setHorizontalHeaderLabels(["编号", "名称", "物件数"])
        self.tree.itemSelectionChanged.connect(self._refresh_segments)
        left.addWidget(self.tree, 1)

        row = QHBoxLayout()
        for text, command in (
            ("新建组", self._new_group),
            ("复制组", self._clone_group),
            ("重命名", self._rename_group),
            ("删除组", self._delete_group),
        ):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, cmd=command: cmd())
            row.addWidget(button)
        row.addStretch(1)
        left.addLayout(row)
        assign = QPushButton("把当前选择加入该组")
        assign.clicked.connect(self._assign_selection)
        left.addWidget(assign)
        left.addWidget(dim_label("默认组不可删除；删除其它组时物件会回到默认组。"))

        right.addWidget(heading_label("流速列表"))
        self.seg_tree = _table()
        self.seg_tree.setColumnCount(2)
        self.seg_tree.setHorizontalHeaderLabels(["起始拍", "流速倍率"])
        self.seg_tree.itemSelectionChanged.connect(self._on_seg_select)
        right.addWidget(self.seg_tree, 1)
        form = QHBoxLayout()
        self.e_start = QLineEdit("0")
        self.e_mult = QLineEdit("1")
        for label, widget in (("起始拍", self.e_start), ("倍率", self.e_mult)):
            widget.setFixedWidth(90)
            form.addWidget(QLabel(label))
            form.addWidget(widget)
        form.addStretch(1)
        right.addLayout(form)
        btns = QHBoxLayout()
        upsert = QPushButton("新增/更新")
        upsert.clicked.connect(self._upsert_segment)
        delete = QPushButton("删除选中")
        delete.clicked.connect(self._delete_segment)
        btns.addWidget(upsert)
        btns.addWidget(delete)
        btns.addStretch(1)
        right.addLayout(btns)
        right.addWidget(
            dim_label(
                "倍率可为正数、0 或负数：0 表示停留，负数表示反向运动。\n"
                "第 0 拍开始的一项不可删除，只能修改。"
            )
        )
        if self.beat_hint:
            right.addWidget(dim_label(self.beat_hint))
        self.body_layout.addLayout(layout, 1)
        self._refresh_groups()

    def _current_group(self) -> Optional[SpeedGroup]:
        row = self.tree.currentRow()
        if row < 0:
            return None
        item = self.tree.item(row, 0)
        if item is None:
            return None
        try:
            return self.document.chart.group_by_id(int(item.text()))
        except (TypeError, ValueError):
            return None

    def _refresh_groups(self, focus: Optional[int] = None) -> None:
        chart = self.document.chart
        groups = sorted(chart.speed_groups, key=lambda g: g.id)
        self.tree.blockSignals(True)
        self.tree.setRowCount(len(groups))
        for row, group in enumerate(groups):
            name = group.name + ("（默认）" if group.is_default else "")
            _set_table_row(self.tree, row, (group.id, name, len(group.note_ids)))
        self.tree.blockSignals(False)
        target = focus if focus is not None else (groups[0].id if groups else 0)
        for row, group in enumerate(groups):
            if group.id == target:
                self.tree.selectRow(row)
                break
        self._refresh_segments()

    def _refresh_segments(self) -> None:
        group = self._current_group()
        self.seg_tree.blockSignals(True)
        if group is None:
            self.seg_tree.setRowCount(0)
            self.seg_tree.blockSignals(False)
            return
        self.seg_tree.setRowCount(len(group.segments))
        for row, seg in enumerate(group.segments):
            _set_table_row(self.seg_tree, row, (f"{seg.start_beat:g}", f"{seg.multiplier:g}"))
        self.seg_tree.blockSignals(False)
        if group.segments:
            self.seg_tree.selectRow(0)
            self._on_seg_select()

    def _on_seg_select(self) -> None:
        group = self._current_group()
        row = self.seg_tree.currentRow()
        if group is None or row < 0 or row >= len(group.segments):
            return
        seg = group.segments[row]
        self.e_start.setText(f"{seg.start_beat:g}")
        self.e_mult.setText(f"{seg.multiplier:g}")

    def _new_group(self) -> None:
        name = f"速度组{len(self.document.chart.speed_groups)}"
        group = self.document.apply(
            "新建速度组", lambda: self.document.chart.add_group(name)
        )
        self.changed = True
        self._refresh_groups(group.id)

    def _clone_group(self) -> None:
        group = self._current_group()
        if group is None:
            return
        clone = self.document.apply(
            "复制速度组",
            lambda: self.document.chart.add_group(
                group.name + " 副本",
                [SpeedSegment(s.start_beat, s.multiplier) for s in group.segments],
            ),
        )
        self.changed = True
        self._refresh_groups(clone.id)

    def _rename_group(self) -> None:
        group = self._current_group()
        if group is None:
            return
        name = run_dialog(TextInputDialog, self, self.theme, "重命名速度组", "组名称：", group.name)
        if name:
            self.document.apply("重命名速度组", lambda: setattr(group, "name", name))
            self.changed = True
            self._refresh_groups(group.id)

    def _delete_group(self) -> None:
        group = self._current_group()
        if group is None:
            return
        if group.is_default:
            show_warning(self, "不可删除", "默认组不可删除，只能编辑。")
            return
        if not ask_yes_no(self, "删除速度组", f"删除「{group.name}」？组内物件会回到默认组。"):
            return
        self.document.apply("删除速度组", lambda: self.document.chart.delete_group(group.id))
        self.changed = True
        self._refresh_groups(config.DEFAULT_GROUP_ID)

    def _assign_selection(self) -> None:
        group = self._current_group()
        if group is None:
            return
        ids = sorted(self.document.selection)
        if not ids:
            show_info(self, "没有选择", "请先在画布上选择物件。")
            return
        self.document.apply("设置速度组", lambda: self.document.chart.assign_group(ids, group.id))
        self.changed = True
        self._refresh_groups(group.id)

    def _upsert_segment(self) -> None:
        group = self._current_group()
        if group is None:
            return
        start = parse_float(self.e_start.text(), -1.0)
        mult = parse_float(self.e_mult.text(), 1.0)
        if start < 0:
            show_error(self, "数值错误", "起始拍需 ≥ 0。")
            return
        segments = [SpeedSegment(s.start_beat, s.multiplier) for s in group.segments]
        segments = [s for s in segments if abs(s.start_beat - start) > 1e-9]
        segments.append(SpeedSegment(start, mult))
        self.document.apply("编辑流速列表", lambda: group.set_segments(segments))
        self.changed = True
        self._refresh_segments()

    def _delete_segment(self) -> None:
        group = self._current_group()
        row = self.seg_tree.currentRow()
        if group is None or row < 0 or row >= len(group.segments):
            return
        if row == 0 or abs(group.segments[row].start_beat) < 1e-9:
            show_warning(self, "不可删除", "第 0 拍开始的一项不可删除，只能修改。")
            return
        segments = [s for i, s in enumerate(group.segments) if i != row]
        self.document.apply("编辑流速列表", lambda: group.set_segments(segments))
        self.changed = True
        self._refresh_segments()

    def _ok(self) -> None:
        self.result = self.changed
        self.accept()
