"""对话框通用控件、提示辅助与基础对话框。"""

from __future__ import annotations
from typing import (
    Any,
    Optional,
    Sequence,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from ..qt_keys import MODIFIER_SEQUENCE_TEXT
from ..theme import Theme


class ShortcutCaptureEdit(QKeySequenceEdit):
    """可录入单按修饰键的快捷键输入框。

    Qt 的 QKeySequenceEdit 会忽略只按下 Alt / Ctrl / Shift 的情况；这里在
    独立按下修饰键并松开时录入该修饰键，按下其它键则交回默认实现录组合键。
    """

    _MODIFIER_KEYS = {
        int(Qt.Key.Key_Alt): "Alt",
        int(Qt.Key.Key_Control): "Ctrl",
        int(Qt.Key.Key_Shift): "Shift",
    }

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pending_modifier: Optional[int] = None

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = int(event.key())
        if key in self._MODIFIER_KEYS:
            if not event.isAutoRepeat() and self._pending_modifier is None:
                self._pending_modifier = key
            event.accept()
            return
        self._pending_modifier = None
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        key = int(event.key())
        if self._pending_modifier is not None and key == self._pending_modifier:
            self._pending_modifier = None
            if event.isAutoRepeat():
                event.accept()
                return
            self.setKeySequence(
                QKeySequence(
                    MODIFIER_SEQUENCE_TEXT.get(
                        self._MODIFIER_KEYS[key], self._MODIFIER_KEYS[key]
                    )
                )
            )
            self.editingFinished.emit()
            event.accept()
            return
        if key in self._MODIFIER_KEYS:
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._pending_modifier = None
        super().focusOutEvent(event)


def parse_float(text: str, default: float = 0.0) -> float:
    try:
        return float(str(text).strip().replace("，", ""))
    except (TypeError, ValueError):
        return default


def parse_int(text: str, default: int = 0) -> int:
    try:
        return int(float(str(text).strip()))
    except (TypeError, ValueError):
        return default


def show_error(parent, title: str, text: str) -> None:
    QMessageBox.critical(parent, title, text)


def ask_open_settings_for_error(parent, title: str, text: str) -> bool:
    """显示带“打开测试设置”入口的错误提示，返回用户是否选择打开设置。"""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    open_button = box.addButton("打开测试设置", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.exec()
    return box.clickedButton() is open_button


def show_warning(parent, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


def show_info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def ask_yes_no(parent, title: str, text: str) -> bool:
    return (
        QMessageBox.question(
            parent,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        == QMessageBox.StandardButton.Yes
    )


def ask_open_file(parent, title: str, filters: str) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, title, "", filters)
    return path


def ask_save_file(parent, title: str, initial_name: str, filters: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, title, initial_name, filters)
    return path


def dim_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("dim", True)
    return label


def heading_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("heading", True)
    return label


def _table() -> QTableWidget:
    table = QTableWidget()
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    table.setAlternatingRowColors(True)
    return table


def _set_table_row(table: QTableWidget, row: int, values: Sequence[Any]) -> None:
    for column, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setItem(row, column, item)


class BaseDialog(QDialog):
    title_text = "对话框"
    ok_text = "确定"

    def __init__(self, parent, theme: Theme) -> None:
        super().__init__(parent)
        self.theme = theme
        self.result: Any = None
        self.setWindowTitle(self.title_text)
        self.setModal(True)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        self.body = QWidget(self)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(6)
        root.addWidget(self.body, 1)
        self._build()
        button_row = QWidget(self)
        self.buttons_layout = QHBoxLayout(button_row)
        self.buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.buttons_layout.addStretch(1)
        self._extra_buttons(self.buttons_layout)
        self.ok_button = QPushButton(self.ok_text, self)
        self.ok_button.setDefault(True)
        self.ok_button.setAutoDefault(True)
        self.ok_button.clicked.connect(self._ok)
        self.buttons_layout.addWidget(self.ok_button)
        root.addWidget(button_row)
        self.adjustSize()
        self._center(parent)

    def _build(self) -> None:  # pragma: no cover - 子类实现
        raise NotImplementedError

    def _extra_buttons(self, layout: QHBoxLayout) -> None:
        pass

    def _center(self, parent) -> None:
        if parent is None:
            return
        try:
            geometry = self.frameGeometry()
            geometry.moveCenter(parent.frameGeometry().center())
            self.move(geometry.topLeft())
        except Exception:
            pass

    def _ok(self) -> None:
        self.result = True
        self.accept()

    def _cancel(self) -> None:
        self.result = None
        super().reject()

    def reject(self) -> None:  # noqa: N802
        self._cancel()


def run_dialog(dialog_cls, parent, theme: Theme, *args, **kwargs):
    dialog = dialog_cls(parent, theme, *args, **kwargs)
    dialog.exec()
    return dialog.result


class SaveChangesDialog(BaseDialog):
    title_text = "未保存的修改"
    ok_text = "保存"

    def _build(self) -> None:
        label = QLabel("当前谱面有未保存的修改，是否保存？", self.body)
        label.setWordWrap(True)
        self.body_layout.addWidget(label)

    def _extra_buttons(self, layout: QHBoxLayout) -> None:
        self.discard_button = QPushButton("不保存", self)
        self.discard_button.clicked.connect(self._discard)
        layout.addWidget(self.discard_button)

    def _discard(self) -> None:
        self.result = False
        self.accept()


class TextInputDialog(BaseDialog):
    def __init__(
        self,
        parent,
        theme: Theme,
        title: str,
        prompt: str,
        initial: str = "",
        kind: str = "text",
        minimum: Optional[int] = None,
        maximum: Optional[int] = None,
    ) -> None:
        self.title_text = title
        self.prompt = prompt
        self.initial = initial
        self.kind = kind
        self.minimum = minimum
        self.maximum = maximum
        super().__init__(parent, theme)
        self.entry.setFocus()
        self.entry.selectAll()

    def _build(self) -> None:
        prompt = QLabel(self.prompt, self.body)
        prompt.setWordWrap(True)
        self.body_layout.addWidget(prompt)
        self.entry = QLineEdit(self.initial, self.body)
        self.entry.setMinimumWidth(300)
        self.body_layout.addWidget(self.entry)
        self.hint = QLabel("", self.body)
        self.hint.setProperty("warn", True)
        self.body_layout.addWidget(self.hint)

    def _ok(self) -> None:
        text = self.entry.text().strip()
        if self.kind == "int":
            try:
                value: Any = int(float(text))
            except (TypeError, ValueError):
                self.hint.setText("请输入整数")
                return
            if self.minimum is not None:
                value = max(self.minimum, value)
            if self.maximum is not None:
                value = min(self.maximum, value)
        else:
            if not text:
                self.hint.setText("请输入内容")
                return
            value = text
        self.result = value
        self.accept()


class HelpDialog(BaseDialog):
    title_text = "帮助"
    ok_text = "关闭"

    def __init__(
        self,
        parent,
        theme: Theme,
        title: str = "帮助",
        content: str = "",
    ) -> None:
        self.title_text = title
        self.content = content or ""
        super().__init__(parent, theme)
        self.resize(820, 620)

    def _build(self) -> None:
        text = QPlainTextEdit(self.content)
        text.setReadOnly(True)
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.body_layout.addWidget(text, 1)

    def _ok(self) -> None:
        self.result = None
        self.accept()
