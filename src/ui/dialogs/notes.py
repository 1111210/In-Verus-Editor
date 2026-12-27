"""元数据与物件编辑对话框。"""

from __future__ import annotations
import os
from typing import (
    Optional,
    Sequence,
)
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QWidget,
)
import config
from model.chart import (
    DEFAULT_TITLE,
    Metadata,
)
from model.lanes import (
    lane_position_from_label,
    lane_selection_labels,
    lane_ui_text,
)
from model.notes import (
    BoundaryCurve,
    ForbiddenRegion,
    LaneNote,
    MouseRegion,
    MouseSlide,
    Note,
)
from model.speed import SpeedGroup
from ..theme import Theme
from .common import (
    parse_float,
    dim_label,
    heading_label,
    BaseDialog,
)


class MetadataDialog(BaseDialog):
    title_text = "元数据设置"

    def __init__(self, parent, theme: Theme, metadata: Metadata, chart_path: Optional[str]) -> None:
        self.metadata = metadata
        self.chart_path = chart_path
        self.audio_source: Optional[str] = None
        super().__init__(parent, theme)

    def _build(self) -> None:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.e_title = QLineEdit(self.metadata.title)
        self.e_artist = QLineEdit(self.metadata.artist)
        self.e_diff_name = QLineEdit(self.metadata.difficulty_name)
        self.e_diff_level = QLineEdit(self.metadata.difficulty_level)
        self.e_author = QLineEdit(self.metadata.author)
        for label, widget in (
            ("歌曲名称", self.e_title),
            ("歌手", self.e_artist),
            ("关卡难度名", self.e_diff_name),
            ("难度等级", self.e_diff_level),
            ("作者", self.e_author),
        ):
            widget.setMinimumWidth(330)
            form.addRow(label, widget)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        self.e_audio = QLineEdit(self.metadata.audio_file)
        pick = QPushButton("选择文件…", row)
        pick.clicked.connect(self._pick_audio)
        row_layout.addWidget(self.e_audio, 1)
        row_layout.addWidget(pick)
        form.addRow("音频文件名", row)
        self.body_layout.addLayout(form)

    def _pick_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择歌曲音频",
            "",
            "音频文件 (*.mp3 *.ogg *.wav *.flac *.m4a *.aac *.opus);;全部文件 (*.*)",
        )
        if not path:
            return
        self.audio_source = path
        shown = os.path.basename(path) if self.chart_path else path
        self.e_audio.setText(shown)

    def _ok(self) -> None:
        self.result = {
            "title": self.e_title.text().strip() or DEFAULT_TITLE,
            "artist": self.e_artist.text().strip(),
            "difficulty_name": self.e_diff_name.text().strip(),
            "difficulty_level": self.e_diff_level.text().strip(),
            "author": self.e_author.text().strip(),
            "audio_file": self.e_audio.text().strip(),
            "audio_source": self.audio_source,
        }
        self.accept()


class NoteEditDialog(BaseDialog):
    title_text = "编辑物件"

    def __init__(
        self,
        parent,
        theme: Theme,
        note: Note,
        beat_hint: str = "",
        speed_groups: Sequence[SpeedGroup] | None = None,
    ) -> None:
        self.note = note
        self.beat_hint = beat_hint
        groups = list(speed_groups or [SpeedGroup.default()])
        self.speed_groups = sorted(groups, key=lambda group: group.id)
        super().__init__(parent, theme)

    def _group_label(self, group: SpeedGroup) -> str:
        suffix = "（默认）" if group.is_default else ""
        return f"{group.id} · {group.name}{suffix}"

    @staticmethod
    def _combo(values: Sequence[str], current: str) -> QComboBox:
        combo = QComboBox()
        combo.addItems(list(values))
        if current in values:
            combo.setCurrentText(current)
        return combo

    def _build(self) -> None:
        note = self.note
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.body_layout.addLayout(form)
        if isinstance(note, LaneNote):
            self.body_layout.insertWidget(
                0, heading_label(f"{note.id} · 6K 下落式物件")
            )
            labels = lane_selection_labels()
            self.c_lane_start = self._combo(labels, lane_ui_text(note.lane_start))
            self.c_lane_end = self._combo(labels, lane_ui_text(note.lane_end))
            self.e_beat_start = QLineEdit(f"{note.beat_start:g}")
            self.e_beat_end = QLineEdit(f"{note.beat_end:g}")
            form.addRow("开始轨道", self.c_lane_start)
            form.addRow("结束轨道", self.c_lane_end)
            form.addRow("开始拍", self.e_beat_start)
            form.addRow("结束拍", self.e_beat_end)
            hint_text = "临时轨道在谱面文件中的编号：1.5 / 2.5 / 3.5（9K 模式第 3 / 5 / 7 轨）。"
        elif isinstance(note, MouseRegion):
            label = "禁区" if isinstance(note, ForbiddenRegion) else "空域"
            self.body_layout.insertWidget(0, heading_label(f"{note.id} · {label}"))
            self.e_beat_start = QLineEdit(f"{note.beat_start:g}")
            self.e_beat_end = QLineEdit(f"{note.beat_end:g}")
            form.addRow("开始拍", self.e_beat_start)
            form.addRow("结束拍", self.e_beat_end)
            self.body_layout.addWidget(heading_label("左边界"))
            left_form = QFormLayout()
            self.e_left_start = QLineEdit(f"{note.left.start:g}")
            self.e_left_end = QLineEdit(f"{note.left.end:g}")
            self.c_left_ease = self._combo(
                [config.EASE_LABELS[e] for e in config.EASE_CHOICES],
                config.EASE_LABELS[note.left.ease],
            )
            left_form.addRow("开始位置", self.e_left_start)
            left_form.addRow("结束位置", self.e_left_end)
            left_form.addRow("线型", self.c_left_ease)
            self.body_layout.addLayout(left_form)
            self.body_layout.addWidget(heading_label("右边界"))
            right_form = QFormLayout()
            self.e_right_start = QLineEdit(f"{note.right.start:g}")
            self.e_right_end = QLineEdit(f"{note.right.end:g}")
            self.c_right_ease = self._combo(
                [config.EASE_LABELS[e] for e in config.EASE_CHOICES],
                config.EASE_LABELS[note.right.ease],
            )
            right_form.addRow("开始位置", self.e_right_start)
            right_form.addRow("结束位置", self.e_right_end)
            right_form.addRow("线型", self.c_right_ease)
            self.body_layout.addLayout(right_form)
            hint_text = "位置以合法区域最左侧为 0、最右侧为 1，允许超出。"
        elif isinstance(note, MouseSlide):
            self.body_layout.insertWidget(0, heading_label(f"{note.id} · 鼠标滑键"))
            self.e_beat = QLineEdit(f"{note.beat:g}")
            self.e_x_start = QLineEdit(f"{note.x_start:g}")
            self.e_x_end = QLineEdit(f"{note.x_end:g}")
            form.addRow("判定拍", self.e_beat)
            form.addRow("起始位置", self.e_x_start)
            form.addRow("结束位置", self.e_x_end)
            hint_text = ""
        else:  # pragma: no cover
            self.body_layout.insertWidget(0, heading_label("未知物件类型"))
            hint_text = ""
        self.c_group = QComboBox()
        for group in self.speed_groups:
            self.c_group.addItem(self._group_label(group), group.id)
        current_index = next(
            (i for i, group in enumerate(self.speed_groups) if group.id == note.group), 0
        )
        self.c_group.setCurrentIndex(current_index)
        form.addRow("所属时间组", self.c_group)
        if hint_text:
            self.body_layout.addWidget(dim_label(hint_text))
        if self.beat_hint:
            self.body_layout.addWidget(dim_label(self.beat_hint))

    def _selected_group_id(self) -> int:
        value = self.c_group.currentData()
        try:
            return int(value)
        except (TypeError, ValueError):
            return self.speed_groups[0].id

    def _ok(self) -> None:
        note = self.note
        ease_by_label = config.EASE_LABEL_TO_VALUE
        group_id = self._selected_group_id()
        if isinstance(note, LaneNote):
            lane_start = lane_position_from_label(self.c_lane_start.currentText())
            lane_end = lane_position_from_label(self.c_lane_end.currentText())
            if lane_start is None:
                lane_start = note.lane_start
            if lane_end is None:
                lane_end = note.lane_end
            if lane_start > lane_end:
                lane_start, lane_end = lane_end, lane_start
            beat_start = parse_float(self.e_beat_start.text(), note.beat_start)
            beat_end = parse_float(self.e_beat_end.text(), note.beat_end)
            if beat_end < beat_start:
                beat_end = beat_start
            self.result = {
                "id": note.id,
                "type": note.kind,
                "lane_start": lane_start,
                "lane_end": lane_end,
                "beat_start": beat_start,
                "beat_end": beat_end,
                "group": group_id,
            }
        elif isinstance(note, MouseRegion):
            self.result = {
                "id": note.id,
                "type": note.kind,
                "beat_start": parse_float(self.e_beat_start.text(), note.beat_start),
                "beat_end": parse_float(self.e_beat_end.text(), note.beat_end),
                "left": BoundaryCurve(
                    parse_float(self.e_left_start.text(), note.left.start),
                    parse_float(self.e_left_end.text(), note.left.end),
                    ease_by_label.get(self.c_left_ease.currentText(), config.EASE_LINEAR),
                ).to_dict(),
                "right": BoundaryCurve(
                    parse_float(self.e_right_start.text(), note.right.start),
                    parse_float(self.e_right_end.text(), note.right.end),
                    ease_by_label.get(self.c_right_ease.currentText(), config.EASE_LINEAR),
                ).to_dict(),
                "group": group_id,
            }
        elif isinstance(note, MouseSlide):
            x_start = parse_float(self.e_x_start.text(), note.x_start)
            x_end = parse_float(self.e_x_end.text(), note.x_end)
            if abs(x_end - x_start) < 1e-6:
                x_end = x_start + config.MIN_SLIDE_SPAN
            self.result = {
                "id": note.id,
                "type": note.kind,
                "beat": parse_float(self.e_beat.text(), note.beat),
                "x_start": x_start,
                "x_end": x_end,
                "group": group_id,
            }
        else:  # pragma: no cover
            self.result = {}
        self.accept()
