"""物件级检查：按键重叠、临时轨道、滑键与禁区覆盖。"""

from __future__ import annotations
from typing import (
    Dict,
    List,
    Sequence,
)
import config
from ..chart import Chart
from ..lanes import (
    lane_covers_original,
    lane_span_ui_text,
)
from ..notes import (
    ForbiddenRegion,
    MouseRegion,
    MouseSlide,
)
from .common import (
    REGION_BUCKET_BEATS,
    FORBIDDEN_SAMPLES_PER_BEAT,
    FORBIDDEN_MAX_SAMPLES,
    ISSUE_LANE,
    ISSUE_TEMP_LANE,
    ISSUE_SLIDE,
    ISSUE_FORBIDDEN,
    Issue,
    intervals_conflict,
    ranges_touch_or_overlap,
    intervals_cover,
    region_active_at,
    lane_range_overlap,
    _beat_text,
    _lane_text,
)


def check_lane_notes(chart: Chart) -> List[Issue]:
    """6K 部分：同轨道任意两个按键的时间范围至少间隔 EPS。"""
    issues: List[Issue] = []
    notes = sorted(chart.lane_notes, key=lambda n: (n.beat_start, n.lane_start, n.id))
    for index, a in enumerate(notes):
        for other in notes[index + 1:]:
            # 后面的物件起点只会更晚；间距达到 EPS 后就不可能再冲突
            if other.beat_start > a.beat_end + config.EPS:
                break
            lanes = lane_range_overlap(a, other)
            if lanes is None:
                continue
            if not intervals_conflict(a.beat_start, a.beat_end, other.beat_start, other.beat_end):
                continue
            lo, hi = lanes
            lane_text = f"轨道 {lane_span_ui_text(lo, hi)}"
            issues.append(
                Issue(
                    ISSUE_LANE,
                    f"{a.id}（{_lane_text(a)}，{_beat_text(a)}）与 "
                    f"{other.id}（{_lane_text(other)}，{_beat_text(other)}）"
                    f"在 {lane_text} 上重叠",
                    (a.id, other.id),
                )
            )
    return issues


def check_temporary_lane_notes(chart: Chart) -> List[Issue]:
    """只位于临时轨道上的按键必须落在临时轨道存在（或正在淡入淡出）的时间。

    * 瞬时按键：判定时刻临时轨道完全不出现时报错；
    * 长按：存在时间与完全不存在的时间有正长度交集时报错；
    * 淡入 / 淡出期间不算“完全不出现”，因此不报错。
    """
    issues: List[Issue] = []
    changes = chart.lane_changes
    for note in chart.lane_notes:
        if lane_covers_original(note.lane_start, note.lane_end):
            continue
        if note.is_hold:
            absent = next(
                (
                    segment
                    for segment in changes.segments(note.beat_start, note.beat_end)
                    if segment[2] == config.LANE_CHANGE_STATE_ABSENT
                ),
                None,
            )
            if absent is None:
                continue
            beat = (absent[0] + absent[1]) / 2.0
            issues.append(
                Issue(
                    ISSUE_TEMP_LANE,
                    f"{note.id}（{_lane_text(note)}，{_beat_text(note)}）："
                    f"长按存在时间与临时轨道完全不出现的时间重叠"
                    f"（第 {beat:g} 拍附近）",
                    (note.id,),
                )
            )
            continue
        if changes.state_at(note.beat_start) != config.LANE_CHANGE_STATE_ABSENT:
            continue
        issues.append(
            Issue(
                ISSUE_TEMP_LANE,
                f"{note.id}（{_lane_text(note)}，{_beat_text(note)}）："
                f"临时轨道此时完全不存在",
                (note.id,),
            )
        )
    return issues


def _build_region_buckets(regions: Sequence[MouseRegion]) -> Dict[int, List[MouseRegion]]:
    buckets: Dict[int, List[MouseRegion]] = {}
    for region in regions:
        start = int(region.beat_start // REGION_BUCKET_BEATS)
        end = int(region.beat_end // REGION_BUCKET_BEATS)
        for cell in range(start, end + 1):
            buckets.setdefault(cell, []).append(region)
    return buckets


def check_slides(chart: Chart) -> List[Issue]:
    """滑键：所在时刻要么没有空域，要么与空域相交 / 紧贴。

    空域的开始 / 结束时刻以及距端点不超过 eps 的时间不算“同时存在”，
    滑键落在这些位置时不检查。
    """
    issues: List[Issue] = []
    regions = [
        n for n in chart.mouse_notes
        if isinstance(n, MouseRegion) and not isinstance(n, ForbiddenRegion)
    ]
    slides = [n for n in chart.mouse_notes if isinstance(n, MouseSlide)]
    if not slides or not regions:
        return issues
    buckets = _build_region_buckets(regions)
    for slide in slides:
        cell = int(slide.beat // REGION_BUCKET_BEATS)
        active = [
            region
            for region in buckets.get(cell, ())
            if region_active_at(region, slide.beat)
        ]
        if not active:
            continue
        x_lo, x_hi = slide.x_range()
        hit = False
        for region in active:
            left = region.left_at(slide.beat)
            right = region.right_at(slide.beat)
            if ranges_touch_or_overlap(x_lo, x_hi, min(left, right), max(left, right)):
                hit = True
                break
        if hit:
            continue
        detail = "；".join(
            f"{region.id}（{_beat_text(region)}，横向 "
            f"{min(region.left_at(slide.beat), region.right_at(slide.beat)):g} → "
            f"{max(region.left_at(slide.beat), region.right_at(slide.beat)):g}）"
            for region in active
        )
        issues.append(
            Issue(
                ISSUE_SLIDE,
                f"{slide.id}（{_beat_text(slide)}，横向 {x_lo:g} → {x_hi:g}）："
                f"该时刻存在空域 {detail}，但滑键范围与空域不相交也不紧贴",
                (slide.id, *(region.id for region in active)),
            )
        )
    return issues


def _check_beats(start: float, end: float) -> List[float]:
    """覆盖检查的采样拍：均匀取样，跨度大时限制上限。"""
    start, end = float(start), float(end)
    if end - start <= config.EPS:
        return [start]
    count = int(min(FORBIDDEN_MAX_SAMPLES, max(3, int((end - start) * FORBIDDEN_SAMPLES_PER_BEAT) + 1)))
    return [start + (end - start) * index / (count - 1) for index in range(count)]


def _forbidden_active(
    buckets: Dict[int, List[MouseRegion]], beat: float
) -> List[MouseRegion]:
    """该时刻“生效”的禁区：包含开始 / 结束时刻（端点那一刻也算盖住）。"""
    return [
        zone
        for zone in buckets.get(int(beat // REGION_BUCKET_BEATS), ())
        if zone.beat_start - config.EPS <= beat <= zone.beat_end + config.EPS
    ]


def check_forbidden(chart: Chart) -> List[Issue]:
    """禁区覆盖：滑键与空域在任意时刻都不能被（一个或多个）禁区完全覆盖。

    对空域在其时间跨度内采样（_check_beats），对滑键检查它的判定时刻；
    每一时刻把生效禁区的横向范围取并集，并集完整盖住目标范围才算问题。
    禁区的开始 / 结束时刻计入（那一刻禁区已经生效）。
    """
    issues: List[Issue] = []
    zones = [n for n in chart.mouse_notes if isinstance(n, ForbiddenRegion)]
    if not zones:
        return issues
    targets: List[MouseRegion | MouseSlide] = [
        n for n in chart.mouse_notes
        if isinstance(n, MouseSlide)
        or (isinstance(n, MouseRegion) and not isinstance(n, ForbiddenRegion))
    ]
    if not targets:
        return issues
    buckets = _build_region_buckets(zones)
    for target in targets:
        if isinstance(target, MouseSlide):
            beats = [target.beat]
        else:
            beats = _check_beats(target.beat_start, target.beat_end)
        for beat in beats:
            active = _forbidden_active(buckets, beat)
            if not active:
                continue
            if isinstance(target, MouseSlide):
                lo, hi = target.x_range()
            else:
                lo, hi = target.left_at(beat), target.right_at(beat)
            intervals = [
                (zone.left_at(beat), zone.right_at(beat)) for zone in active
            ]
            if not intervals_cover(lo, hi, intervals):
                continue
            x_lo, x_hi = min(lo, hi), max(lo, hi)
            zone_ids = "、".join(zone.id for zone in active)
            if isinstance(target, MouseSlide):
                message = (
                    f"{target.id}（{_beat_text(target)}，横向 {x_lo:g} → {x_hi:g}）："
                    f"被禁区 {zone_ids} 完全覆盖"
                )
            else:
                message = (
                    f"{target.id}（{_beat_text(target)}）：第 {beat:g} 拍横向 "
                    f"{x_lo:g} → {x_hi:g} 被禁区 {zone_ids} 完全覆盖"
                )
            issues.append(
                Issue(
                    ISSUE_FORBIDDEN,
                    message,
                    (target.id, *(zone.id for zone in active)),
                )
            )
            break
    return issues
