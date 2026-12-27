"""Qt 顶部工具栏：QToolBar + QToolButton / QAction / QMenu 与原生数值控件。

菜单与按钮由 QAction 驱动；快捷键使用 QAction.setShortcuts，并且所有可配置动作
都由 refresh_shortcuts 统一按快捷键界面从上到下的顺序分配（可配置动作在前、
固定快捷键在后），避免 Qt 在重复 QKeySequence 上产生歧义。工具栏右下角保留
时间网格、倍速和播放控件。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolBar,
    QToolButton,
    QWidget,
)

import config
from shortcuts import (
    DEFAULT_SHORTCUTS,
    FIXED_COMMANDS,
    modifier_only_token,
    shortcut_signature,
)
from .toolbar_menus import ToolbarMenusMixin
from .qt_keys import to_qt_key_sequence
from .theme import Theme


@dataclass
class _ActionSpec:
    action: QAction
    label_fn: Optional[Callable[[], str]] = None
    enabled_fn: Optional[Callable[[], bool]] = None
    checked_fn: Optional[Callable[[], bool]] = None


class _MenuScrollArea(QScrollArea):
    """只横向滚动菜单组；支持悬停滚轮，高度随内容与滚动条动态计算。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.viewport().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.horizontalScrollBar().rangeChanged.connect(self._on_range_changed)

    def _on_range_changed(self, *_args) -> None:
        self.updateGeometry()

    def wheelEvent(self, event) -> None:  # noqa: N802
        bar = self.horizontalScrollBar()
        if bar.maximum() <= bar.minimum():
            event.ignore()
            return
        pixels = event.pixelDelta()
        if not pixels.isNull():
            delta = pixels.y() if abs(pixels.y()) >= abs(pixels.x()) else pixels.x()
            amount = -delta
        else:
            angles = event.angleDelta()
            delta = angles.y() if abs(angles.y()) >= abs(angles.x()) else angles.x()
            lines = max(1, int(QApplication.wheelScrollLines()))
            step = max(1, int(bar.singleStep())) * lines
            amount = int(round(-delta * step / 120.0))
            if delta and amount == 0:
                amount = -1 if delta > 0 else 1
        if amount:
            bar.setValue(bar.value() + amount)
        event.accept()

    def _preferred_height(self) -> int:
        widget = self.widget()
        content_height = widget.sizeHint().height() if widget is not None else 28
        bar_height = (
            self.horizontalScrollBar().sizeHint().height()
            if self.horizontalScrollBar().maximum() > 0
            else 0
        )
        return content_height + bar_height

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(hint.width(), self._preferred_height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(hint.width(), self._preferred_height())


class Toolbar(ToolbarMenusMixin, QToolBar):
    def __init__(self, app, theme: Theme) -> None:
        super().__init__("主工具栏", app)
        self.app = app
        self.theme = theme
        self.setObjectName("mainToolBar")
        self.setMovable(False)
        self.setFloatable(False)
        self.actions_by_id: Dict[str, QAction] = {}
        self._shortcut_actions: Dict[str, QAction] = {}
        # 单按修饰键的快捷键 -> 动作 id；由 EditorApp 的按键事件筛选读取。
        self.modifier_bindings: Dict[str, str] = {}
        self._specs: List[_ActionSpec] = []
        self._menu_buttons: List[QToolButton] = []
        self.tool_group = QActionGroup(self)
        self.tool_group.setExclusive(True)
        # 左侧菜单组放进横向滚动区；右侧数值 / 播放组件放在滚动区外，始终固定。
        self._menu_host = QWidget(self)
        self._menu_layout = QHBoxLayout(self._menu_host)
        self._menu_layout.setContentsMargins(0, 0, 0, 0)
        self._menu_layout.setSpacing(4)
        self._menu_scroll = _MenuScrollArea(self)
        self._menu_scroll.setObjectName("toolbarScroll")
        self._menu_scroll.setWidgetResizable(True)
        self._menu_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._menu_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._menu_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._menu_scroll.setWidget(self._menu_host)
        self._menu_scroll.setMinimumWidth(120)
        self._menu_scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._content = QWidget(self)
        self._content_layout = QHBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(6)
        self._content_layout.addWidget(self._menu_scroll, 1)
        self._content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self._build()
        self.addWidget(self._content)
        self._menu_scroll.horizontalScrollBar().rangeChanged.connect(self._relayout)
        QTimer.singleShot(0, self._relayout)
        self.refresh_shortcuts(self.app.editor_settings.shortcuts)
        self.sync()
        for action in self.actions_by_id.values():
            self.app.addAction(action)

    def _relayout(self, *_args) -> None:
        self._content.updateGeometry()
        self.updateGeometry()

    # -------------------------------------------------------------- QAction
    def _make_action(
        self,
        text: str,
        command: Optional[Callable[[], None]],
        *,
        action_id: Optional[str] = None,
        enabled: Optional[Callable[[], bool]] = None,
        checked: Optional[Callable[[], bool]] = None,
        checkable: bool = False,
        label_fn: Optional[Callable[[], str]] = None,
    ) -> QAction:
        action = QAction(text, self)
        if checkable:
            action.setCheckable(True)
        if command is not None:
            action.triggered.connect(lambda _checked=False, cmd=command: self._invoke(cmd))
        self._specs.append(
            _ActionSpec(action=action, label_fn=label_fn, enabled_fn=enabled, checked_fn=checked)
        )
        if action_id is not None:
            self.actions_by_id[action_id] = action
            self._shortcut_actions[action_id] = action
        return action

    def _invoke(self, command: Callable[[], None]) -> None:
        command()
        self.app.focus_canvas()

    def _add(
        self,
        menu: QMenu,
        text: str,
        command: Optional[Callable[[], None]],
        *,
        action_id: Optional[str] = None,
        enabled: Optional[Callable[[], bool]] = None,
        checked: Optional[Callable[[], bool]] = None,
        checkable: bool = False,
        label_fn: Optional[Callable[[], str]] = None,
    ) -> QAction:
        action = self._make_action(
            text,
            command,
            action_id=action_id,
            enabled=enabled,
            checked=checked,
            checkable=checkable,
            label_fn=label_fn,
        )
        menu.addAction(action)
        return action

    def _menu(self, parent=None) -> QMenu:
        return QMenu(parent or self)

    def _menu_button(self, text: str, menu: QMenu) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setAutoRaise(False)
        self._menu_buttons.append(button)
        return button

    # -------------------------------------------------------------- 构建
    def _build(self) -> None:
        self._build_file_menu()
        self._build_edit_menu()
        self._build_place_menu()
        self._build_edit_button()
        self._build_metadata_menu()
        play_action = self._build_view_menu()
        self._build_settings_menu()
        self._build_plugin_menu()
        self._build_shortcut_only_actions()
        self._build_right_controls(play_action)

    def _build_right_controls(self, play_action: QAction) -> None:
        app = self.app
        self._menu_layout.addStretch(1)

        cluster = QWidget(self._content)
        layout = QHBoxLayout(cluster)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)

        def small_button(text: str, tip: str, command: Callable[[], None]) -> QToolButton:
            button = QToolButton(cluster)
            button.setText(text)
            button.setToolTip(tip)
            button.setFixedWidth(26)
            button.clicked.connect(lambda _checked=False, cmd=command: self._invoke(cmd))
            return button

        layout.addWidget(QLabel("时间网格 1/", cluster))
        layout.addWidget(small_button("−", "减少网格细分", app.decrease_grid_division))
        self.grid_spin = QSpinBox(cluster)
        self.grid_spin.setRange(config.GRID_DIVISION_MIN, config.GRID_DIVISION_MAX)
        self.grid_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.grid_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grid_spin.setKeyboardTracking(False)
        self.grid_spin.setFixedWidth(42)
        self.grid_spin.setValue(int(app.editor_settings.grid_division))
        self.grid_spin.editingFinished.connect(self._commit_grid_spin)
        layout.addWidget(self.grid_spin)
        layout.addWidget(small_button("+", "增加网格细分", app.increase_grid_division))

        layout.addSpacing(8)
        layout.addWidget(QLabel("倍速", cluster))
        layout.addWidget(small_button("−", "降低播放倍速", app.decrease_playback_rate))
        self.rate_spin = QDoubleSpinBox(cluster)
        self.rate_spin.setRange(config.RATE_MIN, config.RATE_MAX)
        self.rate_spin.setDecimals(2)
        self.rate_spin.setSingleStep(0.01)
        self.rate_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.rate_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rate_spin.setKeyboardTracking(False)
        self.rate_spin.setFixedWidth(44)
        self.rate_spin.setValue(float(app.audio.rate))
        self.rate_spin.editingFinished.connect(self._commit_rate_spin)
        layout.addWidget(self.rate_spin)
        layout.addWidget(small_button("+", "提高播放倍速", app.increase_playback_rate))
        layout.addSpacing(8)

        self.play_button = QToolButton(cluster)
        self.play_button.setObjectName("playButton")
        self.play_button.setDefaultAction(play_action)
        self.play_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(self.play_button)
        self._content_layout.addWidget(cluster, 0)

    # -------------------------------------------------------------- 快捷方式
    def refresh_shortcuts(self, shortcuts: Dict[str, str]) -> None:
        """把规范快捷键分配给 QAction。

        优先级与快捷键界面从上到下一致：可配置动作按列表顺序在前，固定快捷键在后。
        重复组合只留给靠上的动作；被压过的动作不设置 QShortcut，避免 Qt 把同名
        快捷键判成歧义后两边都不触发。
        """
        for action in self._shortcut_actions.values():
            action.setShortcuts([])
        self.modifier_bindings = {}
        used: set[tuple[tuple[str, ...], str]] = set()
        for action_id, default in DEFAULT_SHORTCUTS.items():
            action = self._shortcut_actions.get(action_id)
            if action is None:
                continue
            value = shortcuts.get(action_id, default)
            signature = shortcut_signature(value)
            if signature is None or signature in used:
                continue
            sequence = to_qt_key_sequence(value)
            if sequence is not None:
                used.add(signature)
                action.setShortcuts([sequence])
                token = modifier_only_token(value)
                if token is not None:
                    self.modifier_bindings[token] = action_id
        for command in FIXED_COMMANDS:
            action = self._shortcut_actions.get(command.action_id)
            if action is None:
                continue
            sequences: List[QKeySequence] = []
            for value in command.bindings:
                signature = shortcut_signature(value)
                if signature is None or signature in used:
                    continue
                sequence = to_qt_key_sequence(value)
                if sequence is not None:
                    used.add(signature)
                    sequences.append(sequence)
                    token = modifier_only_token(value)
                    if token is not None:
                        self.modifier_bindings[token] = command.action_id
            if sequences:
                action.setShortcuts(sequences)

    def shortcut_text(self, action_id: str) -> str:
        """菜单外的说明文字使用的快捷键显示值。"""
        action = self._shortcut_actions.get(action_id)
        if action is None:
            return ""
        return " / ".join(seq.toString(QKeySequence.SequenceFormat.NativeText) for seq in action.shortcuts())

    # -------------------------------------------------------------- 同步
    def _commit_grid_spin(self) -> None:
        self.app.set_grid_division(str(self.grid_spin.value()))

    def _commit_rate_spin(self) -> None:
        self.app.set_playback_rate(float(self.rate_spin.value()))

    def sync(self) -> None:
        """把动态文字、勾选与启用状态同步到 QAction 和右侧数值控件。"""
        for spec in self._specs:
            action = spec.action
            if spec.label_fn is not None:
                text = spec.label_fn()
                if text != action.text():
                    action.setText(text)
            if spec.enabled_fn is not None:
                enabled = bool(spec.enabled_fn())
                if action.isEnabled() != enabled:
                    action.setEnabled(enabled)
            if spec.checked_fn is not None:
                checked = bool(spec.checked_fn())
                if action.isChecked() != checked:
                    action.setChecked(checked)
        # 工具动作属于互斥组，按钮的 checked 由 QActionGroup 管理。
        if not self.grid_spin.hasFocus():
            desired = int(self.app.editor_settings.grid_division)
            if self.grid_spin.value() != desired:
                self.grid_spin.blockSignals(True)
                self.grid_spin.setValue(desired)
                self.grid_spin.blockSignals(False)
        if not self.rate_spin.hasFocus():
            desired_rate = round(float(self.app.audio.rate), 2)
            if abs(self.rate_spin.value() - desired_rate) > 1e-6:
                self.rate_spin.blockSignals(True)
                self.rate_spin.setValue(desired_rate)
                self.rate_spin.blockSignals(False)
