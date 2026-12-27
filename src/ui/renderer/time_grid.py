"""时间网格线的分类与样式。

只负责把“拍内位置 + 网格密度”转换为完整的画布样式，不接触具体画布状态。
半透明细分线使用 fill 的颜色与 alpha 字段，由 Scene 合成到 QPainter 画刷 / 画笔。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from ..theme import Theme


@dataclass(frozen=True)
class TimeGridLineStyle:
    fill: str
    width: float
    alpha: float = 1.0


_RED_FRACTIONS = frozenset({(1, 4), (1, 2), (3, 4)})
_GREEN_FRACTIONS = frozenset({(1, 8), (3, 8), (5, 8), (7, 8)})
_BLUE_FRACTIONS = frozenset(
    {
        (1, 12),
        (1, 6),
        (1, 3),
        (5, 12),
        (7, 12),
        (2, 3),
        (5, 6),
        (11, 12),
    }
)


def _reduced_fraction(numerator: int, denominator: int) -> tuple[int, int]:
    divisor = math.gcd(abs(int(numerator)), int(denominator))
    return int(numerator) // divisor, int(denominator) // divisor


def subdivision_line_style(
    theme: Theme, numerator: int, denominator: int
) -> Optional[TimeGridLineStyle]:
    """返回拍内细分线样式；``None`` 表示当前密度下应省略该线。

    拍内分数先按 2 / 4 / 8 / 12 分位置着色；其余位置使用较淡的中性灰细线。
    彩色细分线使用低亮度的基色、较细的线宽与半透明 alpha；整拍线另用更亮、
    更粗的样式，在视觉层次上压过细分线。
    """
    fraction = _reduced_fraction(numerator, denominator)
    if fraction in _RED_FRACTIONS:
        return TimeGridLineStyle(
            theme.grid_sub_red, theme.grid_sub_width, theme.grid_sub_alpha
        )
    if fraction in _GREEN_FRACTIONS:
        return TimeGridLineStyle(
            theme.grid_sub_green, theme.grid_sub_width, theme.grid_sub_alpha
        )
    if fraction in _BLUE_FRACTIONS:
        return TimeGridLineStyle(
            theme.grid_sub_blue, theme.grid_sub_width, theme.grid_sub_alpha
        )
    return TimeGridLineStyle(
        theme.grid_sub, theme.grid_sub_width * 0.86, theme.grid_sub_alpha * 0.82
    )


def time_grid_line_style(
    theme: Theme,
    *,
    index: int,
    division: int,
    is_beat: bool,
    is_bar: bool,
    draw_subdivision: bool,
    draw_beat: bool,
) -> Optional[TimeGridLineStyle]:
    """返回一条时间网格线的完整样式；``None`` 表示当前密度下不绘制。"""
    if is_bar:
        return TimeGridLineStyle(theme.grid_bar, theme.grid_bar_width)
    if is_beat:
        return (
            TimeGridLineStyle(theme.grid_beat, theme.grid_beat_width)
            if draw_beat
            else None
        )
    if not draw_subdivision:
        return None
    return subdivision_line_style(theme, index % division, division)
