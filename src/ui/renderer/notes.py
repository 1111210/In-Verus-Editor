"""6K 音符绘制。"""

from __future__ import annotations
from model.chart import Chart
from model.lanes import (
    is_temporary_lane,
    lane_covers_original,
    lane_display_span,
    lane_span_ui_text,
)
from model.notes import (
    LAYER_LANE,
    LaneNote,
    lane_stack_key,
)
from ..geometry import (
    TAP_MIN_PX,
    lane_note_geometry,
)
from ..view import ViewState
from .base import LANE_NOTES_LAYER
from .state import RenderState


class LaneNotesMixin:
    def _draw_lane_notes(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """6K 按键类物件：长按在下、单键在上，同组按统一叠放键排序。"""
        buckets, y_min, y_max = self._visible_buckets(chart, view)
        self.scene.set_layer(LANE_NOTES_LAYER)
        visible = buckets[LAYER_LANE]
        # lane_stack_key：持续时间长的、占用轨道多的先画（更靠下）。
        visible.sort(key=lane_stack_key)
        for index, note in enumerate(visible):
            self.scene.set_suborder(float(index))
            self._draw_lane_note(
                note, view, note.id in state.selection, y_min, y_max
            )
        self.scene.set_suborder(0.0)


    def _draw_lane_note(
        self,
        note: LaneNote,
        view: ViewState,
        selected: bool,
        y_min: float = -1e9,
        y_max: float = 1e9,
    ) -> None:
        theme = self.theme
        if not view.layout.nine_key and not lane_covers_original(
            note.lane_start, note.lane_end
        ):
            # 只落在临时轨道上的按键在 6K 模式下没有可显示的原始轨道。
            return
        shape = lane_note_geometry(note, view)
        x0, x1 = shape.x0, shape.x1
        y_head, top, bottom = shape.y_head, shape.top, shape.bottom
        style = "hold" if note.is_hold else "tap"
        if bottom < y_min or top > y_max:
            return
        self._hit_entries.append((note, shape.bounds, None))
        display_low, display_high = lane_display_span(
            note.lane_start, note.lane_end, view.layout.nine_key
        )
        span = max(1, display_high - display_low + 1)
        tap_pixmap = self.skin.tap_for(view.layout.nine_key, span)
        mid_pixmap = self.skin.hold_mid_for(view.layout.nine_key, span)
        if style == "hold":
            # 长按严格分为三段：单键头部、只纵向拉伸的中段、尾部白色线。
            # 头部与尾线不参与拉伸，因此长按变长时不会拉歪或撑粗头部白线。
            head_top = y_head - TAP_MIN_PX / 2.0
            head_bottom = y_head + TAP_MIN_PX / 2.0
            if shape.y_tail < y_head:
                mid_top, mid_bottom = shape.y_tail, head_top
            else:
                mid_top, mid_bottom = head_bottom, shape.y_tail
            if mid_bottom - mid_top > 0.25:
                if mid_pixmap is not None:
                    self.scene.image(
                        f"note-body:{note.id}",
                        x0,
                        mid_top,
                        x1,
                        mid_bottom,
                        mid_pixmap,
                    )
                else:
                    self.scene.rect(
                        f"note-body:{note.id}", x0, mid_top, x1, mid_bottom,
                        fill=theme.note_blue, outline=theme.note_white, width=1,
                    )
                    center = (x0 + x1) / 2.0
                    self.scene.line(
                        f"note:{note.id}", center, mid_top, center, mid_bottom,
                        fill=theme.note_white, width=theme.note_line_width,
                    )
            self.scene.line(
                f"note-tail:{note.id}",
                x0 + 1,
                shape.y_tail,
                x1 - 1,
                shape.y_tail,
                fill=theme.note_white,
                width=theme.note_line_width,
            )
            if tap_pixmap is not None:
                self.scene.image(
                    f"note-head:{note.id}",
                    x0,
                    head_top,
                    x1,
                    head_bottom,
                    tap_pixmap,
                )
            else:
                self.scene.rect(
                    f"note-head-body:{note.id}",
                    x0, head_top, x1, head_bottom,
                    fill=theme.note_blue, outline=theme.note_white, width=1,
                )
                self.scene.line(
                    f"note-head:{note.id}", x0, y_head, x1, y_head,
                    fill=theme.note_white, width=theme.note_line_width,
                )
        else:
            # 单键 / 多轨单键：使用导出的 PNG 贴图；贴图缺失时退回几何绘制。
            if tap_pixmap is not None:
                self.scene.image(
                    f"note:{note.id}",
                    x0,
                    top,
                    x1,
                    bottom,
                    tap_pixmap,
                )
            else:
                self.scene.rect(
                    f"note:{note.id}", x0, top, x1, bottom,
                    fill=theme.note_blue, outline=theme.note_white, width=1,
                )
                self.scene.line(
                    f"note-line:{note.id}", x0 + 1, y_head, x1 - 1, y_head,
                    fill=theme.note_white, width=theme.note_line_width,
                )
        if selected:
            self.scene.rect(
                f"sel:{note.id}",
                x0 - 2,
                top - 2,
                x1 + 2,
                bottom + 2,
                fill="",
                outline=theme.select,
                width=2,
            )
        if selected:
            lane_text = lane_span_ui_text(note.lane_start, note.lane_end)
            display_text = ""
            if view.layout.nine_key:
                low, high = lane_display_span(note.lane_start, note.lane_end, True)
                low += 1
                high += 1
                display = f"{low}" if low == high else f"{low}-{high}"
                display_text = f" · 9K {display}"
            elif is_temporary_lane(note.lane_start) or is_temporary_lane(note.lane_end):
                low, high = lane_display_span(note.lane_start, note.lane_end, False)
                low += 1
                high += 1
                display = f"{low}" if low == high else f"{low}-{high}"
                display_text = f" · 6K {display}"
            label = f"{note.id} · 轨道 {lane_text}{display_text} · 组{note.group}"
            self.scene.text(
                f"lbl:{note.id}",
                x0,
                top - 14,
                label,
                fill=theme.select,
                font=theme.font(theme.font_small),
                anchor="nw",
            )
