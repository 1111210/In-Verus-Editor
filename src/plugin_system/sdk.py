"""传给插件处理函数的谱面对象：保持普通字典访问，并提供几何查询方法。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Tuple, Union

import config
from model.notes import NOTE_FORBIDDEN, NOTE_REGION


class PluginChart(dict):
    """插件看到的 ``chart``：一份可自由读取的独立快照，不连接宿主模型。"""

    def region_range(
        self, region: Union[Mapping[str, Any], str], beat: float
    ) -> Tuple[float, float]:
        """返回空域或禁区在指定拍点的横向范围 ``(左侧, 右侧)``。

        ``region`` 可以是快照里的物件字典，也可以是物件 id。超出空域存在时间
        的拍点按谱面模型的规则夹到首尾边界；拍点必须是有限数值。
        """

        if isinstance(region, str):
            found = next(
                (
                    note
                    for section in ("selected", "unselected")
                    for note in self.get(section, [])
                    if note.get("id") == region
                ),
                None,
            )
            if found is None:
                raise KeyError(f"找不到物件：{region}")
            region = found
        if not isinstance(region, Mapping) or region.get("kind") not in (
            NOTE_REGION,
            NOTE_FORBIDDEN,
        ):
            raise ValueError("region_range 只接受空域或禁区。")
        if isinstance(beat, bool) or not isinstance(beat, (int, float)):
            raise ValueError("拍点必须是有限数值。")
        beat_value = float(beat)
        if not math.isfinite(beat_value):
            raise ValueError("拍点必须是有限数值。")
        start = float(region["beat_start"])
        end = float(region["beat_end"])
        span = end - start
        if span <= 1e-12:
            progress = 0.0
        else:
            progress = min(1.0, max(0.0, (beat_value - start) / span))

        def at(curve: Mapping[str, Any]) -> float:
            left = float(curve["start"])
            right = float(curve["end"])
            amount = config.ease_value(
                str(curve.get("ease", config.EASE_LINEAR)), progress
            )
            return left + (right - left) * amount

        first = at(region["left"])
        second = at(region["right"])
        return (round(min(first, second), 12), round(max(first, second), 12))
