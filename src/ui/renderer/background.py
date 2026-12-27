"""背景层绘制：轨道、网格、合法区域与判定线。"""

from __future__ import annotations
import math
from typing import Optional
import config
from model.chart import Chart
from ..theme import (
    Theme,
    with_alpha,
)
from .time_grid import time_grid_line_style
from ..view import ViewState
from .base import HGRID_LABEL_MIN_PX, HGRID_MIN_STEP_PX
from .state import RenderState


class BackgroundMixin:
    def _draw_lanes(
        self,
        chart: Chart,
        view: ViewState,
        theme: Theme,
        key_prefix: str = "lane",
        highlight_sides: bool = False,
    ) -> None:
        layout = view.layout
        beat_low, beat_high = view.beat_range()
        # 三条临时轨道共用同一份状态段，计算一次即可。
        temp_segments = chart.lane_changes.segments(beat_low, beat_high)
        for index, (x0, x1) in enumerate(layout.lane_rects):
            fill = theme.lane_alt if index % 2 == 0 else theme.lane_alt2
            temporary = layout.is_temporary_lane_index(index)
            # 轨道底色不透明；高亮与临时状态使用半透明覆盖层，由 Qt 做 alpha 合成。
            self.scene.rect(
                f"{key_prefix}:{index}:base",
                x0,
                layout.play_top,
                x1,
                layout.play_bottom,
                fill=fill,
                outline="",
            )
            if highlight_sides and index in (0, len(layout.lane_rects) - 1):
                self.scene.rect(
                    f"{key_prefix}:{index}:side-highlight",
                    x0,
                    layout.play_top,
                    x1,
                    layout.play_bottom,
                    fill=with_alpha(theme.lane_side_highlight, theme.lane_highlight_alpha),
                    outline="",
                )
            if not temporary:
                self.scene.rect(
                    f"{key_prefix}:{index}:border",
                    x0,
                    layout.play_top,
                    x1,
                    layout.play_bottom,
                    fill="",
                    outline=theme.lane_border,
                    width=1,
                )
                continue
            if view.settings.temporary_lane_highlight:
                self.scene.rect(
                    f"{key_prefix}:{index}:temp-highlight",
                    x0,
                    layout.play_top,
                    x1,
                    layout.play_bottom,
                    fill=with_alpha(
                        theme.lane_temp_highlight, theme.lane_temp_highlight_alpha
                    ),
                    outline="",
                )
            # 临时轨道状态：不存在 = 暗红，淡入淡出 = 暗黄，完全出现 = 普通底色。
            state_colors = {
                config.LANE_CHANGE_STATE_ABSENT: theme.lane_temp_absent,
                config.LANE_CHANGE_STATE_FADING: theme.lane_temp_fading,
            }
            for segment_index, (low, high, state) in enumerate(temp_segments):
                color = state_colors.get(state)
                if color is None:
                    continue
                y_low = view.beat_to_y(low)
                y_high = view.beat_to_y(high)
                top = max(layout.play_top, min(y_low, y_high))
                bottom = min(layout.play_bottom, max(y_low, y_high))
                if bottom <= top:
                    continue
                self.scene.rect(
                    f"{key_prefix}:{index}:state:{segment_index}",
                    x0,
                    top,
                    x1,
                    bottom,
                    fill=with_alpha(color, 0.74),
                    outline="",
                )
            self.scene.rect(
                f"{key_prefix}:{index}:border",
                x0,
                layout.play_top,
                x1,
                layout.play_bottom,
                fill="",
                outline=theme.lane_border,
                width=1,
            )
        self.scene.line(
            f"{key_prefix}:frame",
            layout.lane_rects[0][0],
            layout.play_top,
            layout.lane_rects[-1][1],
            layout.play_top,
            fill=theme.lane_border_strong,
            width=1,
        )


    def _draw_legal_area(
        self,
        view: ViewState,
        key_prefix: str = "mouse",
        label: Optional[str] = None,
        label_anchor: str = "nw",
    ) -> None:
        layout = view.layout
        theme = self.theme
        self.scene.rect(
            f"{key_prefix}:legal",
            layout.mouse_left,
            layout.play_top,
            layout.mouse_right,
            layout.play_bottom,
            fill="",
            outline=theme.legal_border,
            width=2,
            dash=(6, 4),
        )
        if label:
            x = layout.mouse_left + 6 if label_anchor.endswith("w") else layout.mouse_right - 6
            self.scene.text(
                f"{key_prefix}:legal-label",
                x,
                layout.play_top + 4,
                label,
                fill=theme.legal_border,
                font=theme.font(theme.font_small),
                anchor=label_anchor,
            )


    def _draw_horizontal_grid(self, chart: Chart, view: ViewState) -> None:
        # 只要设置了横向等分就必然显示（没有单独的开关）
        if not view.settings.horizontal_grid_enabled:
            return
        theme = self.theme
        layout = view.layout
        divisions = max(1, int(view.settings.horizontal_divisions))
        # 等分数量没有上限：太密时隔若干条画一条，只保留有限条线与标签
        spacing = layout.mouse_width / divisions
        stride = max(1, int(math.ceil(HGRID_MIN_STEP_PX / max(1e-9, spacing))))
        show_labels = spacing * stride >= HGRID_LABEL_MIN_PX
        indices = list(range(0, divisions + 1, stride))
        if indices[-1] != divisions:
            indices.append(divisions)          # 右边界那条线始终画
        for i in indices:
            x = view.norm_to_x(i / divisions)
            self.scene.line(
                f"hgrid:{i}",
                x,
                layout.play_top,
                x,
                layout.play_bottom,
                fill=theme.hgrid,
                width=1,
                dash=(2, 6),
            )
            if show_labels:
                self.scene.text(
                    f"hgrid-label:{i}",
                    x + 3,
                    layout.judgment_y - 16,
                    f"{i / divisions:.3g}",
                    fill=theme.text_dim,
                    font=theme.font(theme.font_small),
                    anchor="nw",
                )


    def _draw_time_grid(
        self,
        chart: Chart,
        view: ViewState,
        beat_low: float,
        beat_high: float,
        x0: float,
        x1: float,
        key_prefix: str = "grid",
        bar_labels: bool = True,
        time_labels: bool = True,
        beat_labels: bool = True,
    ) -> None:
        theme = self.theme
        layout = view.layout
        # 密度用“可视范围内最密的一格”（最快 BPM）判断，避免高速段笔画太密
        ppb = view.min_px_per_beat(beat_low, beat_high)
        division = max(1, view.grid_division)
        sub_step = 1.0 / division
        draw_sub = (ppb / division) >= 7.0
        draw_beat = ppb >= 9.0
        # 拍号标注：方便用户照着网格填写“第几拍”的数据
        show_beat_labels = beat_labels and ppb >= 24.0
        show_sub_labels = beat_labels and (ppb / division) >= 44.0
        # 密度自适应：太密时只画拍线，再密时只画小节线
        if draw_sub:
            base_step = sub_step
        elif draw_beat:
            base_step = 1.0
        else:
            base_step = float(max(1, chart.timing.beats_per_bar_at(view.current_beat)))

        bar_lines = set(round(b, 9) for b in chart.timing.bar_lines(beat_low, beat_high))
        first = int(math.floor(beat_low / base_step)) - 1
        last = int(math.ceil(beat_high / base_step)) + 1
        for i in range(first, last + 1):
            beat = i * base_step
            y = view.beat_to_y(beat)
            if y < layout.play_top - 1 or y > layout.play_bottom + 1:
                continue
            is_beat = abs(beat - round(beat)) < 1e-6
            is_bar = round(beat, 9) in bar_lines
            style = time_grid_line_style(
                theme,
                index=i,
                division=division,
                is_beat=is_beat,
                is_bar=is_bar,
                draw_subdivision=draw_sub,
                draw_beat=draw_beat,
            )
            if style is None:
                continue
            self.scene.line(
                f"{key_prefix}:{i}",
                x0,
                y,
                x1,
                y,
                fill=with_alpha(style.fill, style.alpha),
                width=style.width,
            )
            if is_bar:
                if bar_labels:
                    bar_index, _ = chart.timing.bar_index_at(beat + 1e-9)
                    self.scene.text(
                        f"{key_prefix}-label:{i}",
                        x0 + 4,
                        y + 2,
                        f"小节 {bar_index + 1} · 第 {beat:g} 拍",
                        fill=theme.grid_label,
                        font=theme.font(theme.font_small),
                        anchor="nw",
                    )
                if time_labels:
                    self.scene.text(
                        f"{key_prefix}-time:{i}",
                        x1 - 4,
                        y + 2,
                        view.time_label(beat),
                        fill=theme.grid_label,
                        font=theme.font(theme.font_small),
                        anchor="ne",
                    )
            elif show_beat_labels and is_beat:
                self.scene.text(
                    f"{key_prefix}-beat:{i}",
                    x0 + 4,
                    y + 2,
                    f"第 {beat:g} 拍",
                    fill=theme.text_dim,
                    font=theme.font(theme.font_small),
                    anchor="nw",
                )
            elif show_sub_labels and not is_beat:
                self.scene.text(
                    f"{key_prefix}-sub:{i}",
                    x0 + 4,
                    y + 2,
                    f"第 {beat:g} 拍",
                    fill=theme.text_dim,
                    font=theme.font(theme.font_small),
                    anchor="nw",
                )


    def _draw_judgment_line(
        self,
        view: ViewState,
        state: RenderState,
        x0: float,
        x1: float,
        key_prefix: str = "judge",
        accent: bool = False,
        label: Optional[str] = None,
    ) -> None:
        theme = self.theme
        y = view.layout.judgment_y
        self.scene.line(
            key_prefix,
            x0,
            y,
            x1,
            y,
            fill=theme.accent if accent else theme.judge_line,
            width=3,
        )
        if label:
            self.scene.text(
                f"{key_prefix}-label",
                x1 - 4,
                y - 16,
                label,
                fill=theme.judge_line,
                font=theme.font(theme.font_small, bold=True),
                anchor="ne",
            )
