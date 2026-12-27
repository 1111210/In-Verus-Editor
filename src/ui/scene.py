"""Qt 图形场景：按稳定 key 保存图元，在一个 QGraphicsItem 内用 QPainter 绘制。

图元接口为 rect / line / polyline / polygon / text / image，按稳定 key 做差分。
QGraphicsView 只负责视口、裁剪与事件；真正的绘制在同级 QGraphicsItem 的 paint
中完成，因此绘制顺序由显式图层与插入序号决定。半透明由 QColor 的 alpha 与
QPainter 的 SourceOver 合成。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene


def _color(value: Any, alpha: float | None = None) -> Optional[QColor]:
    """把颜色名 / QColor 转为 QColor；空值或无法解析返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, QColor):
        color = QColor(value)
    else:
        color = QColor(str(value))
    if not color.isValid():
        return None
    if alpha is not None:
        color.setAlphaF(max(0.0, min(1.0, float(alpha))))
    return color


@dataclass
class _Primitive:
    kind: str
    layer: int
    suborder: float
    order: int
    coords: tuple
    options: dict


class SceneContentItem(QGraphicsItem):
    """绘制整个 Scene 的唯一场景图元。"""

    def __init__(self, owner: "Scene") -> None:
        super().__init__()
        self.owner = owner
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)
        self.setZValue(0)

    def boundingRect(self) -> QRectF:  # noqa: N802 - Qt 接口命名
        return QRectF(self.owner.view_rect)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        owner = self.owner
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = owner.view_rect
        if rect.isValid() and not rect.isEmpty():
            painter.setClipRect(rect)
        for key in owner.paint_order():
            primitive = owner._items.get(key)
            if primitive is not None:
                owner._paint_primitive(painter, primitive)
        painter.restore()


class Scene:
    """保存图元并通知 QGraphicsItem 更新的后端。"""

    def __init__(self) -> None:
        self.graphics_scene = QGraphicsScene()
        self.view_rect = QRectF(0.0, 0.0, 1.0, 1.0)
        self._items: Dict[str, _Primitive] = {}
        self._group_of: Dict[str, str] = {}
        self._used_by_group: Dict[str, set[str]] = {"main": set()}
        self._used: set[str] = self._used_by_group["main"]
        self._active_group = "main"
        self._current_layer = 0
        self._suborder = 0.0
        self._opacity = 1.0
        self._next_order = 0
        self._paint_order: Optional[List[str]] = None
        self._dirty = False
        self._frames = 0
        # 每次真正提交新图元时递增；应用层据此按帧同步两个画布的提交与重绘。
        self.revision = 0
        self.stats: Dict[str, int] = {"created": 0, "moved": 0, "configured": 0, "deleted": 0}
        self.frame_stats: Dict[str, int] = dict(self.stats)
        self._content = SceneContentItem(self)
        self.graphics_scene.addItem(self._content)

    # --------------------------------------------------------------- 场景范围
    def set_scene_rect(self, rect: QRectF) -> None:
        """设置绘图视口矩形；内容 item 的包围盒随之变化。"""
        self.view_rect = QRectF(rect)
        self.graphics_scene.setSceneRect(self.view_rect)
        self._content.prepareGeometryChange()
        self._content.update()

    # --------------------------------------------------------------- 帧 / 分组
    def begin(self, group: str = "main") -> None:
        self._active_group = str(group)
        self._used = self._used_by_group.setdefault(self._active_group, set())
        self._used.clear()
        self._opacity = 1.0
        self._suborder = 0.0
        self.frame_stats = {"created": 0, "moved": 0, "configured": 0, "deleted": 0}

    def end(self, group: Optional[str] = None) -> None:
        name = self._active_group if group is None else str(group)
        used = self._used_by_group.setdefault(name, set())
        stale = [
            key for key, owner in self._group_of.items() if owner == name and key not in used
        ]
        for key in stale:
            self._items.pop(key, None)
            self._group_of.pop(key, None)
            self.stats["deleted"] += 1
            self.frame_stats["deleted"] += 1
            self._dirty = True
            self._paint_order = None
        self._frames += 1
        if self._dirty:
            # 不在这里触发 QGraphicsItem.update：QGraphicsScene 的 changed 信号异步补画
            # 会绕过应用层的双视口帧屏障；由 app 在两侧都提交后成对刷新视口。
            self._dirty = False
            self.revision += 1

    def clear(self) -> None:
        self._items.clear()
        self._group_of.clear()
        self._used_by_group.clear()
        self._group_of.clear()
        self._active_group = "main"
        self._used = set()
        self._used_by_group["main"] = self._used
        self._paint_order = None
        self.revision += 1

    @property
    def frames(self) -> int:
        return self._frames

    def set_layer(self, layer: int) -> None:
        self._current_layer = int(layer)

    def set_opacity(self, opacity: float) -> None:
        """设置接下来提交的图元的不透明度（0..1），由绘制器在保存时写入图元。"""
        self._opacity = max(0.0, min(1.0, float(opacity)))

    def set_suborder(self, value: float) -> None:
        """设置同层图元的次要排序值（越小越先画）；下一次 begin 会归零。"""
        self._suborder = float(value)

    # --------------------------------------------------------------- 图元管理
    def _put(self, key: str, kind: str, coords: Sequence[float], options: Dict[str, Any]) -> None:
        self._used.add(key)
        self._group_of[key] = self._active_group
        new_coords = tuple(round(float(value), 2) for value in coords)
        clean = {k: v for k, v in options.items() if k != "tags"}
        if self._opacity < 1.0:
            clean["opacity"] = self._opacity
        entry = self._items.get(key)
        if entry is None or entry.kind != kind:
            self._next_order += 1
            self._items[key] = _Primitive(
                kind=kind,
                layer=int(self._current_layer),
                suborder=float(self._suborder),
                order=self._next_order,
                coords=new_coords,
                options=clean,
            )
            self.stats["created"] += 1
            self.frame_stats["created"] += 1
            self._paint_order = None
            self._dirty = True
            return
        changed = False
        if entry.coords != new_coords:
            entry.coords = new_coords
            self.stats["moved"] += 1
            self.frame_stats["moved"] += 1
            changed = True
        if entry.options != clean:
            entry.options = clean
            self.stats["configured"] += 1
            self.frame_stats["configured"] += 1
            changed = True
        if entry.layer != int(self._current_layer):
            entry.layer = int(self._current_layer)
            self._paint_order = None
            changed = True
        if entry.suborder != float(self._suborder):
            entry.suborder = float(self._suborder)
            self._paint_order = None
            changed = True
        if changed:
            self._dirty = True

    # --------------------------------------------------------------- 图元 API
    def rect(self, key: str, x0: float, y0: float, x1: float, y1: float, **options: Any) -> None:
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        self._put(key, "rect", (x0, y0, x1, y1), options)

    def line(self, key: str, x0: float, y0: float, x1: float, y1: float, **options: Any) -> None:
        self._put(key, "line", (x0, y0, x1, y1), options)

    def polyline(self, key: str, points: Iterable[Tuple[float, float]], **options: Any) -> None:
        flat: List[float] = []
        for x, y in points:
            flat.extend((x, y))
        if len(flat) < 4:
            return
        self._put(key, "polyline", flat, options)

    def polygon(self, key: str, points: Iterable[Tuple[float, float]], **options: Any) -> None:
        flat: List[float] = []
        for x, y in points:
            flat.extend((x, y))
        if len(flat) < 6:
            return
        self._put(key, "polygon", flat, options)

    def image(
        self,
        key: str,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        pixmap: QPixmap | QImage,
        **options: Any,
    ) -> None:
        """绘制带透明通道的贴图；目标矩形使用画布逻辑坐标。"""
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        options = dict(options)
        options["pixmap"] = pixmap
        self._put(key, "image", (x0, y0, x1, y1), options)

    def text(self, key: str, x: float, y: float, content: str, **options: Any) -> None:
        options = dict(options)
        options["text"] = str(content)
        options.setdefault("anchor", "nw")
        self._put(key, "text", (x, y), options)

    # --------------------------------------------------------------- 绘制顺序
    def paint_order(self) -> List[str]:
        if self._paint_order is None:
            self._paint_order = sorted(
                self._items,
                key=lambda key: (
                    self._items[key].layer,
                    self._items[key].suborder,
                    self._items[key].order,
                ),
            )
        return self._paint_order

    # --------------------------------------------------------------- 具体绘制
    @staticmethod
    def _apply_pen_options(pen: QPen, options: Dict[str, Any], width: float) -> None:
        dash = options.get("dash")
        if dash:
            try:
                pattern = [max(0.1, float(value) / max(1.0, width)) for value in dash]
                if len(pattern) >= 2 and len(pattern) % 2 == 0:
                    pen.setDashPattern(pattern)
                    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            except (TypeError, ValueError):
                pass

    def _paint_primitive(self, painter: QPainter, primitive: _Primitive) -> None:
        options = primitive.options
        coords = primitive.coords
        kind = primitive.kind
        painter.save()
        try:
            opacity = max(0.0, min(1.0, float(options.get("opacity", 1.0))))
            if opacity <= 0.0:
                return
            if opacity < 1.0:
                painter.setOpacity(painter.opacity() * opacity)
            if kind == "rect":
                fill = _color(options.get("fill"))
                outline = _color(options.get("outline"))
                width = float(options.get("width", 1) or 1)
                if fill is None and outline is None:
                    return
                painter.setBrush(QBrush(fill) if fill is not None else Qt.BrushStyle.NoBrush)
                if outline is not None:
                    pen = QPen(outline, width)
                    self._apply_pen_options(pen, options, width)
                    painter.setPen(pen)
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRect(QRectF(coords[0], coords[1], coords[2] - coords[0], coords[3] - coords[1]))
                return

            if kind in ("line", "polyline"):
                color = _color(options.get("fill"))
                if color is None:
                    return
                width = float(options.get("width", 1) or 1)
                pen = QPen(color, width)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                self._apply_pen_options(pen, options, width)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                if len(coords) == 4:
                    start = QPointF(coords[0], coords[1])
                    end = QPointF(coords[2], coords[3])
                    arrow = options.get("arrow")
                    if arrow == "last":
                        dx, dy = end.x() - start.x(), end.y() - start.y()
                        length = math.hypot(dx, dy)
                        if length > 0.5:
                            arrow_len = 12.0
                            shape = options.get("arrowshape") or (12, 14, 5)
                            try:
                                arrow_len = float(shape[0]) * 0.9
                                half_width = float(shape[1]) * 0.38
                            except (TypeError, ValueError, IndexError):
                                half_width = 5.5
                            ux, uy = dx / length, dy / length
                            base = QPointF(end.x() - ux * arrow_len, end.y() - uy * arrow_len)
                            painter.drawLine(QLineF(start, base))
                            tip = end
                            normal = QPointF(-uy, ux)
                            p1 = QPointF(base.x() + normal.x() * half_width, base.y() + normal.y() * half_width)
                            p2 = QPointF(base.x() - normal.x() * half_width, base.y() - normal.y() * half_width)
                            painter.setPen(Qt.PenStyle.NoPen)
                            painter.setBrush(QBrush(color))
                            painter.drawPolygon(QPolygonF([tip, p1, p2]))
                        return
                    painter.drawLine(QLineF(start, end))
                else:
                    points = [QPointF(coords[i], coords[i + 1]) for i in range(0, len(coords) - 1, 2)]
                    painter.drawPolyline(QPolygonF(points))
                return

            if kind == "polygon":
                fill = _color(options.get("fill"))
                outline = _color(options.get("outline"))
                if fill is None and outline is None:
                    return
                painter.setBrush(QBrush(fill) if fill is not None else Qt.BrushStyle.NoBrush)
                if outline is not None:
                    width = float(options.get("width", 1) or 1)
                    pen = QPen(outline, width)
                    self._apply_pen_options(pen, options, width)
                    painter.setPen(pen)
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                points = [QPointF(coords[i], coords[i + 1]) for i in range(0, len(coords) - 1, 2)]
                painter.drawPolygon(QPolygonF(points))
                return

            if kind == "image":
                pixmap = options.get("pixmap")
                if pixmap is None or pixmap.isNull():
                    return
                target = QRectF(coords[0], coords[1], coords[2] - coords[0], coords[3] - coords[1])
                source = QRectF(0, 0, pixmap.width(), pixmap.height())
                painter.drawPixmap(target, pixmap, source)
                return

            if kind == "text":
                content = str(options.get("text", ""))
                color = _color(options.get("fill"))
                if color is None or not content:
                    return
                font = options.get("font")
                if not isinstance(font, QFont):
                    size = 13
                    try:
                        size = int(font)
                    except (TypeError, ValueError):
                        pass
                    font = QFont("Microsoft YaHei UI")
                    font.setPixelSize(size)
                metrics = QFontMetricsF(font)
                width = max(
                    metrics.horizontalAdvance(line) for line in content.split("\n")
                )
                line_height = metrics.height()
                height = line_height * max(1, len(content.split("\n")))
                x, y = coords[0], coords[1]
                anchor = str(options.get("anchor", "nw"))
                if "w" in anchor:
                    pass
                elif "e" in anchor:
                    x -= width
                else:
                    x -= width / 2.0
                if anchor.startswith("n"):
                    pass
                elif anchor.startswith("s"):
                    y -= height
                else:
                    y -= height / 2.0
                painter.setFont(font)
                painter.setPen(color)
                for index, line in enumerate(content.split("\n")):
                    painter.drawText(QPointF(x, y + metrics.ascent() + index * line_height), line)
                return
        finally:
            painter.restore()
