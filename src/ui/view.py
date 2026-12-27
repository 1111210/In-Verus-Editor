"""视图变换：屏幕 <-> 时间轴（拍）的换算、落位、吸附与缩放。

画布左右分成两个独立区域：左边是 6K 下落式区域，右边是鼠标平面区域。
两个区域共用同一条判定线（同一个 y）与同一套时间网格，所以滚动 / 缩放天然同步。
开启 9K 模式后，左边按 9 条轨道排列（插入三条临时轨道）。
叠加视图把两部分画到同一块画布：6K 轨道块居中，鼠标合法区域对齐中间 4 / 7 条轨道。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import List, Optional, Tuple

import config
from editor_settings import EditorSettings, normalize_split_ratio
from model.chart import Chart
from model.lanes import (
    is_temporary_lane,
    lane_display_span,
    lane_from_display_index,
)
from model.notes import LaneNote, Note
from model.speed import SpeedGroup, SpeedSegment

from .geometry_cache import ViewGeometryCache

# 渲染 / 命中候选窗口的像素余量（与渲染器的剔除边界保持一致）：
# RENDER_MARGIN_PX 是画布上下各留的绘制余量，CANDIDATE_PAD_PX 覆盖图形自身厚度。
RENDER_MARGIN_PX = 80.0
CANDIDATE_PAD_PX = 32.0

# 「忽略速度组」显示模式使用的恒速组：流速恒为 1，位置与时间网格一致。
# 共享只读实例，不参与任何编辑 / 保存，只在绘制与命中测试时顶替真实速度组。
IDENTITY_GROUP = SpeedGroup(
    config.DEFAULT_GROUP_ID,
    "1x 恒速",
    [SpeedSegment(0.0, config.DEFAULT_SPEED_MULTIPLIER)],
)


def _column_rects(bounds: Tuple[float, float], count: int, gap: float = 2.0) -> List[Tuple[float, float]]:
    x0, x1 = bounds
    span = max(1.0, x1 - x0)
    width = (span - gap * (count - 1)) / count
    rects: List[Tuple[float, float]] = []
    x = float(x0)
    for _ in range(count):
        rects.append((x, x + width))
        x += width + gap
    rects[-1] = (rects[-1][0], float(x1))
    return rects


@dataclass
class Layout:
    """游玩区的几何划分（像素）。"""

    width: int = 1200
    height: int = 700
    margin_x: int = 14
    pad_top: int = 8
    pad_bottom: int = 12
    split_ratio: float = config.SPLIT_6K_RATIO
    # 9K 模式：6K 区域渲染为 9 条轨道（插入三条临时轨道）
    nine_key: bool = False
    # 叠加视图：6K 轨道块居中，鼠标平面覆盖整块 6K 画布
    overlay: bool = False

    def __post_init__(self) -> None:
        self.recompute()

    @property
    def lane_count(self) -> int:
        return config.NINE_KEY_LANE_COUNT if self.nine_key else config.LANE_COUNT

    # ------------------------------------------------------------------ 计算
    def recompute(self) -> None:
        self.play_left = self.margin_x
        self.play_right = max(self.margin_x + 10, self.width - self.margin_x)
        self.play_top = self.pad_top
        self.play_bottom = max(self.pad_top + 10, self.height - self.pad_bottom)
        self.judgment_y = (
            self.play_top + (self.play_bottom - self.play_top) * config.JUDGMENT_LINE_RATIO
        )
        self.play_width = self.play_right - self.play_left

        usable = max(120.0, self.play_width - config.PANE_GAP)
        k6_width = max(120.0, usable * self.split_ratio)
        if self.overlay:
            center = (self.play_left + self.play_right) / 2.0
            self.pane_6k = (
                float(center - k6_width / 2.0),
                float(center + k6_width / 2.0),
            )
            self.pane_mouse = (float(self.play_left), float(self.play_right))
        else:
            self.pane_6k = (float(self.play_left), float(self.play_left + k6_width))
            self.pane_mouse = (
                float(self.play_left + k6_width + config.PANE_GAP),
                float(self.play_right),
            )
        self.lane_rects = _column_rects(self.pane_6k, self.lane_count)
        self.norm_min = -float(config.MOUSE_OVERFLOW_NORM)
        self.norm_max = 1.0 + float(config.MOUSE_OVERFLOW_NORM)
        if self.overlay:
            # 合法区域 0..1 对齐中间轨道：6K 取中间 4 条，9K 取中间 7 条；
            # 合法区域之外仍按真实归一化坐标映射，由画布整体范围裁剪。
            inset = max(0, int(config.OVERLAY_LEGAL_LANE_INSET))
            first = min(inset, len(self.lane_rects) - 1)
            last = max(first, len(self.lane_rects) - 1 - inset)
            self.mouse_left = self.lane_rects[first][0]
            self.mouse_right = self.lane_rects[last][1]
        else:
            # 鼠标平面显示范围 = 合法区域 0..1 + 两侧各 MOUSE_OVERFLOW_NORM 的溢出余量：
            # 区域边界允许超出 0..1，多出来的部分也要看得见。
            pane_w = max(20.0, self.pane_mouse[1] - self.pane_mouse[0])
            scale = pane_w / (self.norm_max - self.norm_min)
            self.mouse_left = self.pane_mouse[0] - self.norm_min * scale
            self.mouse_right = self.pane_mouse[0] + (1.0 - self.norm_min) * scale

        self.mouse_width = self.mouse_right - self.mouse_left
        self.divider_x = (self.pane_6k[1] + self.pane_mouse[0]) / 2.0

    # -------------------------------------------------------------- 区域判断
    def in_6k_pane(self, x: float) -> bool:
        return self.pane_6k[0] - 1 <= x <= self.pane_6k[1] + 1

    def in_mouse_pane(self, x: float) -> bool:
        return self.pane_mouse[0] - 1 <= x <= self.pane_mouse[1] + 1

    # ------------------------------------------------------------ 分栏拖动
    def usable_width(self) -> float:
        """两个区域可以分配的总宽度（扣掉中间间隔）。"""
        return max(120.0, self.play_width - config.PANE_GAP)

    def min_split_ratio(self) -> float:
        """6K 区域的最小占比（保证两边都还看得清）。"""
        return min(0.45, config.SPLIT_MIN_PANE_PX / self.usable_width())

    def clamp_split_ratio(self, ratio: float) -> float:
        """按当前窗口宽度夹取 6K 区域占比。"""
        low = self.min_split_ratio()
        return min(1.0 - low, max(low, float(ratio)))

    def ratio_from_divider(self, x: float) -> float:
        """把画布横坐标换算成 6K 的宽度占比（含最小宽度夹取）。"""
        ratio = (float(x) - self.play_left) / self.usable_width()
        return self.clamp_split_ratio(ratio)

    def divider_sides(self) -> Tuple[Tuple[str, float], ...]:
        """叠加视图下 6K 的左右可拖动边界；普通视图返回空元组。"""
        if not self.overlay:
            return ()
        return (("left", float(self.pane_6k[0])), ("right", float(self.pane_6k[1])))

    def ratio_from_boundary(self, x: float) -> float:
        """叠加视图：拖动的边界横坐标 -> 中心对称的 6K 宽度占比。"""
        center = (self.play_left + self.play_right) / 2.0
        width = 2.0 * abs(float(x) - center)
        return self.clamp_split_ratio(width / self.usable_width())

    # -------------------------------------------------------------- 轨道几何
    def lane_span(self, lane_start: float, lane_end: float) -> Tuple[float, float]:
        """轨道编号区间 -> 显示轨道的左右边界（6K 模式折叠临时轨道）。"""
        low, high = lane_display_span(lane_start, lane_end, self.nine_key)
        return self.lane_rects[low][0], self.lane_rects[high][1]

    def lane_inner_span(
        self, lane_start: float, lane_end: float, pad: float
    ) -> Tuple[float, float]:
        """轨道区间的左右边界各向内收 pad 像素，窄轨时按比例收窄避免翻转。"""
        x0, x1 = self.lane_span(lane_start, lane_end)
        limit = max(1.0, (x1 - x0) * 0.18)
        inset = min(max(0.0, float(pad)), limit)
        return x0 + inset, x1 - inset

    def lane_at(self, x: float) -> Optional[int]:
        """返回该横坐标所在的显示轨道下标；不在 6K 区域内返回 None。"""
        if not self.in_6k_pane(x):
            return None
        for index, (x0, x1) in enumerate(self.lane_rects):
            if x0 - 1 <= x <= x1 + 1:
                return index
        return None

    def lane_position_at(self, x: float) -> Optional[float]:
        """返回该横坐标对应的谱面轨道编号（9K 模式可能是 1.5 / 2.5 / 3.5）。"""
        index = self.lane_at(x)
        if index is None:
            return None
        return lane_from_display_index(index, self.nine_key)

    def is_temporary_lane_index(self, index: int) -> bool:
        """显示轨道下标是否对应 9K 的临时轨道。"""
        if not self.nine_key or not 0 <= index < len(self.lane_rects):
            return False
        return is_temporary_lane(lane_from_display_index(index, True))


class ViewState:
    """把 (beat, 归一化横向位置) 映射到画布像素。"""

    def __init__(
        self,
        chart: Chart,
        layout: Optional[Layout] = None,
        settings: Optional[EditorSettings] = None,
    ) -> None:
        self.chart = chart
        self.settings = settings or chart.settings
        self.layout = layout or Layout()
        if layout is None:
            self.layout.overlay = bool(
                getattr(self.settings, "overlay_view", False)
            )
            self.layout.split_ratio = self._mode_split_ratio(self.layout.overlay)
        self.current_beat = 0.0
        self.layout.nine_key = self._lane_count_nine_key()
        self.layout.recompute()
        self._geometry_cache: Optional[ViewGeometryCache] = None
        self._geometry_cache_key: Optional[tuple] = None

    # ------------------------------------------------------------------ 绑定
    def set_chart(
        self, chart: Chart, settings: Optional[EditorSettings] = None
    ) -> None:
        self.chart = chart
        self.settings = settings or chart.settings
        self.sync_lane_count_mode()

    def resize(self, width: int, height: int) -> None:
        self.layout.width = max(320, int(width))
        self.layout.height = max(240, int(height))
        self.layout.recompute()
        self.layout.split_ratio = self.layout.clamp_split_ratio(self.layout.split_ratio)
        self.layout.recompute()

    def set_split_ratio(self, ratio: float, persist: bool = True) -> None:
        """拖动分界线：夹取并应用 6K 区域占比，默认同步到当前视图的比例设置。"""
        self.layout.split_ratio = self.layout.clamp_split_ratio(ratio)
        self.layout.recompute()
        if persist:
            if self.layout.overlay:
                self.settings.overlay_split_ratio = self.layout.split_ratio
            else:
                self.settings.split_ratio = self.layout.split_ratio

    def _mode_split_ratio(self, overlay: bool) -> float:
        """取当前视图模式对应的 6K 宽度占比设置。"""
        if overlay:
            value = getattr(
                self.settings, "overlay_split_ratio", self.settings.split_ratio
            )
        else:
            value = self.settings.split_ratio
        return normalize_split_ratio(value)

    def _lane_count_nine_key(self) -> bool:
        """按轨道数选项与当前判定线位置求出实际显示是否为 9K。"""
        mode = self.settings.lane_count_mode
        if mode == config.LANE_COUNT_MODE_AUTO:
            return self.chart.lane_changes.uses_nine_key_at(self.current_beat)
        return mode == config.LANE_COUNT_MODE_9K

    def sync_lane_count_mode(self) -> bool:
        """按轨道数选项同步实际轨道数，返回实际轨道数是否发生变化。"""
        return self.set_nine_key_mode(self._lane_count_nine_key())

    def set_nine_key_mode(self, enabled: bool) -> bool:
        """切换 6K / 9K 显示并重算轨道几何，返回实际轨道数是否发生变化。"""
        enabled = bool(enabled)
        if self.layout.nine_key == enabled:
            return False
        self.layout.nine_key = enabled
        self.layout.recompute()
        return True

    def set_overlay_mode(self, enabled: bool) -> None:
        """切换叠加视图并重算居中轨道块与合法区域几何。"""
        enabled = bool(enabled)
        if self.layout.overlay == enabled:
            return
        self.layout.overlay = enabled
        self.layout.split_ratio = self.layout.clamp_split_ratio(
            self._mode_split_ratio(enabled)
        )
        self.layout.recompute()

    def divider_at(self, x: float) -> bool:
        """该横坐标是否落在分界线的可抓取范围内。"""
        if self.layout.overlay:
            return any(
                abs(float(x) - edge) <= config.DIVIDER_GRAB_PX
                for _side, edge in self.layout.divider_sides()
            )
        return abs(float(x) - self.layout.divider_x) <= config.DIVIDER_GRAB_PX

    @property
    def focus_layer(self) -> str:
        value = str(getattr(self.settings, "focus_layer", config.DEFAULT_FOCUS_LAYER))
        return value if value in config.FOCUS_ORDER else config.DEFAULT_FOCUS_LAYER

    def note_selectable(self, note: Note) -> bool:
        """物件在当前焦点图层下是否能被选择；普通双画布视图不设限制。"""
        if not self.layout.overlay:
            return True
        focus = self.focus_layer
        if focus == config.FOCUS_LANE:
            return isinstance(note, LaneNote)
        if focus == config.FOCUS_MOUSE:
            return not isinstance(note, LaneNote)
        return True

    # ------------------------------------------------------------------ 缩放
    @property
    def zoom_seconds(self) -> float:
        return self.settings.zoom_seconds

    @property
    def grid_division(self) -> int:
        return self.settings.grid_division

    def seconds_per_beat(self) -> float:
        return self.chart.timing.seconds_per_beat(self.current_beat)

    def px_per_second(self) -> float:
        """纵向比例：判定线以上固定显示 zoom_seconds 秒，因此是常数。

        这是“BPM 变更处时间轴立刻改变大小”的关键 —— 比例只由缩放决定，
        不随判定线所在的 BPM 段变化，所以判定线经过 BPM 变更时不会整屏突变；
        每拍在屏幕上的长度则 = 每秒像素 × 该段的每拍秒数（BPM 越高格子越密）。
        """
        above = max(40.0, self.layout.judgment_y - self.layout.play_top)
        return above / max(1e-6, self.zoom_seconds)

    def min_px_per_beat(self, beat_low: float, beat_high: float) -> float:
        """可视范围内最小的每拍像素长度（最密的格子），用于决定画不画细分线。"""
        fastest = self.chart.timing.min_seconds_per_beat(
            beat_low, beat_high, self.current_beat
        )
        return fastest * self.px_per_second()

    def visible_beats(self) -> float:
        """当前可视窗口实际覆盖多少拍（按真实映射，BPM 不均匀也准确）。"""
        low, high = self.beat_range()
        return max(0.0, high - low)

    def zoom_by(self, factor: float) -> None:
        settings = self.settings
        settings.zoom_seconds = min(
            config.ZOOM_MAX_SECONDS,
            max(config.ZOOM_MIN_SECONDS, settings.zoom_seconds * float(factor)),
        )

    # ------------------------------------------------------------------ 时间
    def snap_beat(self, beat: float) -> float:
        return self.chart.timing.snap_beat(beat, self.grid_division)

    def grid_step(self) -> float:
        return 1.0 / max(1, self.grid_division)

    def beat_to_y(self, beat: float) -> float:
        """时间网格（默认流速）的映射：两个区域共用。

        纵向按秒线性：y = 判定线 − (两拍的秒数差) × 每秒像素。
        于是 BPM 变更处之后的格子立刻按新 BPM 变密 / 变疏，判定线经过时不会整屏突变。
        """
        timing = self.chart.timing
        delta = timing.beat_to_seconds(beat) - timing.beat_to_seconds(self.current_beat)
        return self.layout.judgment_y - delta * self.px_per_second()

    def y_to_beat(self, y: float) -> float:
        timing = self.chart.timing
        target = (
            timing.beat_to_seconds(self.current_beat)
            + (self.layout.judgment_y - float(y)) / self.px_per_second()
        )
        return timing.seconds_to_beat(target)

    def note_y(self, beat: float, group: SpeedGroup | None = None) -> float:
        """物件映射：判定时刻一定落在判定线上，其余时刻由速度组反推。

        开启「忽略速度组」后所有物件都按 1 倍恒速绘制（与时间网格一致）。
        """
        if group is None or self.ignore_speed_groups or group.is_identity:
            return self.beat_to_y(beat)
        scroll = self.geometry.scroll_for_group(group)
        distance = scroll.value_at(float(beat)) - scroll.value_at(
            float(self.current_beat)
        )
        return self.layout.judgment_y - distance * self.px_per_second()

    # ------------------------------------------------------------ 速度组显示
    @property
    def ignore_speed_groups(self) -> bool:
        """视图选项「忽略速度组」：只影响显示，不改动速度组本身。"""
        return bool(self.settings.ignore_speed_groups)

    def display_group(self, note: Note) -> SpeedGroup:
        """绘制 / 命中该物件时使用的速度组（开启忽略时统一用恒速组）。"""
        if self.ignore_speed_groups:
            return IDENTITY_GROUP
        return self.chart.group_by_id(note.group)

    def beat_range(self) -> Tuple[float, float]:
        return (
            self.y_to_beat(self.layout.play_bottom),
            self.y_to_beat(self.layout.play_top),
        )

    def _geometry_signature(self) -> tuple:
        chart = self.chart
        timing = chart.timing
        groups = tuple(
            (group.id, id(group), int(getattr(group, "revision", 0)))
            for group in chart.speed_groups
        )
        return (
            id(chart),
            int(getattr(chart, "revision", 0)),
            id(timing),
            int(getattr(timing, "revision", 0)),
            groups,
            bool(self.ignore_speed_groups),
        )

    @property
    def geometry(self) -> ViewGeometryCache:
        """当前谱面与显示模式对应的世界坐标索引缓存。"""
        key = self._geometry_signature()
        if self._geometry_cache is None or self._geometry_cache_key != key:
            self._geometry_cache = ViewGeometryCache(
                self.chart, bool(self.ignore_speed_groups)
            )
            self._geometry_cache_key = key
        return self._geometry_cache

    def candidate_notes_in_band(self, y_min: float, y_max: float) -> List[Note]:
        """返回纵坐标范围附近可能可见的候选物件（未做显示时刻过滤）。

        在每组自身的世界坐标中做区间查询，正流速、零流速、负流速统一处理；
        返回结果按谱面排序，两侧各留 CANDIDATE_PAD_PX 像素覆盖图形厚度。
        """
        return self.geometry.query(
            float(y_min) - CANDIDATE_PAD_PX,
            float(y_max) + CANDIDATE_PAD_PX,
            current_beat=float(self.current_beat),
            px_per_second=self.px_per_second(),
            judgment_y=self.layout.judgment_y,
        )

    def candidate_notes(self, notes: List[Note]) -> List[Note]:
        """按当前视口粗筛候选物件，返回可能出现在画布纵向范围内的物件。

        传入本谱面的 ``sorted_notes()`` 列表时使用组级世界坐标索引；这是渲染与
        命中回退共同使用的路径，支持任意正 / 零 / 负流速而无需回退到全谱。
        其他调用方的局部列表沿用按拍窗口的保守筛选。
        """
        if notes is self.chart.sorted_notes():
            return self.candidate_notes_in_band(
                self.layout.play_top - RENDER_MARGIN_PX,
                self.layout.height + RENDER_MARGIN_PX,
            )
        if not self.ignore_speed_groups:
            for group in self.chart.speed_groups:
                if not group.is_identity:
                    return notes
        heads = self.chart.sorted_head_beats()
        if len(heads) != len(notes):       # 传进来的不是本谱面的排序列表：退回全量
            return notes
        beat_hi = self.y_to_beat(self.layout.play_top - RENDER_MARGIN_PX - CANDIDATE_PAD_PX)
        beat_lo = self.y_to_beat(self.layout.height + RENDER_MARGIN_PX + CANDIDATE_PAD_PX)
        if beat_hi < beat_lo:
            beat_lo, beat_hi = beat_hi, beat_lo
        span = self.chart.max_note_span()
        first = bisect.bisect_left(heads, beat_lo - span)
        last = bisect.bisect_right(heads, beat_hi)
        if first == 0 and last == len(notes):
            return notes
        return notes[first:last]

    def scroll_beats(self, delta: float, snap: bool = True) -> None:
        self.current_beat += float(delta)
        if snap:
            self.current_beat = self.snap_beat(self.current_beat)
        self.sync_lane_count_mode()

    def set_beat(self, beat: float, snap: bool = True) -> None:
        self.current_beat = self.snap_beat(beat) if snap else float(beat)
        self.sync_lane_count_mode()

    # ---------------------------------------------------------- 竖向滚动条
    def scroll_doc_range(self) -> Tuple[float, float]:
        """滚动条代表的“文档范围”（秒）：谱面起点到终点，两端各留一点余量。"""
        timing = self.chart.timing
        low, high = self.chart.beat_bounds()
        low_s = timing.beat_to_seconds(min(0.0, low))
        high_s = timing.beat_to_seconds(max(high, 1.0))
        window_low, window_high = self.beat_range()
        span = max(1e-6, timing.beat_to_seconds(window_high) - timing.beat_to_seconds(window_low))
        pad = max(self.seconds_per_beat(), span * 0.25)
        return low_s - pad, high_s + pad

    def scroll_fractions(self) -> Tuple[float, float]:
        """当前可视时间窗口在滚动条上的位置（0..1），用于设置滑块。

        方向是反的：滚动条顶端 = 曲末、底端 = 曲首（往下拖是往回走）。
        """
        timing = self.chart.timing
        low, high = self.scroll_doc_range()
        span = max(1e-6, high - low)
        window_low = timing.beat_to_seconds(self.y_to_beat(self.layout.play_bottom))
        window_high = window_low + self.visible_seconds()
        first = min(max((window_low - low) / span, 0.0), 1.0)
        last = min(max((window_high - low) / span, first + 0.01), 1.0)
        return 1.0 - last, 1.0 - first

    def window_fraction(self) -> float:
        """可视窗口在文档范围内占多大比例（= 滚动条滑块的长度）。"""
        low, high = self.scroll_doc_range()
        span = max(1e-6, high - low)
        return min(1.0, self.visible_seconds() / span)

    def set_from_fraction(self, fraction: float) -> None:
        """把滑块放到滚动条比例 fraction 处（方向同 scroll_fractions）。

        fraction 是滑块上边缘的位置，而滑块长度等于可视窗口占比，
        所以窗口的“低端”（较早的一侧）在 1 - fraction - 窗口占比 处 ——
        少减这一项，拖动时滑块就会先跳出去一个滑块长度再跟着鼠标走。
        """
        timing = self.chart.timing
        low, high = self.scroll_doc_range()
        position = 1.0 - float(fraction) - self.window_fraction()
        position = min(1.0, max(0.0, position))
        window_low = low + position * (high - low)
        self.set_beat(timing.seconds_to_beat(window_low + self.seconds_below()))

    def visible_seconds(self) -> float:
        """可视窗口一共覆盖多少秒（判定线以上固定为 zoom_seconds）。"""
        return (
            self.layout.play_bottom - self.layout.play_top
        ) / max(1e-6, self.px_per_second())

    def seconds_below(self) -> float:
        """判定线下面那一段可视区对应多少秒。"""
        return (
            self.layout.play_bottom - self.layout.judgment_y
        ) / max(1e-6, self.px_per_second())

    # ------------------------------------------------------------------ 横向
    def norm_to_x(self, value: float) -> float:
        """0..1 的规范化横坐标 → 鼠标平面像素坐标（按真实值映射，不裁剪）。

        鼠标平面的显示范围是 layout.pane_mouse：超出它的部分由渲染层与命中
        测试裁剪（见 ui/geometry.py 的裁剪工具）。把坐标夹到面板边界会让
        物件的边界看起来落在屏幕边上。
        """
        return self.layout.mouse_left + float(value) * self.layout.mouse_width

    def x_to_norm(self, x: float) -> float:
        return (float(x) - self.layout.mouse_left) / max(1e-6, self.layout.mouse_width)

    def snap_norm(self, value: float) -> float:
        """按横向辅助网格吸附（未启用时保持原值）。"""
        divisions = self.settings.horizontal_divisions
        if divisions <= 0:
            return float(value)
        return round(float(value) * divisions) / divisions

    def in_mouse_pane(self, x: float) -> bool:
        """是否位于鼠标平面这块画布区域内（比合法区域更宽，含溢出余量）。"""
        return self.layout.in_mouse_pane(x)

    def in_play_area(self, x: float, y: float) -> bool:
        return (
            self.layout.play_left - 2 <= x <= self.layout.play_right + 2
            and self.layout.pad_top <= y <= self.layout.height
        )

    # ------------------------------------------------------------------ 小组件
    def time_label(self, beat: float) -> str:
        seconds = self.chart.timing.beat_to_seconds(beat)
        minutes = int(seconds // 60)
        rest = seconds - minutes * 60
        return f"{minutes:02d}:{rest:05.2f}"
