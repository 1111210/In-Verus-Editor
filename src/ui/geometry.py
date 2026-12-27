"""物件在屏幕上的几何：包围盒、多边形、命中测试。

渲染层与交互层共用这里的计算，保证“看到的”和“点得到的”一致。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import config
from model.chart import Chart
from model.lanes import lane_covers_original, lane_display_span
from model.notes import (
    LaneNote,
    MouseRegion,
    MouseSlide,
    Note,
    note_stack_key,
)
from .view import ViewState

# 单键厚度（细矩形，以判定时刻为垂直中点）
TAP_MIN_PX = 9.0
SLIDE_MIN_PX = 22.0
REGION_SAMPLES = 40

Bounds = Tuple[float, float, float, float]
Point = Tuple[float, float]


@dataclass(frozen=True)
class LaneNoteGeometry:
    """轨道按键（6K / 9K 显示）的唯一屏幕几何，供渲染与命中测试共同使用。"""

    x0: float
    x1: float
    y_head: float
    y_tail: float
    top: float
    bottom: float

    @property
    def bounds(self) -> Bounds:
        return (self.x0, self.top, self.x1, self.bottom)


@dataclass(frozen=True)
class SlideGeometry:
    """鼠标滑键的屏幕位置与已裁剪的可见包围盒。"""

    y: float
    x_start: float
    x_end: float
    x0: float
    x1: float
    direction: float
    bounds: Bounds


def mouse_pane_rect(view: ViewState) -> Bounds:
    """鼠标平面在屏幕上的显示范围（只在横向裁剪，y 方向不限制）。"""
    left, right = view.layout.pane_mouse
    return (float(left), -1e9, float(right), 1e9)


def visible_y_band(view: ViewState, margin: float = 120.0) -> Tuple[float, float]:
    """纵向“值得保留采样点 / 需要参与叠加”的范围：游玩区上下各留一点余量。

    空域 / 禁区在屏幕外的连续段只用首尾两点表示（见
    region_beat_samples），这里就是判定“在不在屏幕内”的那条带。
    """
    layout = view.layout
    return (layout.play_top - margin, layout.play_bottom + margin)


def clip_bounds(bounds: Bounds, rect: Bounds) -> Optional[Bounds]:
    """两个矩形的交集；没有交集时返回 None。"""
    x0 = max(bounds[0], rect[0])
    y0 = max(bounds[1], rect[1])
    x1 = min(bounds[2], rect[2])
    y1 = min(bounds[3], rect[3])
    if x0 > x1 or y0 > y1:
        return None
    return (x0, y0, x1, y1)


def clip_segment(a: Point, b: Point, rect: Bounds) -> Optional[Tuple[Point, Point]]:
    """Liang–Barsky：把线段裁剪到矩形内；完全在外时返回 None。"""
    x0, y0 = a
    x1, y1 = b
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x0 - rect[0]),
        (dx, rect[2] - x0),
        (-dy, y0 - rect[1]),
        (dy, rect[3] - y0),
    ):
        if abs(p) < 1e-12:
            if q < 0.0:
                return None
            continue
        ratio = q / p
        if p < 0.0:
            if ratio > t1:
                return None
            t0 = max(t0, ratio)
        else:
            if ratio < t0:
                return None
            t1 = min(t1, ratio)
    return (
        (x0 + t0 * dx, y0 + t0 * dy),
        (x0 + t1 * dx, y0 + t1 * dy),
    )


def clip_polyline(points: Sequence[Point], rect: Bounds) -> List[List[Point]]:
    """把折线裁剪到矩形内，返回若干条连续可见段（可能为空）。"""
    runs: List[List[Point]] = []
    current: List[Point] = []
    for index in range(len(points) - 1):
        segment = clip_segment(points[index], points[index + 1], rect)
        if segment is None:
            if len(current) >= 2:
                runs.append(current)
            current = []
            continue
        start, end = segment
        if current and abs(current[-1][0] - start[0]) < 1e-6 and abs(current[-1][1] - start[1]) < 1e-6:
            current.append(end)
        else:
            if len(current) >= 2:
                runs.append(current)
            current = [start, end]
    if len(current) >= 2:
        runs.append(current)
    return runs


def clip_polygon(points: Sequence[Point], rect: Bounds) -> List[Point]:
    """Sutherland–Hodgman：把多边形裁剪到矩形内；完全在外时返回空列表。"""
    if len(points) < 3:
        return []
    x0, y0, x1, y1 = rect
    output: List[Point] = list(points)

    def inside(point: Point, edge: str) -> bool:
        px, py = point
        if edge == "left":
            return px >= x0
        if edge == "right":
            return px <= x1
        if edge == "top":
            return py >= y0
        return py <= y1

    def cross(a: Point, b: Point, edge: str) -> Point:
        ax, ay = a
        bx, by = b
        if edge in ("left", "right"):
            ex = x0 if edge == "left" else x1
            t = (ex - ax) / ((bx - ax) or 1e-12)
            return (ex, ay + t * (by - ay))
        ey = y0 if edge == "top" else y1
        t = (ey - ay) / ((by - ay) or 1e-12)
        return (ax + t * (bx - ax), ey)

    for edge in ("left", "right", "top", "bottom"):
        if not output:
            break
        source, output = output, []
        previous = source[-1]
        previous_inside = inside(previous, edge)
        for current in source:
            current_inside = inside(current, edge)
            if current_inside:
                if not previous_inside:
                    output.append(cross(previous, current, edge))
                output.append(current)
            elif previous_inside:
                output.append(cross(previous, current, edge))
            previous, previous_inside = current, current_inside
    return output if len(output) >= 3 else []


def hit_signature(view: ViewState) -> tuple:
    """命中缓存的“有效性签名”：视图、物件数量或显示模式一变就失效。"""
    layout = view.layout
    chart = view.chart
    return (
        round(float(view.current_beat), 6),
        round(float(view.px_per_second()), 6),
        int(layout.width),
        int(layout.height),
        round(float(layout.judgment_y), 6),
        int(getattr(chart, "revision", 0)),
        id(chart.timing),
        int(getattr(chart.timing, "revision", 0)),
        tuple(
            (group.id, id(group), int(getattr(group, "revision", 0)))
            for group in chart.speed_groups
        ),
        bool(view.settings.show_past_notes),
        bool(view.settings.ignore_speed_groups),
        bool(layout.nine_key),
        bool(layout.overlay),
        tuple(round(float(x), 3) for rect in layout.lane_rects for x in rect),
    )


@dataclass
class HitCache:
    """上一帧渲染时算好的可见物件几何，供点击 / 框选复用。

    渲染器每帧把“真正画出来的”物件（已经过可见性与显示规则过滤）连同它们的
    包围盒（空域还带多边形）写进来，于是命中测试只需遍历屏幕内的物件，
    不必再对整张谱面重算几何。
    """

    signature: tuple = ()
    entries: List[Tuple[Note, Bounds, Optional[List[Point]]]] = field(default_factory=list)

    def valid_for(self, view: ViewState) -> bool:
        # 只看签名：视图里一个物件都没有时 entries 为空，但缓存依然是有效的
        # （随机点在空白处点击不应退化成对整张谱面的全量扫描）。
        return self.signature != () and self.signature == hit_signature(view)

    def query_point(self, x: float, y: float) -> List[Note]:
        hits: List[Note] = []
        for note, bounds, polygon in self.entries:
            if polygon is not None:
                if point_in_polygon(x, y, polygon):
                    hits.append(note)
            elif point_in_rect(x, y, bounds, pad=config.HIT_PADDING_PX):
                hits.append(note)
        hits.sort(key=note_stack_key, reverse=True)
        return hits

    def query_box(self, x0: float, y0: float, x1: float, y1: float) -> List[Note]:
        left, right = min(x0, x1), max(x0, x1)
        top, bottom = min(y0, y1), max(y0, y1)
        found: List[Note] = []
        for note, bounds, polygon in self.entries:
            bx0, by0, bx1, by1 = bounds
            if bx1 < left or bx0 > right or by1 < top or by0 > bottom:
                continue
            if polygon is not None and not polygon_intersects_rect(
                polygon, (left, top, right, bottom)
            ):
                continue
            found.append(note)
        return found


def lane_note_pads(note: LaneNote, view: ViewState | None = None) -> Tuple[float, float]:
    """按键左右留白：显示为多轨时略小，单轨时略大。"""
    multi = note.is_multi
    if view is not None:
        layout = view.layout
        low, high = lane_display_span(note.lane_start, note.lane_end, layout.nine_key)
        multi = low != high
    pad = 6.0 if multi else 9.0
    return pad, pad


def lane_note_geometry(note: LaneNote, view: ViewState) -> LaneNoteGeometry:
    """计算单键 / 长按的屏幕几何，供渲染和命中测试共同使用。"""

    layout = view.layout
    group = view.display_group(note)
    pad, _ = lane_note_pads(note, view)
    x0, x1 = layout.lane_inner_span(note.lane_start, note.lane_end, pad)
    y_head = view.note_y(note.beat_start, group)
    y_tail = view.note_y(note.beat_end, group) if note.is_hold else y_head
    top = min(y_head, y_tail)
    bottom = max(y_head, y_tail)
    if note.is_hold:
        if bottom - top < TAP_MIN_PX:
            # 退化成一个点时向上补足：起始位置始终贴在它的时间网格线上
            top = bottom - TAP_MIN_PX
    else:
        top = y_head - TAP_MIN_PX / 2.0
        bottom = y_head + TAP_MIN_PX / 2.0
    return LaneNoteGeometry(x0, x1, y_head, y_tail, top, bottom)


def lane_note_bounds(note: LaneNote, chart: Chart, view: ViewState) -> Bounds:
    return lane_note_geometry(note, view).bounds


def slide_geometry(note: MouseSlide, view: ViewState) -> Optional[SlideGeometry]:
    """计算滑键的屏幕几何；完全落在鼠标平面横向范围外时返回 None。"""

    group = view.display_group(note)
    y = view.note_y(note.beat, group)
    x_start = view.norm_to_x(note.x_start)
    x_end = view.norm_to_x(note.x_end)
    x0, x1 = min(x_start, x_end), max(x_start, x_end)
    if x1 - x0 < 3.0:
        x1 = x0 + 3.0
    bounds = clip_bounds(
        (x0 - 1.5, y - SLIDE_MIN_PX / 2, x1 + 1.5, y + SLIDE_MIN_PX / 2),
        mouse_pane_rect(view),
    )
    if bounds is None:
        return None
    direction = 1.0 if x_end >= x_start else -1.0
    return SlideGeometry(y, x_start, x_end, x0, x1, direction, bounds)


def slide_bounds(note: MouseSlide, chart: Chart, view: ViewState) -> Optional[Bounds]:
    geometry = slide_geometry(note, view)
    return geometry.bounds if geometry is not None else None


def region_edges(
    note: MouseRegion, chart: Chart, view: ViewState, samples: int = REGION_SAMPLES
) -> Tuple[List[Point], List[Point]]:
    """空域的左右边界点列（未裁剪，从开头到结尾）。

    采样点只保留屏幕附近的部分（见 region_beat_samples）：
    长空域 / 禁区加上大量速度段时，屏幕外的段不会产出成百上千个无用点。
    """
    left_edge: List[Point] = []
    right_edge: List[Point] = []
    for beat, progress, y in region_beat_samples(note, chart, view, samples):
        left_edge.append((view.norm_to_x(note.left.value_at(progress)), y))
        right_edge.append((view.norm_to_x(note.right.value_at(progress)), y))
    return left_edge, right_edge


def region_beat_samples(
    note: MouseRegion, chart: Chart, view: ViewState, samples: int = REGION_SAMPLES
):
    """逐点给出空域/禁区的 (beat, progress, y)（按拍升序）。

    断点 = 两端 ∪ 该显示速度组内的速度段边界 ∪ BPM 段边界；区域骨架按谱面 /
    时序 / 速度组版本缓存在 ``view.geometry``，每帧只按可视世界区间取出相关
    分段并采样。与可视带不相交的连续段只保留首尾两个点；相交段按可见像素高度
    细分，samples 是所有细分点的总预算。
    """
    skeleton = view.geometry.region_skeleton(note)
    low, high = visible_y_band(view)
    yield from skeleton.sample(
        samples,
        current_world=skeleton.scroll.value_at(float(view.current_beat)),
        judgment_y=view.layout.judgment_y,
        px_per_second=view.px_per_second(),
        visible_y_low=low,
        visible_y_high=high,
    )


def region_polygon(note: MouseRegion, chart: Chart, view: ViewState, samples: int = REGION_SAMPLES) -> List[Point]:
    """空域的屏幕多边形（已裁剪到鼠标平面的显示范围）。"""
    left_edge, right_edge = region_edges(note, chart, view, samples)
    polygon = left_edge + list(reversed(right_edge))
    return clip_polygon(polygon, mouse_pane_rect(view))


def region_bounds(note: MouseRegion, chart: Chart, view: ViewState) -> Optional[Bounds]:
    points = region_polygon(note, chart, view, samples=16)
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def note_bounds(note: Note, chart: Chart, view: ViewState) -> Optional[Bounds]:
    """物件在屏幕上的命中包围盒；完全被鼠标平面裁掉时返回 None。

    6K 物件不受裁剪；鼠标平面物件的真实几何可能超出显示范围，命中测试与渲染
    一致地裁剪到 pane_mouse。
    """
    if isinstance(note, LaneNote):
        if not view.layout.nine_key and not lane_covers_original(
            note.lane_start, note.lane_end
        ):
            return None
        return lane_note_bounds(note, chart, view)
    if isinstance(note, MouseRegion):
        return region_bounds(note, chart, view)
    if isinstance(note, MouseSlide):
        bounds = slide_bounds(note, chart, view)
        return clip_bounds(bounds, mouse_pane_rect(view))
    return None


def point_in_rect(px: float, py: float, bounds: Bounds, pad: float = 0.0) -> bool:
    x0, y0, x1, y1 = bounds
    return (x0 - pad) <= px <= (x1 + pad) and (y0 - pad) <= py <= (y1 + pad)


def point_in_polygon(px: float, py: float, points: Sequence[Point]) -> bool:
    inside = False
    n = len(points)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = points[i]
        xj, yj = points[j]
        if (yi > py) != (yj > py):
            x_cross = (xj - xi) * (py - yi) / ((yj - yi) or 1e-9) + xi
            if px < x_cross:
                inside = not inside
        j = i
    return inside


def polygon_intersects_rect(points: Sequence[Point], rect: Bounds) -> bool:
    """多边形与矩形是否有面积相交（仅擦边、单点接触不算）。"""
    if len(points) < 3:
        return False
    x0, y0, x1, y1 = rect
    clipped = clip_polygon(points, (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    if len(clipped) < 3:
        return False
    area2 = 0.0
    previous = clipped[-1]
    for current in clipped:
        area2 += previous[0] * current[1] - current[0] * previous[1]
        previous = current
    return abs(area2) > 1e-6


def note_hit(note: Note, chart: Chart, view: ViewState, x: float, y: float) -> bool:
    if isinstance(note, MouseRegion):
        return point_in_polygon(x, y, region_polygon(note, chart, view))
    bounds = note_bounds(note, chart, view)
    return bounds is not None and point_in_rect(x, y, bounds, pad=config.HIT_PADDING_PX)


def note_in_time(note: Note, current_beat: float, show_past: bool = False) -> bool:
    """物件是否还没到判定时间（或正在判定中）。

    显示规则：判定线越过物件的判定时刻后就不再显示。
    长按与空域按结束时刻（tail_beat）计算，
    因此按住期间整条长按 / 整个区域依然可见。
    show_past=True 时（视图菜单「显示更早的物件」）不做这条过滤，
    已经判过的物件照样绘制在判定线下方。
    """
    if show_past:
        return True
    return float(current_beat) <= float(note.tail_beat) + 1e-9


def notes_at(
    chart: Chart,
    view: ViewState,
    x: float,
    y: float,
    limit: Optional[int] = None,
    cache: Optional["HitCache"] = None,
) -> List[Note]:
    """返回该点下的物件（上层优先）。"""
    if cache is not None and cache.valid_for(view):
        hits = cache.query_point(x, y)
        return hits[:limit] if limit is not None else hits
    show_past = bool(getattr(view.settings, "show_past_notes", False))
    hits = [
        n
        for n in view.candidate_notes(chart.sorted_notes())
        if note_in_time(n, view.current_beat, show_past) and note_hit(n, chart, view, x, y)
    ]
    hits.sort(key=note_stack_key, reverse=True)
    if limit is not None:
        return hits[:limit]
    return hits


def notes_in_box(
    chart: Chart,
    view: ViewState,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    cache: Optional["HitCache"] = None,
) -> List[Note]:
    if cache is not None and cache.valid_for(view):
        return cache.query_box(x0, y0, x1, y1)
    left, right = min(x0, x1), max(x0, x1)
    top, bottom = min(y0, y1), max(y0, y1)
    show_past = bool(getattr(view.settings, "show_past_notes", False))
    found: List[Note] = []
    for note in view.candidate_notes(chart.sorted_notes()):
        if not note_in_time(note, view.current_beat, show_past):
            continue
        if isinstance(note, MouseRegion):
            polygon = region_polygon(note, chart, view)
            if polygon_intersects_rect(polygon, (left, top, right, bottom)):
                found.append(note)
            continue
        bounds = note_bounds(note, chart, view)
        if bounds is None:
            continue
        bx0, by0, bx1, by1 = bounds
        if bx1 < left or bx0 > right or by1 < top or by0 > bottom:
            continue
        found.append(note)
    return found
