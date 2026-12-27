"""画布帧入口与叠加视图绘制。"""

from __future__ import annotations
import config
from model.chart import Chart
from ..view import ViewState
from .base import HGRID_LAYER, HUD_LAYER, JUDGE_LAYER, LAYER_PLACED, LAYER_PREVIEW, MOUSE_BASE_LAYER, PREVIEW_PENDING_LAYER, PREVIEW_RUBBER_LAYER
from .state import RenderState


class FrameMixin:
    def draw_6k(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """左侧 QGraphicsView：轨道、6K 时间网格、按键物件与判定线。"""
        scene = self.scene
        layout = view.layout
        theme = self.theme
        self._bind_hit_entries(state)
        beat_low, beat_high = view.beat_range()
        scene.begin(LAYER_PLACED)
        scene.set_layer(0)
        scene.rect("bg", 0, 0, layout.width, layout.height, fill=theme.play_bg, outline="")
        scene.rect(
            "pane6:bg",
            layout.pane_6k[0],
            layout.play_top,
            layout.pane_6k[1],
            layout.play_bottom,
            fill=theme.lane_alt,
            outline="",
        )
        scene.set_layer(1)
        self._draw_lanes(chart, view, theme, "lane", view.settings.side_lane_highlight)
        scene.set_layer(2)
        self._draw_time_grid(
            chart, view, beat_low, beat_high, *layout.pane_6k, "grid6", True, False
        )
        scene.set_layer(4)
        self._draw_lane_notes(chart, view, state)
        scene.set_layer(JUDGE_LAYER)
        self._draw_judgment_line(
            view, state, *layout.pane_6k, "judge", accent=False, label="判定线"
        )
        scene.set_layer(HUD_LAYER)
        self._draw_hud(view, state)
        scene.end(LAYER_PLACED)


    def draw_mouse(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """右侧 QGraphicsView：鼠标平面、时间网格、空域 / 禁区与滑键。"""
        scene = self.scene
        layout = view.layout
        theme = self.theme
        self._bind_hit_entries(state)
        beat_low, beat_high = view.beat_range()
        scene.begin(LAYER_PLACED)
        scene.set_layer(0)
        scene.rect("bg", 0, 0, layout.width, layout.height, fill=theme.play_bg, outline="")
        scene.rect(
            "panem:bg",
            layout.pane_mouse[0],
            layout.play_top,
            layout.pane_mouse[1],
            layout.play_bottom,
            fill=theme.pane_bg,
            outline=theme.lane_border,
            width=1,
        )
        scene.set_layer(2)
        self._draw_time_grid(
            chart, view, beat_low, beat_high, *layout.pane_mouse, "gridm", False, True
        )
        scene.set_layer(HGRID_LAYER)
        self._draw_horizontal_grid(chart, view)
        scene.set_layer(MOUSE_BASE_LAYER)
        self._draw_legal_area(view, "mouse", label=None)
        scene.set_layer(4)
        self._draw_mouse_notes(chart, view, state)
        scene.set_layer(JUDGE_LAYER)
        self._draw_judgment_line(
            view, state, *layout.pane_mouse, "judge-mouse", accent=True, label="鼠标判定线"
        )
        self._draw_mouse_extent_labels(view)
        scene.set_layer(HUD_LAYER)
        self._draw_hud(view, state)
        scene.end(LAYER_PLACED)


    def draw_overlay(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """叠加视图：6K 图层在下、鼠标图层在上，合法区域对齐中间轨道。"""
        scene = self.scene
        layout = view.layout
        theme = self.theme
        self._bind_hit_entries(state)
        beat_low, beat_high = view.beat_range()
        focus = view.focus_layer
        dim = float(theme.focus_dim_alpha)
        scene.begin(LAYER_PLACED)
        scene.set_opacity(1.0)
        scene.set_layer(0)
        scene.rect("bg", 0, 0, layout.width, layout.height, fill=theme.play_bg, outline="")

        # 6K 图层：轨道、分割线与按键物件；焦点在鼠标图层时整体淡化。
        scene.set_opacity(dim if focus == config.FOCUS_MOUSE else 1.0)
        scene.set_layer(1)
        scene.rect(
            "pane6:bg",
            layout.pane_6k[0],
            layout.play_top,
            layout.pane_6k[1],
            layout.play_bottom,
            fill=theme.lane_alt,
            outline="",
        )
        self._draw_lanes(chart, view, theme, "lane", view.settings.side_lane_highlight)
        self._draw_overlay_dividers(view, state)
        self._draw_lane_notes(chart, view, state)

        # 时间网格是共享坐标，不随焦点淡化。
        scene.set_opacity(1.0)
        scene.set_layer(2)
        self._draw_time_grid(
            chart,
            view,
            beat_low,
            beat_high,
            layout.play_left,
            layout.play_right,
            "grid",
            True,
            True,
        )

        # 横向辅助网格属于背景层，位于所有物件之下（随鼠标图层淡化）。
        scene.set_opacity(dim if focus == config.FOCUS_LANE else 1.0)
        scene.set_layer(HGRID_LAYER)
        self._draw_horizontal_grid(chart, view)
        # 鼠标图层：合法区域、空域 / 禁区 / 滑键，位于 6K 之上。
        scene.set_layer(MOUSE_BASE_LAYER)
        self._draw_legal_area(view, "mouse", label=None)
        self._draw_mouse_notes(chart, view, state)

        scene.set_opacity(1.0)
        scene.set_layer(JUDGE_LAYER)
        self._draw_judgment_line(
            view,
            state,
            layout.play_left,
            layout.play_right,
            "judge",
            accent=True,
            label="判定线",
        )
        scene.set_layer(HUD_LAYER)
        self._draw_hud(view, state)
        scene.end(LAYER_PLACED)


    def _draw_overlay_dividers(self, view: ViewState, state: RenderState) -> None:
        """叠加视图的 6K 左右边界：沿用分栏分割线的虚线样式，两侧对称。"""
        theme = self.theme
        layout = view.layout
        active = bool(state.divider_active)
        color = theme.accent if active else theme.lane_border_strong
        width = 3 if active else 1
        for side, x in layout.divider_sides():
            self.scene.line(
                f"divider:{side}",
                x,
                layout.play_top,
                x,
                layout.play_bottom,
                fill=color,
                width=width,
                dash=(4, 6),
            )


    def draw_preview(self, chart: Chart, view: ViewState, state: RenderState) -> None:
        """预览层：放置预览 / 框选 / 剪贴板幽灵，每帧重画。

        预览数据由交互层每帧重算（点击推进阶段后不必等鼠标移动），
        这里照常声明一遍 —— 内容没变的图元由 Scene 的差分比较跳过。
        """
        scene = self.scene
        scene.begin(LAYER_PREVIEW)
        scene.set_layer(PREVIEW_PENDING_LAYER)
        self._draw_pending(chart, view, state)
        scene.set_layer(PREVIEW_RUBBER_LAYER)
        self._draw_rubber_band(state)
        scene.end(LAYER_PREVIEW)


    def _draw_mouse_extent_labels(self, view: ViewState) -> None:
        layout = view.layout
        theme = self.theme
        # 两侧溢出余量的边界标注：合法区域之外也画得出来
        self.scene.text(
            "panem:edge-left",
            layout.pane_mouse[0] + 4,
            layout.judgment_y - 32,
            f"{layout.norm_min:.2f}",
            fill=theme.text_dim,
            font=theme.font(theme.font_small),
            anchor="nw",
        )
        self.scene.text(
            "panem:edge-right",
            layout.pane_mouse[1] - 4,
            layout.judgment_y - 32,
            f"{layout.norm_max:.2f}",
            fill=theme.text_dim,
            font=theme.font(theme.font_small),
            anchor="ne",
        )


    def _draw_hud(self, view: ViewState, state: RenderState) -> None:
        theme = self.theme
        layout = view.layout
        if state.message:
            self.scene.text(
                "hud-message",
                layout.width / 2,
                layout.play_top + 54,
                state.message,
                fill=theme.text_warn,
                font=theme.font(theme.font_normal, bold=True),
                anchor="n",
            )
