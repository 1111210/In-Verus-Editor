"""插件参数、执行中与折叠详情的错误提示对话框（Qt）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
)

from plugin_system.manifest import FunctionSpec
from plugin_system.parameters import ParamSpec

from .common import BaseDialog, dim_label, heading_label
from ..theme import Theme


def _same_scalar(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    return type(left) is type(right) and left == right


def _default_text(spec: ParamSpec) -> str:
    if not spec.has_default:
        return ""
    if spec.type == "float":
        return repr(float(spec.default))
    return str(spec.default)


class PluginParameterDialog(BaseDialog):
    """根据函数清单生成参数输入；只返回原文与选项下标。"""

    ok_text = "运行"

    def __init__(
        self,
        parent,
        theme: Theme,
        plugin_name: str,
        function: FunctionSpec,
    ) -> None:
        self.plugin_name = plugin_name
        self.function = function
        self.title_text = f"{plugin_name} · {function.label}"
        self._controls: Dict[str, tuple[str, Any]] = {}
        super().__init__(parent, theme)

    def _build(self) -> None:
        form = QFormLayout()
        for spec in self.function.params:
            if spec.type == "choice":
                widget = QComboBox()
                widget.addItems([option.label for option in spec.options])
                choice = -1
                if spec.has_default:
                    for index, option in enumerate(spec.options):
                        if _same_scalar(option.value, spec.default):
                            choice = index
                            break
                widget.setCurrentIndex(choice)
                self._controls[spec.name] = ("choice", widget)
            else:
                widget = QLineEdit(_default_text(spec))
                self._controls[spec.name] = ("text", widget)
            form.addRow(spec.label, widget)
        self.body_layout.addLayout(form)

    def _ok(self) -> None:
        raw_values: Dict[str, Any] = {}
        for spec in self.function.params:
            kind, widget = self._controls[spec.name]
            raw_values[spec.name] = (
                widget.currentIndex() if kind == "choice" else widget.text()
            )
        self.result = raw_values
        self.accept()


class PluginRunningDialog(BaseDialog):
    """执行中的模态提示；取消 / 关闭返回 ``cancel``。"""

    title_text = "执行插件"
    ok_text = "取消"

    def __init__(
        self,
        parent,
        theme: Theme,
        plugin_name: str,
        function_label: str,
    ) -> None:
        self.plugin_name = plugin_name
        self.function_label = function_label
        super().__init__(parent, theme)

    def _build(self) -> None:
        self.body_layout.addWidget(
            QLabel(f"{self.plugin_name} · {self.function_label}")
        )
        self.body_layout.addWidget(dim_label("正在执行…"))

    def _ok(self) -> None:
        self.result = "cancel"
        QDialog.reject(self)

    def _cancel(self) -> None:
        self.result = "cancel"
        QDialog.reject(self)

    def mark_done(self) -> None:
        self.result = "done"
        self.accept()


class PluginErrorDialog(BaseDialog):
    title_text = "插件错误"
    ok_text = "关闭"

    def __init__(
        self,
        parent,
        theme: Theme,
        stage: str,
        message: str,
        details: str = "",
    ) -> None:
        self.stage = stage
        self.message = message
        self.details = details.strip()
        self._expanded = False
        super().__init__(parent, theme)

    def _build(self) -> None:
        self.body_layout.addWidget(heading_label(f"环节：{self.stage}"))
        message = QLabel(self.message)
        message.setWordWrap(True)
        message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body_layout.addWidget(message)
        self.detail_button: Optional[QPushButton] = None
        self.detail_frame: Optional[QPlainTextEdit] = None
        if not self.details:
            return
        self.detail_button = QPushButton("显示详细信息")
        self.detail_button.clicked.connect(self._toggle_details)
        self.body_layout.addWidget(self.detail_button)
        self.detail_frame = QPlainTextEdit(self.details)
        self.detail_frame.setReadOnly(True)
        self.detail_frame.setMinimumSize(640, 260)
        self.detail_frame.setVisible(False)
        self.body_layout.addWidget(self.detail_frame, 1)

    def _toggle_details(self) -> None:
        if self.detail_frame is None or self.detail_button is None:
            return
        self._expanded = not self._expanded
        self.detail_frame.setVisible(self._expanded)
        self.detail_button.setText("收起详细信息" if self._expanded else "显示详细信息")
        self.adjustSize()

    def _ok(self) -> None:
        self.result = None
        self.accept()
