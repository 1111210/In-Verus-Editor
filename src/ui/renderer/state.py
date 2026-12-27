"""渲染状态与放置预览的纯数据对象。"""

from __future__ import annotations
from dataclasses import (
    dataclass,
    field,
)
from typing import (
    List,
    Optional,
    Set,
    Tuple,
)
from model.notes import BoundaryCurve
from ..geometry import HitCache


@dataclass
class PendingPreview:
    """放置流程中的预览数据（由交互层填充）。"""

    tool: str = ""
    step: int = 0          # 交互阶段（0 = 还没落下第一个点）
    lane_start: Optional[float] = None
    lane_end: Optional[float] = None
    beat_start: Optional[float] = None
    beat_end: Optional[float] = None
    x_start: Optional[float] = None
    x_end: Optional[float] = None
    left: Optional[BoundaryCurve] = None
    right: Optional[BoundaryCurve] = None
    hint: str = ""
    clipboard: List[dict] = field(default_factory=list)
    clipboard_beat: Optional[float] = None


@dataclass
class RenderState:
    selection: Set[str] = field(default_factory=set)
    pending: PendingPreview = field(default_factory=PendingPreview)
    rubber_band: Optional[Tuple[float, float, float, float]] = None
    hover: Optional[Tuple[float, float]] = None
    playing: bool = False
    message: str = ""
    # 鼠标悬停 / 正在拖动分界线（画粗一点做反馈）
    divider_active: bool = False
    # 上一帧画出来的物件几何（点击 / 框选直接复用，避免重算整张谱面）
    hit_cache: Optional[HitCache] = None
