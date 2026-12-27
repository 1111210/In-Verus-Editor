"""放置预览、框选与剪贴板幽灵绘制。"""

from __future__ import annotations
from typing import (
    List,
    Tuple,
)
import config
from model.chart import Chart
from model.lanes import (
    lane_covers_original,
    lane_display_span,
)
from model.notes import (
    BoundaryCurve,
    LaneNote,
    MouseRegion,
)
from ..geometry import (
    REGION_SAMPLES,
    SLIDE_MIN_PX,
    TAP_MIN_PX,
    clip_bounds,
    clip_polygon,
    clip_polyline,
    clip_segment,
    mouse_pane_rect,
    region_edges,
)
from ..theme import with_alpha
from ..view import ViewState
from .state import PendingPreview, RenderState


class PreviewMixin:
    @staticmethod
    def _lane_pending_visible(
        view: ViewState, lane_start: float, lane_end: float | None = None
    ) -> bool:
        """6K 模式下只落在临时轨道上的放置预览不显示。"""
        if view.layout.nine_key:
            return True
        return lane_covers_original(
            lane_start, lane_start if lane_end is None else lane_end
        )


    def _draw_pending(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        pending = state.pending
        theme = self.theme
        layout = view.layout
        if (
            pending.tool == config.TOOL_LANE_TAP
            and pending.lane_start is not None
            and pending.beat_start is not None
            and self._lane_pending_visible(view, pending.lane_start)
        ):
            x0, x1 = layout.lane_inner_span(pending.lane_start, pending.lane_start, 9)
            y = view.note_y(pending.beat_start)
            self.scene.rect(
                "pending:tap",
                x0,
                y - TAP_MIN_PX,
                x1,
                y,
                fill=with_alpha(theme.pending, theme.pending_fill_alpha),
                outline=theme.pending,
                width=2,
                dash=(4, 3),
            )
        elif (
            pending.tool == config.TOOL_LANE_MULTI
            and pending.lane_start is not None
            and pending.lane_end is not None
            and self._lane_pending_visible(
                view, pending.lane_start, pending.lane_end
            )
        ):
            low, high = lane_display_span(
                pending.lane_start, pending.lane_end, layout.nine_key
            )
            display_multi = low != high
            x0, x1 = layout.lane_inner_span(
                pending.lane_start, pending.lane_end, 6 if display_multi else 9
            )
            y = view.note_y(pending.beat_start or 0.0)
            self.scene.rect(
                "pending:multi",
                x0,
                y - TAP_MIN_PX,
                x1,
                y,
                fill=with_alpha(theme.pending, theme.pending_fill_alpha),
                outline=theme.pending,
                width=2,
                dash=(4, 3),
            )
        elif (
            pending.tool == config.TOOL_LANE_HOLD
            and pending.lane_start is not None
            and pending.beat_start is not None
            and self._lane_pending_visible(
                view,
                pending.lane_start,
                pending.lane_end if pending.lane_end is not None else pending.lane_start,
            )
        ):
            lane_end = pending.lane_end if pending.lane_end is not None else pending.lane_start
            low, high = lane_display_span(
                pending.lane_start, lane_end, layout.nine_key
            )
            pad = 6 if low != high else 9
            x0, x1 = layout.lane_inner_span(pending.lane_start, lane_end, pad)
            end = pending.beat_end if pending.beat_end is not None else pending.beat_start
            y_head = view.note_y(pending.beat_start)
            y_tail = view.note_y(end)
            top, bottom = min(y_head, y_tail), max(y_head, y_tail)
            if bottom - top < TAP_MIN_PX:
                # 起始位置的预览向上补足，落在它的时间网格线上方
                top = bottom - TAP_MIN_PX
            self.scene.rect(
                "pending:hold",
                x0,
                top,
                x1,
                bottom,
                fill=with_alpha(theme.pending, theme.pending_fill_alpha),
                outline=theme.pending,
                width=2,
                dash=(4, 3),
            )
        elif pending.tool in (config.TOOL_MOUSE_REGION, config.TOOL_MOUSE_FORBIDDEN) \
                and pending.beat_start is not None:
            forbidden = pending.tool == config.TOOL_MOUSE_FORBIDDEN
            end = pending.beat_end if pending.beat_end is not None else pending.beat_start
            left = pending.left or BoundaryCurve(0.0, 0.0)
            right = pending.right or BoundaryCurve(1.0, 1.0)
            left_points: List[Tuple[float, float]] = []
            right_points: List[Tuple[float, float]] = []
            for i in range(21):
                p = i / 20
                beat = pending.beat_start + (end - pending.beat_start) * p
                y = view.note_y(beat)
                left_points.append((view.norm_to_x(left.value_at(p)), y))
                right_points.append((view.norm_to_x(right.value_at(p)), y))
            pane = mouse_pane_rect(view)
            visible = clip_polygon(left_points + list(reversed(right_points)), pane)
            if len(visible) >= 3:
                self.scene.polygon(
                    "pending:region",
                    visible,
                    fill=with_alpha(
                        theme.forbidden_fill if forbidden else theme.region_fill,
                        theme.pending_fill_alpha,
                    ),
                    outline="",
                )
            # 预览同样只画左右两条边界线，并裁剪到鼠标平面的显示范围
            for prefix, edge in (
                ("pending:region-left", left_points),
                ("pending:region-right", right_points),
            ):
                for index, run in enumerate(clip_polyline(edge, pane)):
                    key = prefix if index == 0 else f"{prefix}#{index + 1}"
                    self.scene.polyline(key, run, fill=theme.pending, width=2, dash=(4, 3))
        elif pending.tool == config.TOOL_MOUSE_SLIDE and pending.x_start is not None and pending.beat_start is not None:
            x0 = view.norm_to_x(pending.x_start)
            x1 = view.norm_to_x(pending.x_end if pending.x_end is not None else pending.x_start)
            min_dx = max(18.0, config.MIN_SLIDE_SPAN * view.layout.mouse_width)
            pane = mouse_pane_rect(view)
            if pending.step == 0:
                # 选起点：只画一根黄色虚线，标出即将放置的横向位置
                segment = clip_segment(
                    (x0, layout.play_top), (x0, layout.play_bottom), pane
                )
                if segment is not None:
                    self.scene.line(
                        "pending:slide-guide",
                        segment[0][0], segment[0][1], segment[1][0], segment[1][1],
                        fill=theme.pending,
                        width=2,
                        dash=(6, 4),
                    )
            else:
                # 选终点：按方向给出绿色（向右）/ 黄色（向左）预览
                leftward = x1 < x0
                fill = theme.slide_left_fill if leftward else theme.slide_fill
                edge = theme.slide_left_edge if leftward else theme.slide_edge
                y = view.note_y(pending.beat_start)
                lo, hi = min(x0, x1), max(x0, x1)
                if hi - lo < 3.0:
                    hi = lo + 3.0
                bounds = clip_bounds(
                    (lo - 1.5, y - SLIDE_MIN_PX / 2, hi + 1.5, y + SLIDE_MIN_PX / 2), pane
                )
                if bounds is not None:
                    self.scene.rect(
                        "pending:slide",
                        *bounds,
                        fill=with_alpha(fill, theme.slide_fill_alpha),
                        outline=edge,
                        width=2,
                        dash=(4, 3),
                    )
                if view.layout.overlay:
                    # 叠加视图的预览与成品一致：实心三角形沿滑动方向重复。
                    if bounds is not None:
                        self._draw_overlay_slide_triangles(
                            "pending:slide-triangle",
                            x0,
                            x1,
                            y,
                            bounds,
                            edge,
                        )
                else:
                    # 方框按实际长度显示；箭头保持最小长度以便看清方向。
                    # 与成品一致：箭头按真实位置裁剪，只有真实箭头端在显示范围内时才带头
                    arrow_from = x0
                    arrow_to = x0 + (-1.0 if leftward else 1.0) * max(abs(x1 - x0), min_dx)
                    if not (pane[0] - 0.5 <= arrow_to <= pane[2] + 0.5):
                        arrow_to = x1
                    segment = clip_segment((arrow_from, y), (arrow_to, y), pane)
                    if segment is not None and abs(segment[1][0] - segment[0][0]) >= 1.0:
                        head_inside = pane[0] - 0.5 <= arrow_to <= pane[2] + 0.5
                        self.scene.line(
                            "pending:slide-arrow",
                            segment[0][0],
                            segment[0][1],
                            segment[1][0],
                            segment[1][1],
                            fill=edge,
                            width=3,
                            arrow="last" if head_inside else "none",
                            arrowshape=(12, 14, 5),
                        )
        self.scene.text(
            "pending:hint",
            layout.play_left + 8,
            layout.play_top + 8,
            pending.hint or config.TOOL_HINTS[config.TOOL_SELECT],
            fill=theme.pending,
            font=theme.font(theme.font_normal, bold=True),
            anchor="nw",
        )
        if pending.clipboard and pending.clipboard_beat is not None:
            self._draw_clipboard_ghost(chart, view, pending)


    def _draw_clipboard_ghost(self, chart: Chart, view: ViewState, pending: PendingPreview) -> None:
        from model.notes import clip_head, note_from_dict

        heads = [clip_head(d) for d in pending.clipboard]
        base = pending.clipboard_beat - (min(heads) if heads else 0.0)
        theme = self.theme
        for index, data in enumerate(pending.clipboard):
            note = note_from_dict(dict(data))
            note.shift(base)
            key = f"ghost:{index}"
            if isinstance(note, LaneNote):
                if not view.layout.nine_key and not lane_covers_original(
                    note.lane_start, note.lane_end
                ):
                    continue
                low, high = lane_display_span(
                    note.lane_start, note.lane_end, view.layout.nine_key
                )
                x0, x1 = view.layout.lane_inner_span(
                    note.lane_start, note.lane_end, 6 if low != high else 9
                )
                y = view.note_y(note.beat_start)
                y2 = view.note_y(note.beat_end) if note.is_hold else y - TAP_MIN_PX
                self.scene.rect(
                    key, x0, min(y, y2), x1, max(y, y2),
                    fill="", outline=theme.pending, width=2, dash=(3, 3),
                )
            elif isinstance(note, MouseRegion):
                # 粘贴预览按实际左右边界曲线与可见裁剪绘制，不能画成首尾位置的包围盒。
                pane = mouse_pane_rect(view)
                left_edge, right_edge = region_edges(note, chart, view, REGION_SAMPLES)
                polygon = left_edge + list(reversed(right_edge))
                visible = clip_polygon(polygon, pane)
                if len(visible) >= 3:
                    self.scene.polygon(
                        f"{key}:fill",
                        visible,
                        fill=with_alpha(theme.pending, theme.clipboard_region_alpha),
                        outline="",
                    )
                for prefix, edge in (("left", left_edge), ("right", right_edge)):
                    for edge_index, run in enumerate(clip_polyline(edge, pane)):
                        suffix = "" if edge_index == 0 else f"#{edge_index + 1}"
                        self.scene.polyline(
                            f"{key}:{prefix}{suffix}",
                            run,
                            fill=theme.pending,
                            width=2,
                            dash=(3, 3),
                        )
            else:
                y = view.note_y(note.beat)
                bounds = clip_bounds(
                    (
                        view.norm_to_x(min(note.x_start, note.x_end)) - 4,
                        y - SLIDE_MIN_PX / 2,
                        view.norm_to_x(max(note.x_start, note.x_end)) + 4,
                        y + SLIDE_MIN_PX / 2,
                    ),
                    mouse_pane_rect(view),
                )
                if bounds is not None:
                    self.scene.rect(
                        key, *bounds,
                        fill="", outline=theme.pending, width=2, dash=(3, 3),
                    )


    def _draw_rubber_band(self, state: RenderState) -> None:
        if not state.rubber_band:
            return
        x0, y0, x1, y1 = state.rubber_band
        self.scene.rect(
            "rubber",
            x0,
            y0,
            x1,
            y1,
            fill=with_alpha(self.theme.rubber, self.theme.rubber_alpha),
            outline=self.theme.rubber,
            width=1,
        )
