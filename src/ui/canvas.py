"""Qt 画布控件：两个 QGraphicsView 与可拖动的原生 QSplitter。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsView,
    QSplitter,
    QSplitterHandle,
)

from .scene import Scene
from .theme import Theme


class CanvasView(QGraphicsView):
    """单个平面的 QGraphicsView：只负责显示范围与鼠标事件转发。"""

    pressed = Signal(float, float, bool, bool)
    double_clicked = Signal(float, float, bool, bool)
    moved = Signal(float, float)
    dragged = Signal(float, float)
    released = Signal(float, float, bool)
    wheel_scrolled = Signal(float, bool, bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setInteractive(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self.setStyleSheet("QGraphicsView { border: none; background: #000000; }")

    def set_backend(self, scene: Scene) -> None:
        self.setScene(scene.graphics_scene)

    def _scene_point(self, event: QMouseEvent):
        return self.mapToScene(event.position().toPoint())

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            pos = self._scene_point(event)
            modifiers = event.modifiers()
            self.pressed.emit(
                pos.x(),
                pos.y(),
                bool(modifiers & Qt.KeyboardModifier.ControlModifier),
                bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
            )
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self._scene_point(event)
            modifiers = event.modifiers()
            self.double_clicked.emit(
                pos.x(),
                pos.y(),
                bool(modifiers & Qt.KeyboardModifier.ControlModifier),
                bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
            )
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = self._scene_point(event)
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.dragged.emit(pos.x(), pos.y())
        else:
            self.moved.emit(pos.x(), pos.y())
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self._scene_point(event)
            self.released.emit(
                pos.x(),
                pos.y(),
                bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier),
            )
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        notches = delta / 120.0
        modifiers = event.modifiers()
        self.wheel_scrolled.emit(
            notches,
            bool(modifiers & Qt.KeyboardModifier.ControlModifier),
            bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
        )
        event.accept()


class PaneSplitterHandle(QSplitterHandle):
    """在中间拖动手柄上绘制可见的分割线。"""

    def __init__(self, parent: QSplitter, theme: Theme) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.theme = theme
        self.setCursor(Qt.CursorShape.SplitHCursor)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        active = self.underMouse() or self.isEnabled() and bool(self.isVisible())
        color = QColor(self.theme.lane_border_strong if not active else self.theme.accent)
        color.setAlpha(255 if self.underMouse() else 175)
        pen = QPen(color, 3.0 if self.underMouse() else 1.0)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setDashPattern([4.0, 6.0])
        painter.setPen(pen)
        x = self.width() / 2.0
        painter.drawLine(int(x), 2, int(x), max(2, self.height() - 2))
        painter.end()


class PaneSplitter(QSplitter):
    """两个 QGraphicsView 之间的原生可拖动分割器。"""

    def __init__(self, left: CanvasView, right: CanvasView, theme: Theme, parent=None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.theme = theme
        self.setHandleWidth(16)
        self.setChildrenCollapsible(False)
        self.setOpaqueResize(True)
        self.addWidget(left)
        self.addWidget(right)

    def createHandle(self) -> QSplitterHandle:  # noqa: N802
        return PaneSplitterHandle(self, self.theme)
