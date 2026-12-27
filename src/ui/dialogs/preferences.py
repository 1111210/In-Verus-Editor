"""音量、全局设置与快捷键对话框。"""

from __future__ import annotations
import math
import os
import sys
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Tuple,
)
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
import config
from editor_settings import (
    EditorSettings,
    normalize_test_player_path,
)
from model.chart import Chart
from shortcuts import (
    EDITABLE_ACTIONS,
    FIXED_SHORTCUTS,
    normalize_shortcut,
    normalize_shortcuts,
    shortcut_signature,
)
from ..qt_keys import (
    from_qt_key_sequence,
    to_qt_key_sequence,
)
from ..theme import Theme
from .common import (
    ShortcutCaptureEdit,
    parse_float,
    ask_yes_no,
    dim_label,
    heading_label,
    _table,
    BaseDialog,
)


class VolumeDialog(BaseDialog):
    title_text = "音量"

    def __init__(
        self,
        parent,
        theme: Theme,
        chart: Chart,
        settings: Optional[EditorSettings] = None,
    ) -> None:
        source = settings or chart.settings
        self.settings = EditorSettings(
            music_volume=source.music_volume,
            metronome_volume=source.metronome_volume,
            hit_volume=source.hit_volume,
        )
        super().__init__(parent, theme)

    def _build(self) -> None:
        box = QGroupBox("音量")
        form = QFormLayout(box)
        self._sliders: Dict[str, QSlider] = {}
        self._labels: Dict[str, QLabel] = {}
        rows = (
            ("music_volume", "音乐", self.settings.music_volume),
            ("metronome_volume", "节拍音", self.settings.metronome_volume),
            ("hit_volume", "打击音效", self.settings.hit_volume),
        )
        for key, text, value in rows:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(int(round(value * 100)))
            label = QLabel(f"{value * 100:.0f}%")
            label.setFixedWidth(48)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(lambda v, k=key: self._on_volume(k, v))
            row_layout.addWidget(slider, 1)
            row_layout.addWidget(label)
            form.addRow(text, row)
            self._sliders[key] = slider
            self._labels[key] = label
        self.body_layout.addWidget(box)

    def _on_volume(self, key: str, value: int) -> None:
        self._labels[key].setText(f"{value}%")

    def _ok(self) -> None:
        self.result = {
            key: self._sliders[key].value() / 100.0
            for key in ("music_volume", "metronome_volume", "hit_volume")
        }
        self.accept()


class SettingsDialog(BaseDialog):
    title_text = "编辑器设置"

    def __init__(
        self,
        parent,
        theme: Theme,
        chart: Chart,
        settings: Optional[EditorSettings] = None,
        focus_test: bool = False,
    ) -> None:
        self.chart = chart
        source = settings or chart.settings
        self.settings = EditorSettings(
            zoom_seconds=source.zoom_seconds,
            grid_division=source.grid_division,
            horizontal_divisions=source.horizontal_divisions,
            audio_latency_ms=source.audio_latency_ms,
            music_volume=source.music_volume,
            metronome_volume=source.metronome_volume,
            hit_volume=source.hit_volume,
            invert_wheel_scroll=source.invert_wheel_scroll,
            invert_wheel_zoom=source.invert_wheel_zoom,
            region_opacity=source.region_opacity,
            forbidden_opacity=source.forbidden_opacity,
            test_player_path=source.test_player_path,
        )
        super().__init__(parent, theme)
        if focus_test:
            self.e_test_player_path.setFocus()
            self.e_test_player_path.selectAll()

    def _build(self) -> None:
        self.setMinimumWidth(520)
        test_box = QGroupBox("测试谱面")
        test_form = QFormLayout(test_box)
        path_row = QWidget(test_box)
        path_layout = QHBoxLayout(path_row)
        path_layout.setContentsMargins(0, 0, 0, 0)
        path_layout.setSpacing(6)
        self.e_test_player_path = QLineEdit(self.settings.test_player_path, path_row)
        self.e_test_player_path.setObjectName("testPlayerPath")
        self.e_test_player_path.setClearButtonEnabled(True)
        self.e_test_player_browse = QPushButton("浏览…", path_row)
        self.e_test_player_browse.setObjectName("testPlayerBrowse")
        self.e_test_player_browse.clicked.connect(self._browse_test_player)
        path_layout.addWidget(self.e_test_player_path, 1)
        path_layout.addWidget(self.e_test_player_browse)
        test_form.addRow("播放器程序", path_row)
        self.body_layout.addWidget(test_box)

        zoom_box = QGroupBox("缩放")
        zoom_layout = QVBoxLayout(zoom_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("时间短"))
        self.scale = QSlider(Qt.Orientation.Horizontal)
        self.scale.setRange(0, 1000)
        self.scale.valueChanged.connect(self._on_scale)
        row.addWidget(self.scale, 1)
        row.addWidget(QLabel("时间长"))
        zoom_layout.addLayout(row)
        self.zoom_value = QLabel("")
        zoom_layout.addWidget(self.zoom_value)
        zoom_form = QFormLayout()
        self.e_zoom = QLineEdit()
        self.e_zoom.editingFinished.connect(self._apply_zoom_entry)
        zoom_form.addRow("可视秒数", self.e_zoom)
        zoom_layout.addLayout(zoom_form)
        self.body_layout.addWidget(zoom_box)

        latency_box = QGroupBox("系统音频延迟")
        latency_layout = QVBoxLayout(latency_box)
        latency_form = QFormLayout()
        self.e_latency = QLineEdit(f"{self.settings.audio_latency_ms:g}")
        latency_form.addRow("延迟（毫秒）", self.e_latency)
        latency_layout.addLayout(latency_form)
        latency_layout.addWidget(dim_label("允许负数，负值代表声音比软件位置更早。"))
        self.body_layout.addWidget(latency_box)

        wheel_box = QGroupBox("滚轮方向")
        wheel_layout = QVBoxLayout(wheel_box)
        self.check_scroll = QCheckBox("反转滚轮")
        self.check_scroll.setChecked(bool(self.settings.invert_wheel_scroll))
        self.check_zoom = QCheckBox("反转滚轮缩放")
        self.check_zoom.setChecked(bool(self.settings.invert_wheel_zoom))
        wheel_layout.addWidget(self.check_scroll)
        wheel_layout.addWidget(self.check_zoom)
        self.body_layout.addWidget(wheel_box)

        opacity_box = QGroupBox("区域填充不透明度")
        opacity_form = QFormLayout(opacity_box)
        self._opacity_sliders: Dict[str, QSlider] = {}
        self._opacity_labels: Dict[str, QLabel] = {}
        for key, text, value in (
            ("region_opacity", "空域", self.settings.region_opacity),
            ("forbidden_opacity", "禁区", self.settings.forbidden_opacity),
        ):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(int(round(value * 100)))
            label = QLabel(f"{value * 100:.0f}%")
            label.setFixedWidth(48)
            label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            slider.valueChanged.connect(
                lambda v, k=key: self._on_opacity(k, v)
            )
            row_layout.addWidget(slider, 1)
            row_layout.addWidget(label)
            opacity_form.addRow(text, row)
            self._opacity_sliders[key] = slider
            self._opacity_labels[key] = label
        self.body_layout.addWidget(opacity_box)

        from audio import audio_backend_name, audio_backend_state

        backend_box = QGroupBox("音频后端")
        backend_layout = QVBoxLayout(backend_box)
        state = audio_backend_state()
        state_text = {
            "ok": f"{audio_backend_name()}",
            "missing": "silent · 未安装 pygame（执行 pip install -r requirements.txt）",
            "device": "silent · pygame 已安装，但音频设备打不开（请检查系统输出设备或关闭独占声卡的软件）",
        }.get(state, state)
        backend_layout.addWidget(
            dim_label(f"当前：{state_text}\n解释器：{sys.executable}")
        )
        self.body_layout.addWidget(backend_box)
        self._sync_scale_from_value()

    def _browse_test_player(self) -> None:
        current = self.e_test_player_path.text().strip()
        folder = os.path.dirname(current) if current else ""
        filters = (
            "可执行程序 (*.exe);;所有文件 (*.*)"
            if os.name == "nt"
            else "所有文件 (*)"
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "选择播放器程序", folder, filters
        )
        if path:
            self.e_test_player_path.setText(os.path.abspath(path))

    @staticmethod
    def _slider_to_value(t: float) -> float:
        lo, hi = config.ZOOM_MIN_SECONDS, config.ZOOM_MAX_SECONDS
        return lo * (hi / lo) ** float(t)

    @staticmethod
    def _value_to_slider(value: float) -> float:
        lo, hi = config.ZOOM_MIN_SECONDS, config.ZOOM_MAX_SECONDS
        value = min(hi, max(lo, value))
        return math.log(value / lo) / math.log(hi / lo)

    def _sync_scale_from_value(self) -> None:
        self.scale.blockSignals(True)
        self.scale.setValue(int(round(self._value_to_slider(self.settings.zoom_seconds) * 1000)))
        self.scale.blockSignals(False)
        self.e_zoom.setText(f"{self.settings.zoom_seconds:.3g}")
        self._update_zoom_label()

    def _on_scale(self, value: int) -> None:
        self.settings.zoom_seconds = self._slider_to_value(value / 1000.0)
        self.e_zoom.setText(f"{self.settings.zoom_seconds:.3g}")
        self._update_zoom_label()

    def _apply_zoom_entry(self) -> None:
        self.settings.zoom_seconds = min(
            config.ZOOM_MAX_SECONDS,
            max(
                config.ZOOM_MIN_SECONDS,
                parse_float(self.e_zoom.text(), self.settings.zoom_seconds),
            ),
        )
        self._sync_scale_from_value()

    def _update_zoom_label(self) -> None:
        timing = self.chart.timing
        seconds_per_beat = timing.seconds_per_beat(0.0)
        beats = self.settings.zoom_seconds / max(1e-6, seconds_per_beat)
        self.zoom_value.setText(
            f"当前约 {self.settings.zoom_seconds:.3g} 秒 ≈ {beats:.2f} 拍"
        )

    def _on_opacity(self, key: str, value: int) -> None:
        setattr(self.settings, key, value / 100.0)
        self._opacity_labels[key].setText(f"{value}%")

    def _ok(self) -> None:
        self._apply_zoom_entry()
        self.result = {
            "zoom_seconds": self.settings.zoom_seconds,
            "audio_latency_ms": parse_float(self.e_latency.text(), 0.0),
            "music_volume": self.settings.music_volume,
            "metronome_volume": self.settings.metronome_volume,
            "hit_volume": self.settings.hit_volume,
            "invert_wheel_scroll": self.check_scroll.isChecked(),
            "invert_wheel_zoom": self.check_zoom.isChecked(),
            "region_opacity": self._opacity_sliders["region_opacity"].value() / 100.0,
            "forbidden_opacity": self._opacity_sliders["forbidden_opacity"].value() / 100.0,
            "test_player_path": normalize_test_player_path(
                self.e_test_player_path.text()
            ),
        }
        self.accept()


class ShortcutDialog(BaseDialog):
    title_text = "修改快捷键"
    ok_text = "保存"

    def __init__(self, parent, theme: Theme, shortcuts: Dict[str, str]) -> None:
        self.shortcuts = normalize_shortcuts(shortcuts)
        self._edits: Dict[str, Any] = {}
        super().__init__(parent, theme)
        self.resize(820, 760)

    def _build(self) -> None:
        table = _table()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(["功能", "快捷键"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setRowCount(len(EDITABLE_ACTIONS))
        for row, (action_id, label) in enumerate(EDITABLE_ACTIONS):
            table.setItem(row, 0, QTableWidgetItem(label))
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(2, 1, 2, 1)
            cell_layout.setSpacing(4)
            edit = ShortcutCaptureEdit()
            edit.setMaximumSequenceLength(1)
            sequence = to_qt_key_sequence(self.shortcuts.get(action_id, ""))
            if sequence is not None:
                edit.setKeySequence(sequence)
            clear = QPushButton("清除")
            clear.clicked.connect(edit.clear)
            cell_layout.addWidget(edit, 1)
            cell_layout.addWidget(clear)
            self._edits[action_id] = edit
            table.setCellWidget(row, 1, cell)
            table.setRowHeight(row, 36)
        self.body_layout.addWidget(table, 1)
        self.body_layout.addWidget(
            dim_label("点击快捷键输入框后按下按键或单按修饰键；清除按钮移除绑定。")
        )
        self.body_layout.addWidget(heading_label("不可更改的快捷键"))

        fixed_table = _table()
        fixed_table.setColumnCount(2)
        fixed_table.setHorizontalHeaderLabels(["功能", "快捷键"])
        fixed_table.setRowCount(len(FIXED_SHORTCUTS))
        for row, (label, value) in enumerate(FIXED_SHORTCUTS):
            fixed_table.setItem(row, 0, QTableWidgetItem(label))
            fixed_table.setItem(row, 1, QTableWidgetItem(value))
            fixed_table.setRowHeight(row, 28)
        fixed_table.setMinimumHeight(150)
        fixed_table.setMaximumHeight(230)
        self.body_layout.addWidget(fixed_table, 0)
        self.editable_table = table
        self.fixed_table = fixed_table

    def _collect(self) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for action_id, edit in self._edits.items():
            result[action_id] = normalize_shortcut(from_qt_key_sequence(edit.keySequence()))
        return result

    def _conflict_lines(self) -> List[str]:
        entries: List[Tuple[Tuple[Tuple[str, ...], str], str]] = []
        seen: set[Tuple[Tuple[Tuple[str, ...], str], str]] = set()

        def add(label: str, value: str) -> None:
            for variant in value.split(" / "):
                if "滚轮" in variant:
                    continue
                signature = shortcut_signature(variant)
                if signature is None:
                    continue
                item = (signature, label)
                if item not in seen:
                    seen.add(item)
                    entries.append(item)

        editable_labels = dict(EDITABLE_ACTIONS)
        current = self._collect()
        for action_id in current:
            add(editable_labels.get(action_id, action_id), current[action_id])
        for label, value in FIXED_SHORTCUTS:
            add(label, value)
        groups: Dict[Tuple[Tuple[str, ...], str], List[str]] = {}
        for signature, label in entries:
            groups.setdefault(signature, []).append(label)
        lines = []
        for labels in groups.values():
            if len(labels) < 2:
                continue
            winner = labels[0]
            for other in labels[1:]:
                lines.append(f"{winner}与{other}冲突，只会触发{winner}")
        return lines

    def _ok(self) -> None:
        conflicts = self._conflict_lines()
        if conflicts:
            confirmed = ask_yes_no(
                self,
                "快捷键冲突",
                "现有以下按键冲突（只触发靠上的功能）：\n"
                + "\n".join(conflicts)
                + "\n确定要保存吗？",
            )
            if not confirmed:
                return
        self.result = self._collect()
        self.accept()
