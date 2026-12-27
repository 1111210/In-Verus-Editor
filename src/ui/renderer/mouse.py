"""鼠标平面绘制：空域、禁区、滑键与叠加方向标记。"""

from __future__ import annotations
from typing import (
    List,
    Tuple,
)
import config
from model.chart import Chart
from model.notes import (
    ForbiddenRegion,
    LAYER_FORBIDDEN,
    LAYER_REGION,
    LAYER_SLIDE,
    MouseRegion,
    MouseSlide,
    NOTE_REGION,
    Note,
)
from model.speed import SpeedGroup
from ..geometry import (
    REGION_SAMPLES,
    SLIDE_MIN_PX,
    clip_bounds,
    clip_polygon,
    clip_polyline,
    clip_segment,
    mouse_pane_rect,
    region_edges,
    slide_geometry,
)
from ..theme import with_alpha
from ..view import ViewState
from .base import FORBIDDEN_EDGE_LAYER, FORBIDDEN_FILL_LAYER, FORBIDDEN_SELECT_LAYER, OVERLAY_SLIDE_TRIANGLE_HEIGHT, OVERLAY_SLIDE_TRIANGLE_SPACING, OVERLAY_SLIDE_TRIANGLE_START_OFFSET, OVERLAY_SLIDE_TRIANGLE_WIDTH, REGION_EDGE_LAYER, REGION_FILL_LAYER, REGION_SELECT_LAYER, SLIDE_LAYER
from .state import RenderState


class MouseMixin:
    def _draw_mouse_notes(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """鼠标平面物件：空域在禁区之下，滑键在两者之上。"""
        buckets, y_min, y_max = self._visible_buckets(chart, view)
        region_count = chart.note_counts()[NOTE_REGION]
        region_samples = REGION_SAMPLES if region_count <= 40 else 12
        self._draw_region_layer(
            buckets[LAYER_REGION],
            chart,
            view,
            state,
            y_min,
            y_max,
            region_samples,
            REGION_FILL_LAYER,
            REGION_EDGE_LAYER,
            REGION_SELECT_LAYER,
        )
        self._draw_region_layer(
            buckets[LAYER_FORBIDDEN],
            chart,
            view,
            state,
            y_min,
            y_max,
            region_samples,
            FORBIDDEN_FILL_LAYER,
            FORBIDDEN_EDGE_LAYER,
            FORBIDDEN_SELECT_LAYER,
        )
        self.scene.set_layer(SLIDE_LAYER)
        for note in buckets[LAYER_SLIDE]:
            self._draw_slide(note, view, note.id in state.selection, y_min, y_max)


    def _region_points(
        self,
        note: MouseRegion,
        chart: Chart,
        view: ViewState,
        samples: int = REGION_SAMPLES,
    ) -> List[Tuple[float, float]]:
        left_edge, right_edge = region_edges(note, chart, view, max(2, int(samples)))
        return left_edge + list(reversed(right_edge))


    def _region_sample_count(
        self, note: MouseRegion, group: SpeedGroup, view: ViewState, base: int
    ) -> int:
        """按空域在屏幕上的高度自适应采样：屏幕内越矮的点越少。"""
        span_px = abs(
            view.note_y(note.head_beat, group) - view.note_y(note.tail_beat, group)
        )
        adaptive = int(span_px / 18.0) + 3
        return max(4, min(base, adaptive))


    @staticmethod
    def _region_is_forbidden(note: MouseRegion) -> bool:
        return isinstance(note, ForbiddenRegion)


    def _region_fill_color(self, note: MouseRegion, view: ViewState):
        settings = view.settings
        if self._region_is_forbidden(note):
            opacity = getattr(
                settings, "forbidden_opacity", config.DEFAULT_FORBIDDEN_OPACITY
            )
            return with_alpha(self.theme.forbidden_fill, opacity)
        opacity = getattr(settings, "region_opacity", config.DEFAULT_REGION_OPACITY)
        return with_alpha(self.theme.region_fill, opacity)


    def _region_edge_color(self, note: MouseRegion) -> str:
        return self.theme.forbidden_edge if self._region_is_forbidden(note) else self.theme.region_edge


    def _region_geometry(
        self,
        note: MouseRegion,
        chart: Chart,
        view: ViewState,
        y_min: float,
        y_max: float,
        samples: int,
    ):
        """空域 / 禁区的可见多边形、原始边界点与包围盒；完全在屏幕外时返回 None。"""
        group = view.display_group(note)
        samples = self._region_sample_count(note, group, view, samples)
        points = self._region_points(note, chart, view, samples)
        ys = [p[1] for p in points]
        if max(ys) < y_min or min(ys) > y_max:
            return None
        pane = mouse_pane_rect(view)
        visible = clip_polygon(points, pane)
        if len(visible) < 3:
            return None
        xs = [p[0] for p in visible]
        return visible, points, (min(xs), min(ys), max(xs), max(ys))


    def _draw_region_layer(
        self,
        notes: List[Note],
        chart: Chart,
        view: ViewState,
        state: RenderState,
        y_min: float,
        y_max: float,
        samples: int,
        fill_layer: int,
        edge_layer: int,
        select_layer: int,
    ) -> None:
        """空域 / 禁区：每个区域只画一次带 alpha 的填充，重叠由 Qt 逐像素合成。

        调用方按空域、禁区分组传入各自的分层；选中高亮高于本组的填充与边线，
        命中几何完全不参与外观合成。
        """
        theme = self.theme
        pane = mouse_pane_rect(view)
        # 1) 真半透明填充：按物件顺序叠放即可，重叠处自然加深 / 混色。
        self.scene.set_layer(fill_layer)
        drawn = []
        for note in notes:
            item = self._region_geometry(note, chart, view, y_min, y_max, samples)
            if item is None:
                continue
            visible, points, bounds = item
            self._hit_entries.append((note, bounds, visible))
            self.scene.polygon(
                f"region:{note.id}",
                visible,
                fill=self._region_fill_color(note, view),
                outline="",
            )
            drawn.append((note, visible, points, bounds))
        # 2) 所有空域 / 禁区的普通边界线。
        self.scene.set_layer(edge_layer)
        for note, _visible, points, bounds in drawn:
            half = len(points) // 2
            left_edge = points[:half]
            right_edge = list(reversed(points[half:]))
            # 空域 / 禁区都只绘制左右两条边界线（不画上下封口横线）；边界线同样
            # 裁剪到鼠标平面的显示范围：整体在外的不画，跨界在面板边裁断
            edge_color = self._region_edge_color(note)
            for prefix, edge in (("region-left", left_edge), ("region-right", right_edge)):
                for index, run in enumerate(clip_polyline(edge, pane)):
                    key = (
                        f"{prefix}:{note.id}"
                        if index == 0
                        else f"{prefix}:{note.id}#{index + 1}"
                    )
                    self.scene.polyline(key, run, fill=edge_color, width=3)

        # 3) 选中高亮放在本组的独立图层：高于填充和边线，低于后续组与滑键。
        selected = [item for item in drawn if item[0].id in state.selection]
        self.scene.set_layer(select_layer)
        for note, visible, _points, _bounds in selected:
            self.scene.polygon(
                f"sel:{note.id}",
                visible,
                fill=with_alpha(theme.select, theme.region_select_alpha),
                outline=theme.select,
                width=2,
            )
        for note, _visible, _points, bounds in selected:
            label = "禁区" if self._region_is_forbidden(note) else "空域"
            self.scene.text(
                f"lbl:{note.id}",
                bounds[0],
                bounds[1] - 16,
                f"{note.id} · {label} · 组{note.group}",
                fill=theme.select,
                font=theme.font(theme.font_small),
                anchor="nw",
            )


    def _draw_slide(
        self,
        note: MouseSlide,
        view: ViewState,
        selected: bool,
        y_min: float = -1e9,
        y_max: float = 1e9,
    ) -> None:
        """滑键：普通视图画矩形底框与箭头；叠加视图画矩形边框和中央实心方向三角形。"""
        theme = self.theme
        shape = slide_geometry(note, view)
        if shape is None:
            return
        y = shape.y
        if y < y_min or y > y_max:
            return
        leftward = note.direction < 0
        fill = theme.slide_left_fill if leftward else theme.slide_fill
        edge = theme.slide_left_edge if leftward else theme.slide_edge
        x_start = shape.x_start
        x_end = shape.x_end
        min_dx = max(18.0, config.MIN_SLIDE_SPAN * view.layout.mouse_width)
        x0, x1 = shape.x0, shape.x1
        pane = mouse_pane_rect(view)
        bounds = shape.bounds
        self._hit_entries.append((note, bounds, None))
        if view.layout.overlay:
            self.scene.rect(
                f"slide:{note.id}",
                bounds[0],
                bounds[1],
                bounds[2],
                bounds[3],
                fill=with_alpha(fill, theme.slide_fill_alpha),
                outline=edge,
                width=2,
            )
            self._draw_overlay_slide_triangles(
                f"slide-triangle:{note.id}",
                shape.x_start,
                shape.x_end,
                y,
                bounds,
                edge,
            )
        else:
            self.scene.rect(
                f"slide:{note.id}",
                bounds[0],
                bounds[1],
                bounds[2],
                bounds[3],
                fill=with_alpha(fill, theme.slide_fill_alpha),
                outline=edge,
                width=2,
            )
            # 箭头从起点指向终点（向左的滑键指向左）；长度不足时按最小长度补足，保证方向可见。
            # 箭头按真实位置裁剪到显示范围：只有真实的箭头端在显示范围内时才带头，
            # 否则只画可见的线段部分，避免在面板边上出现一个假的箭头头。
            arrow_from = x_start
            arrow_to = x_start + shape.direction * max(abs(x_end - x_start), min_dx)
            if not (pane[0] - 0.5 <= arrow_to <= pane[2] + 0.5):
                # 最小长度补足伸出显示范围：退回真实终点（真实终点在内时仍能看见箭头头）
                arrow_to = x_end
            segment = clip_segment((arrow_from, y), (arrow_to, y), pane)
            if segment is not None and abs(segment[1][0] - segment[0][0]) >= 1.0:
                head_inside = pane[0] - 0.5 <= arrow_to <= pane[2] + 0.5
                self.scene.line(
                    f"slide-arrow:{note.id}",
                    segment[0][0],
                    segment[0][1],
                    segment[1][0],
                    segment[1][1],
                    fill=edge,
                    width=3,
                    arrow="last" if head_inside else "none",
                    arrowshape=(12, 14, 5),
                )
        if selected:
            selection = clip_bounds(
                (x0 - 6, y - SLIDE_MIN_PX / 2 - 4, x1 + 6, y + SLIDE_MIN_PX / 2 + 4), pane
            )
            if selection is not None:
                self.scene.rect(
                    f"sel:{note.id}",
                    *selection,
                    fill="",
                    outline=theme.select,
                    width=2,
                )
            direction = "右" if note.direction > 0 else "左"
            self.scene.text(
                f"lbl:{note.id}",
                bounds[0],
                y - SLIDE_MIN_PX / 2 - 20,
                f"{note.id} · 滑键({direction}) · 组{note.group}",
                fill=theme.select,
                font=theme.font(theme.font_small),
                anchor="nw",
            )


    def _draw_overlay_slide_triangles(
        self,
        key_prefix: str,
        start_x: float,
        end_x: float,
        y: float,
        bounds: Tuple[float, float, float, float],
        color,
    ) -> None:
        """叠加视图滑键：从起点沿滑动方向 30 像素处开始，每约 60 像素一个实心方向三角形。"""
        direction = 1.0 if end_x >= start_x else -1.0
        along = abs(end_x - start_x)
        if along < OVERLAY_SLIDE_TRIANGLE_START_OFFSET:
            return
        half_width = OVERLAY_SLIDE_TRIANGLE_WIDTH / 2.0
        half_height = OVERLAY_SLIDE_TRIANGLE_HEIGHT / 2.0
        max_step = int(
            (along - OVERLAY_SLIDE_TRIANGLE_START_OFFSET)
            / OVERLAY_SLIDE_TRIANGLE_SPACING
        )
        for step in range(max_step + 1):
            x = start_x + direction * (
                OVERLAY_SLIDE_TRIANGLE_START_OFFSET
                + step * OVERLAY_SLIDE_TRIANGLE_SPACING
            )
            if direction >= 0:
                points = [
                    (x + half_width, y),
                    (x - half_width, y - half_height),
                    (x - half_width, y + half_height),
                ]
            else:
                points = [
                    (x - half_width, y),
                    (x + half_width, y - half_height),
                    (x + half_width, y + half_height),
                ]
            visible = clip_polygon(points, bounds)
            if len(visible) >= 3:
                self.scene.polygon(
                    f"{key_prefix}:{step}",
                    visible,
                    fill=color,
                    outline="",
                )
