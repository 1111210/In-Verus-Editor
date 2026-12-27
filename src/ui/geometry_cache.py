"""视图几何缓存：组级滚动积分、物件世界坐标索引与区域形状骨架。

物件的屏幕纵坐标始终满足：

    y = y_J - p * (S_g(beat) - S_g(current_beat))

其中 S_g 是流速与每拍秒数的分段积分，p 是当前每秒像素数。S_g(beat) 与当前
播放位置无关，因此按组保存这些世界坐标，再把“纵坐标是否落在可视带内”转换成
世界坐标区间查询，就能让正流速、零流速、负流速和多次折返使用同一套 O(log n)
候选筛选，而不必每帧为屏外物件计算形状。

区域边界在相邻速度 / BPM 断点之间，x 是进度曲线、S_g 是拍的线性函数，因此
按区域缓存断点骨架后，每帧只需按可视世界区间取出相关分段、采样并平移到屏幕。
"""

from __future__ import annotations

import bisect
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from model.chart import Chart
from model.notes import LaneNote, MouseRegion, MouseSlide, Note, sort_key
from model.speed import SpeedGroup


class ScrollMap:
    """速度组的分段积分 S_g(b) = ∫_0^b v(t) · spb(t) dt。

    group 为 None 或恒速组时直接使用 TimingMap 的拍↔秒换算；BPM 列表或
    流速列表变更后由上层新建本对象，不在内部监听模型变化。
    """

    __slots__ = ("_timing", "_group", "_identity", "_starts", "_values")

    def __init__(self, timing, group: Optional[SpeedGroup] = None) -> None:
        self._timing = timing
        self._group = group
        self._identity = group is None or group.is_identity
        starts = {0.0}
        for segment in timing.segments:
            if segment.start_beat > 0.0:
                starts.add(float(segment.start_beat))
        if group is not None:
            for segment in group.segments:
                if segment.start_beat > 0.0:
                    starts.add(float(segment.start_beat))
        self._starts = tuple(sorted(starts))
        if self._identity:
            self._values: Tuple[float, ...] = ()
            return
        assert group is not None
        values = [0.0]
        total = 0.0
        previous = 0.0
        for start in self._starts[1:]:
            total += (
                (start - previous)
                * group.multiplier_at(previous)
                * timing.seconds_per_beat(previous)
            )
            values.append(total)
            previous = start
        self._values = tuple(values)

    def value_at(self, beat: float) -> float:
        """返回世界坐标 S_g(beat)，单位为滚动秒。"""
        beat = float(beat)
        if self._identity:
            return self._timing.beat_to_seconds(beat)
        assert self._group is not None
        if beat < 0.0:
            first_speed = float(self._group.segments[0].multiplier)
            first_bpm = float(self._timing.segments[0].bpm)
            return beat * first_speed * 60.0 / first_bpm
        index = bisect.bisect_right(self._starts, beat + 1e-12) - 1
        if index < 0:
            index = 0
        start = self._starts[index]
        return self._values[index] + (
            (beat - start)
            * self._group.multiplier_at(start)
            * self._timing.seconds_per_beat(start)
        )

    def starts_between(self, start_beat: float, end_beat: float) -> Sequence[float]:
        """(start_beat, end_beat) 内（不含端点）的速度与 BPM 段起点。"""
        if end_beat <= start_beat:
            return ()
        first = bisect.bisect_right(self._starts, float(start_beat))
        last = bisect.bisect_left(self._starts, float(end_beat))
        if last <= first:
            return ()
        return self._starts[first:last]


class _IntervalIndex:
    """按世界坐标区间查询物件；用前缀最大上界剪掉不可能相交的更早条目。"""

    __slots__ = ("_notes", "_lows", "_highs", "_prefix_high")

    def __init__(self, entries: Iterable[Tuple[Note, float, float]]) -> None:
        ordered = sorted(
            entries,
            key=lambda item: (item[1], item[2], sort_key(item[0])),
        )
        self._notes = tuple(item[0] for item in ordered)
        self._lows = tuple(float(item[1]) for item in ordered)
        self._highs = tuple(float(item[2]) for item in ordered)
        prefix: List[float] = []
        current = float("-inf")
        for high in self._highs:
            if high > current:
                current = high
            prefix.append(current)
        self._prefix_high = tuple(prefix)

    def query(self, low: float, high: float) -> List[Note]:
        end = bisect.bisect_right(self._lows, high)
        found: List[Note] = []
        index = end - 1
        while index >= 0 and self._prefix_high[index] >= low:
            if self._highs[index] >= low:
                found.append(self._notes[index])
            index -= 1
        return found


class _PieceIndex:
    """区域骨架中按世界坐标区间查询分段下标。"""

    __slots__ = ("_ids", "_lows", "_highs", "_prefix_high")

    def __init__(self, lows: Sequence[float], highs: Sequence[float]) -> None:
        count = len(lows)
        order = sorted(range(count), key=lambda index: (lows[index], highs[index]))
        self._ids = tuple(order)
        self._lows = tuple(float(lows[index]) for index in order)
        self._highs = tuple(float(highs[index]) for index in order)
        prefix: List[float] = []
        current = float("-inf")
        for high in self._highs:
            if high > current:
                current = high
            prefix.append(current)
        self._prefix_high = tuple(prefix)

    def query(self, low: float, high: float) -> List[int]:
        end = bisect.bisect_right(self._lows, high)
        found: List[int] = []
        position = end - 1
        while position >= 0 and self._prefix_high[position] >= low:
            if self._highs[position] >= low:
                found.append(self._ids[position])
            position -= 1
        found.sort()
        return found


class RegionSkeleton:
    """空域 / 禁区在区域断点上的世界坐标、边界值与世界分段索引。"""

    __slots__ = (
        "scroll",
        "start",
        "end",
        "span",
        "beats",
        "worlds",
        "progresses",
        "world_low",
        "world_high",
        "_pieces",
    )

    def __init__(self, note: MouseRegion, scroll: ScrollMap) -> None:
        self.scroll = scroll
        self.start = float(note.beat_start)
        self.end = float(note.beat_end)
        self.span = self.end - self.start
        if abs(self.span) < 1e-12:
            beat = self.start
            self.beats = (beat,)
            self.worlds = (scroll.value_at(beat),)
            self.progresses = (0.0,)
            self.world_low = self.worlds[0]
            self.world_high = self.worlds[0]
            self._pieces: Optional[_PieceIndex] = None
            return
        low_beat, high_beat = (
            (self.start, self.end) if self.start <= self.end else (self.end, self.start)
        )
        cuts = [low_beat]
        cuts.extend(scroll.starts_between(low_beat, high_beat))
        cuts.append(high_beat)
        self.beats = tuple(cuts)
        self.worlds = tuple(scroll.value_at(beat) for beat in cuts)
        self.progresses = tuple((beat - self.start) / self.span for beat in cuts)
        piece_lows: List[float] = []
        piece_highs: List[float] = []
        for index in range(len(self.worlds) - 1):
            first, second = self.worlds[index], self.worlds[index + 1]
            piece_lows.append(min(first, second))
            piece_highs.append(max(first, second))
        self._pieces = _PieceIndex(piece_lows, piece_highs) if piece_lows else None
        self.world_low = min(self.worlds)
        self.world_high = max(self.worlds)

    def sample(
        self,
        samples: int,
        *,
        current_world: float,
        judgment_y: float,
        px_per_second: float,
        visible_y_low: float,
        visible_y_high: float,
    ) -> Iterable[Tuple[float, float, float]]:
        """按当前视野采样骨架，产出 (beat, progress, y)（拍升序）。

        屏外分段只保留连续段的两端；相交分段按可见像素高度细分，细分总预算为
        samples。计算量只与相交分段和产出点数有关，与区域总段数无关。
        """
        beats = self.beats
        worlds = self.worlds
        progresses = self.progresses
        speed = max(1e-6, float(px_per_second))
        origin = float(current_world)
        judgment_y = float(judgment_y)
        count = len(beats)
        if count <= 1:
            yield (beats[0], progresses[0], judgment_y - (worlds[0] - origin) * speed)
            return

        world_low = origin + (judgment_y - float(visible_y_high)) / speed
        world_high = origin + (judgment_y - float(visible_y_low)) / speed
        visible = (
            self._pieces.query(world_low, world_high)
            if self._pieces is not None
            else []
        )
        if not visible:
            # 连续折线若没有任何分段与可视带相交，整条折线都在同一侧；
            # 保留首尾顶点，与旧采样在屏外仅保留连续段两端的结果一致。
            yield (beats[0], progresses[0], judgment_y - (worlds[0] - origin) * speed)
            last = count - 1
            if last > 0:
                yield (
                    beats[last],
                    progresses[last],
                    judgment_y - (worlds[last] - origin) * speed,
                )
            return

        emitted: List[Tuple[float, float, float]] = []

        def push_vertex(index: int) -> None:
            beat = beats[index]
            if emitted and abs(emitted[-1][0] - beat) < 1e-9:
                return
            emitted.append(
                (beat, progresses[index], judgment_y - (worlds[index] - origin) * speed)
            )

        budget = max(2, int(samples))
        pieces = count - 1
        position = 0
        visible_at = 0
        visible_count = len(visible)
        while visible_at < visible_count:
            first = visible[visible_at]
            last = first
            following = visible_at + 1
            while following < visible_count and visible[following] == last + 1:
                last = visible[following]
                following += 1

            # 前一段连续屏外区间（或区域头部）只保留起止两个顶点。
            if first > position:
                push_vertex(position)
                push_vertex(first)

            for piece in range(first, last + 1):
                push_vertex(piece)
                y_first = judgment_y - (worlds[piece] - origin) * speed
                y_second = judgment_y - (worlds[piece + 1] - origin) * speed
                piece_low = min(y_first, y_second)
                piece_high = max(y_first, y_second)
                visible_px = min(piece_high, float(visible_y_high)) - max(
                    piece_low, float(visible_y_low)
                )
                steps = min(budget, max(1, int(visible_px / 18.0) + 1))
                for step in range(1, steps):
                    ratio = step / steps
                    beat = beats[piece] + (beats[piece + 1] - beats[piece]) * ratio
                    y = y_first + (y_second - y_first) * ratio
                    emitted.append((beat, (beat - self.start) / self.span, y))
                budget -= max(0, steps - 1)
                push_vertex(piece + 1)

            position = last + 1
            visible_at = following

        if position < pieces:
            push_vertex(position)
            push_vertex(count - 1)
        yield from emitted


class _GroupBucket:
    __slots__ = ("scroll", "lanes", "slides", "regions")

    def __init__(
        self,
        scroll: ScrollMap,
        lanes: List[Tuple[Note, float, float]],
        slides: List[Tuple[Note, float, float]],
        regions: List[Tuple[Note, float, float]],
    ) -> None:
        self.scroll = scroll
        self.lanes = _IntervalIndex(lanes)
        self.slides = _IntervalIndex(slides)
        self.regions = _IntervalIndex(regions)


class ViewGeometryCache:
    """一张谱面在一种“忽略速度组”模式下的世界坐标索引与区域骨架缓存。

    缓存的生命周期由 ``ViewState`` 按谱面 / 时序 / 速度组版本管理；本类只在构建
    时读取模型，不修改谱面，也不依赖 Qt。
    """

    def __init__(self, chart: Chart, ignore_speed_groups: bool = False) -> None:
        self.chart = chart
        self.ignore_speed_groups = bool(ignore_speed_groups)
        self._identity_scroll = ScrollMap(chart.timing)
        self._scroll_by_group: Dict[int, ScrollMap] = {}
        self._buckets: Optional[Dict[Optional[int], _GroupBucket]] = None
        self._region_skeletons: Dict[str, RegionSkeleton] = {}

    # ------------------------------------------------------------- 世界积分
    def _display_group(self, note: Note) -> Optional[SpeedGroup]:
        if self.ignore_speed_groups:
            return None
        return self.chart.group_by_id(note.group)

    def scroll_for_group(self, group: Optional[SpeedGroup]) -> ScrollMap:
        """返回速度组对应的滚动积分；None 表示忽略速度组的显示模式。"""
        if group is None:
            return self._identity_scroll
        identity = id(group)
        scroll = self._scroll_by_group.get(identity)
        if scroll is None:
            scroll = ScrollMap(self.chart.timing, group)
            self._scroll_by_group[identity] = scroll
        return scroll

    def _group_key(self, group: Optional[SpeedGroup]) -> Optional[int]:
        if group is None:
            return None
        return int(group.id)

    # ------------------------------------------------------------- 索引构建
    def _ensure_built(self) -> None:
        if self._buckets is not None:
            return
        raw: Dict[
            Optional[int],
            Tuple[
                ScrollMap,
                List[Tuple[Note, float, float]],
                List[Tuple[Note, float, float]],
                List[Tuple[Note, float, float]],
            ],
        ] = {}
        for note in self.chart.all_notes():
            group = self._display_group(note)
            key = self._group_key(group)
            bucket = raw.get(key)
            if bucket is None:
                scroll = self.scroll_for_group(group)
                bucket = (scroll, [], [], [])
                raw[key] = bucket
            scroll, lanes, slides, regions = bucket
            if isinstance(note, LaneNote):
                head = scroll.value_at(note.beat_start)
                tail = scroll.value_at(note.beat_end) if note.is_hold else head
                lanes.append((note, min(head, tail), max(head, tail)))
            elif isinstance(note, MouseSlide):
                world = scroll.value_at(note.beat)
                slides.append((note, world, world))
            elif isinstance(note, MouseRegion):
                skeleton = RegionSkeleton(note, scroll)
                self._region_skeletons[note.id] = skeleton
                regions.append((note, skeleton.world_low, skeleton.world_high))
        buckets: Dict[Optional[int], _GroupBucket] = {}
        for key, (scroll, lanes, slides, regions) in raw.items():
            buckets[key] = _GroupBucket(scroll, lanes, slides, regions)
        self._buckets = buckets

    def region_skeleton(self, note: MouseRegion) -> RegionSkeleton:
        """返回区域的断点骨架；预览幽灵等非当前谱面实例按需临时构建。"""
        self._ensure_built()
        if self.chart.find(note.id) is note:
            skeleton = self._region_skeletons.get(note.id)
            if skeleton is not None:
                return skeleton
            scroll = self.scroll_for_group(self._display_group(note))
            skeleton = RegionSkeleton(note, scroll)
            self._region_skeletons[note.id] = skeleton
            return skeleton
        return RegionSkeleton(note, self.scroll_for_group(self._display_group(note)))

    # ------------------------------------------------------------- 候选查询
    def query(
        self,
        y_min: float,
        y_max: float,
        *,
        current_beat: float,
        px_per_second: float,
        judgment_y: float,
    ) -> List[Note]:
        """返回屏幕纵坐标范围 [y_min, y_max] 内可能可见的物件（拍顺序）。"""
        self._ensure_built()
        assert self._buckets is not None
        speed = max(1e-6, float(px_per_second))
        low_y = float(y_min)
        high_y = float(y_max)
        beat = float(current_beat)
        found: List[Note] = []
        for bucket in self._buckets.values():
            offset = float(judgment_y) + speed * bucket.scroll.value_at(beat)
            world_low = (offset - high_y) / speed
            world_high = (offset - low_y) / speed
            found.extend(bucket.lanes.query(world_low, world_high))
            found.extend(bucket.slides.query(world_low, world_high))
            found.extend(bucket.regions.query(world_low, world_high))
        found.sort(key=sort_key)
        return found
