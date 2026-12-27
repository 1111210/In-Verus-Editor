"""自动检查组件的公共常量、问题模型与区间辅助函数。"""

from __future__ import annotations
from dataclasses import dataclass
from typing import (
    List,
    Sequence,
    Tuple,
)
import config
from ..lanes import lane_span_ui_text
from ..notes import (
    LaneNote,
    MouseRegion,
    MouseSlide,
    Note,
)


REGION_BUCKET_BEATS = 4.0   # 空域按 4 拍分桶，避免大谱面上滑键检查退化成 O(n·m)


FORBIDDEN_SAMPLES_PER_BEAT = 4.0


FORBIDDEN_MAX_SAMPLES = 400


ISSUE_LANE = "lane_overlap"


ISSUE_TEMP_LANE = "temp_lane_absent"


ISSUE_SLIDE = "slide_region"


ISSUE_FORBIDDEN = "forbidden_cover"


ISSUE_METADATA = "metadata_invalid"


ISSUE_BPM = "bpm_invalid"


ISSUE_SPEED_GROUP = "speed_group_invalid"


ISSUE_LANE_CHANGE = "lane_change_invalid"


ISSUE_AUDIO = "audio_unavailable"


@dataclass
class Issue:
    """一条检查结果。"""

    kind: str
    message: str
    note_ids: Tuple[str, ...]

    def __str__(self) -> str:  # pragma: no cover - 便于调试
        return self.message


def intervals_conflict(a0: float, a1: float, b0: float, b1: float, eps: float = config.EPS) -> bool:
    """两个时刻区间是否冲突：重叠或间距小于 eps 都算冲突。

    两个区间至少间隔 eps 才允许；端点正好相接（间距为 0）也算冲突。
    """
    a_low, a_high = min(a0, a1), max(a0, a1)
    b_low, b_high = min(b0, b1), max(b0, b1)
    if min(a_high, b_high) >= max(a_low, b_low):
        return True
    # 拍号按 9 位小数序列化；用同一精度比较，避免恰好 eps 的间距被浮点误差判小
    gap = round(max(a_low, b_low) - min(a_high, b_high), 9)
    return gap < eps


def ranges_touch_or_overlap(lo1: float, hi1: float, lo2: float, hi2: float,
                            eps: float = 1e-6) -> bool:
    """两个横向范围是否相交或紧贴。"""
    return not (hi1 < lo2 - eps or hi2 < lo1 - eps)


def intervals_cover(
    lo: float, hi: float, intervals: Sequence[Tuple[float, float]], eps: float = 1e-6
) -> bool:
    """[lo, hi] 是否被若干区间（取并集）完全覆盖。"""
    if hi < lo:
        lo, hi = hi, lo
    merged: List[Tuple[float, float]] = []
    for raw_lo, raw_hi in sorted(intervals):
        start, end = min(raw_lo, raw_hi), max(raw_lo, raw_hi)
        if merged and start <= merged[-1][1] + eps:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return any(start <= lo + eps and hi <= end + eps for start, end in merged)


def region_active_at(region: MouseRegion, beat: float, eps: float = config.EPS) -> bool:
    """beat 处空域是否“同时存在”。

    空域的开始 / 结束时刻以及距端点不超过 eps 的时间都不算同时存在：
    滑键正好落在这些位置时不参与这条检查；只有落在空域内部，才要求横向
    范围相交 / 紧贴。
    """
    return region.beat_start + eps < beat < region.beat_end - eps


def lane_range_overlap(a: LaneNote, b: LaneNote) -> Tuple[float, float] | None:
    lo = max(a.lane_start, b.lane_start)
    hi = min(a.lane_end, b.lane_end)
    return (lo, hi) if lo <= hi else None


def _beat_text(note: Note) -> str:
    if isinstance(note, MouseSlide):
        return f"第 {note.beat:g} 拍"
    if abs(note.tail_beat - note.head_beat) <= config.EPS:
        return f"第 {note.head_beat:g} 拍"
    return f"第 {note.head_beat:g} → {note.tail_beat:g} 拍"


def _lane_text(note: LaneNote) -> str:
    return f"轨道 {lane_span_ui_text(note.lane_start, note.lane_end)}"
