"""渲染图层常量与 Renderer 公共核心。"""

from __future__ import annotations
from typing import (
    List,
    Optional,
    Tuple,
)
from model.chart import Chart
from model.notes import (
    LAYER_MAX,
    Note,
    layer_rank,
)
from ..geometry import (
    HitCache,
    hit_signature,
    note_in_time,
)
from .skin import NoteSkin
from ..scene import Scene
from ..theme import Theme
from ..view import ViewState
from .state import RenderState


HGRID_LAYER = 2


LANE_NOTES_LAYER = 4


MOUSE_BASE_LAYER = 5


REGION_FILL_LAYER = 8


REGION_EDGE_LAYER = 9


REGION_SELECT_LAYER = 10


FORBIDDEN_FILL_LAYER = 11


FORBIDDEN_EDGE_LAYER = 12


FORBIDDEN_SELECT_LAYER = 13


SLIDE_LAYER = 14


JUDGE_LAYER = 3


PREVIEW_PENDING_LAYER = 16


PREVIEW_RUBBER_LAYER = 17


HUD_LAYER = 18


HGRID_MIN_STEP_PX = 8.0


HGRID_LABEL_MIN_PX = 44.0


OVERLAY_SLIDE_TRIANGLE_WIDTH = 9.0


OVERLAY_SLIDE_TRIANGLE_HEIGHT = 11.0


OVERLAY_SLIDE_TRIANGLE_START_OFFSET = 30.0


OVERLAY_SLIDE_TRIANGLE_SPACING = 60.0


LAYER_PLACED = "placed"


LAYER_PREVIEW = "preview"



class RendererCore:
    def __init__(self, scene: Scene, theme: Theme, skin: NoteSkin | None = None) -> None:
        self.scene = scene
        self.theme = theme
        self.skin = skin or NoteSkin()
        self._hit_entries: List[Tuple[Note, Tuple[float, float, float, float], Optional[List]]] = []


    @staticmethod
    def begin_hit_cache(view: ViewState, state: RenderState) -> None:
        """在左右画布开始绘制放置层前清空并标记本帧的命中缓存。"""
        cache = state.hit_cache
        if cache is None:
            cache = HitCache()
            state.hit_cache = cache
        cache.entries.clear()
        cache.signature = hit_signature(view)


    def _bind_hit_entries(self, state: RenderState) -> None:
        cache = state.hit_cache
        if cache is None:
            cache = HitCache()
            state.hit_cache = cache
        self._hit_entries = cache.entries


    def _visible_buckets(
        self, chart: Chart, view: ViewState
    ) -> Tuple[List[List[Note]], float, float]:
        """按图层分桶，只接收世界坐标索引筛出的视口候选物件。"""
        margin = 80.0
        y_min = view.layout.play_top - margin
        y_max = view.layout.height + margin
        show_past = bool(view.settings.show_past_notes)
        current_beat = view.current_beat
        buckets: List[List[Note]] = [[] for _ in range(LAYER_MAX + 1)]
        for note in view.candidate_notes_in_band(y_min, y_max):
            if not show_past and not note_in_time(note, current_beat, False):
                continue
            buckets[layer_rank(note)].append(note)
        return buckets, y_min, y_max
