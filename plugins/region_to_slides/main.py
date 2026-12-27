"""空域转滑键：在编辑器时间网格位于空域内的刻度上生成范围一致的滑键。"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Tuple


_TOLERANCE = 1e-7
_ZERO_WIDTH_SLIDE_WIDTH = 0.001


def _sample_beats(region: Mapping[str, Any], division: int) -> List[float]:
    """取空域时间范围内、编辑器全局时间网格上的刻度（绝对拍 k/division）。"""

    start = float(region["beat_start"])
    end = float(region["beat_end"])
    first = math.ceil(start * division - _TOLERANCE)
    last = math.floor(end * division + _TOLERANCE)
    beats = []
    for index in range(first, last + 1):
        beat = index / division
        if beat < start - _TOLERANCE or beat > end + _TOLERANCE:
            continue
        beats.append(round(beat, 9))
    return beats


def _owner_priority(region: Mapping[str, Any]) -> Tuple[float, float, str]:
    return (
        float(region["beat_start"]),
        float(region["beat_end"]),
        str(region["id"]),
    )


def _moves_right(chart, region: Mapping[str, Any]) -> bool:
    """空域中心在结束时不比开始时靠左，就按从左向右处理。"""

    start = float(region["beat_start"])
    end = float(region["beat_end"])
    left_start, right_start = chart.region_range(region, start)
    left_end, right_end = chart.region_range(region, end)
    return (left_end + right_end) - (left_start + right_start) >= -1e-12


def convert_regions_to_slides(chart, direction: str) -> Dict[str, Any]:
    division = int(chart["grid_division"])
    regions = [
        note for note in chart.get("selected", []) if note.get("kind") == "region"
    ]
    if not regions:
        return {}

    owners: Dict[float, Mapping[str, Any]] = {}
    converted_regions: List[Mapping[str, Any]] = []
    for region in regions:
        beats = _sample_beats(region, division)
        if not beats:
            continue
        converted_regions.append(region)
        for beat in beats:
            previous = owners.get(beat)
            if previous is None or _owner_priority(region) > _owner_priority(previous):
                owners[beat] = region
    if not converted_regions:
        return {}

    slides: List[Dict[str, Any]] = []
    automatic: Dict[str, bool] = {}
    for index, beat in enumerate(sorted(owners)):
        region = owners[beat]
        x_left, x_right = chart.region_range(region, beat)
        if direction == "auto":
            region_id = str(region["id"])
            if region_id not in automatic:
                automatic[region_id] = _moves_right(chart, region)
            left_to_right = automatic[region_id]
        else:
            starts_right = direction == "right"
            left_to_right = (not starts_right) if index % 2 == 0 else starts_right
        if x_right == x_left:
            if left_to_right:
                x_start = x_left
                x_end = x_left + _ZERO_WIDTH_SLIDE_WIDTH
            else:
                x_start = x_right
                x_end = x_right - _ZERO_WIDTH_SLIDE_WIDTH
        else:
            x_start = x_left if left_to_right else x_right
            x_end = x_right if left_to_right else x_left
        slides.append(
            {
                "kind": "slide",
                "group": int(region["group"]),
                "beat": float(beat),
                "x_start": float(x_start),
                "x_end": float(x_end),
            }
        )
    return {
        "remove": [str(region["id"]) for region in converted_regions],
        "add": slides,
    }
