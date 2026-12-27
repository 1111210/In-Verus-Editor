"""选择、拖动与整体平移工具。"""

from __future__ import annotations
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Optional,
    Tuple,
)
import config
from model.lanes import (
    is_temporary_lane,
    lane_display_span,
    lane_from_display_index,
)
from model.notes import (
    LaneNote,
    MouseRegion,
    MouseSlide,
    Note,
)
from ..geometry import notes_at


RegionEditor = Callable[[float, float, Tuple[float, float], Tuple[float, float]], Optional[Dict]]


def _display_lane_to_position(old_lane: float, display: float, nine_key: bool) -> float:
    """把显示轨道下标映射回谱面轨道编号。

    6K 模式下临时轨道折叠到左侧原始轨道；拖动时保留“这条轨道原本是临时轨道”
    这一信息：如果目标显示轨道也有临时轨道（第 2 / 3 / 4 条显示轨道），
    临时轨道就落在对应的 1.5 / 2.5 / 3.5 上，否则落到原始轨道。
    """
    if nine_key:
        return lane_from_display_index(display, True)
    index = int(display)
    if is_temporary_lane(old_lane) and index in (1, 2, 3):
        return float(index) + 0.5
    return float(index)


class SelectionMixin:
    def _press_select(self, x: float, y: float, ctrl: bool) -> None:
        if self.view.layout.overlay and self.divider_draggable():
            # 分割线绘制在 6K 图层内；命中判定位于最上层，不受焦点限制，
            # 即使下方有可选择的物件也先响应边界拖动。
            side = self._divider_side_at(x, y)
            if side is not None:
                self._begin_divider_drag(side)
                return
        hits = notes_at(
            self.document.chart, self.view, x, y, cache=self.state.hit_cache
        )
        hits = [n for n in hits if self.view.note_selectable(n)]
        if hits:
            if self.view.layout.overlay:
                # 叠加视图：点选同时命中两个图层的全部物件（受焦点图层限制）。
                ids = [n.id for n in hits]
                if ctrl:
                    self.document.xor_selection(ids)
                    self.status(
                        f"切换选择：{len(ids)} 个物件"
                        f"（当前 {len(self.document.selection)} 个）"
                    )
                elif any(note_id not in self.document.selection for note_id in ids):
                    self.document.select_only(ids)
                    if len(ids) == 1:
                        self.status(f"已选择 {ids[0]}")
                    else:
                        self.status(f"已选择 {len(ids)} 个物件")
            else:
                note = hits[0]
                if ctrl:
                    self.document.xor_selection([note.id])
                    self.status(f"切换选择：{note.id}（当前 {len(self.document.selection)} 个）")
                elif note.id not in self.document.selection:
                    self.document.select_only([note.id])
                    self.status(f"已选择 {note.id}")
            # 选中的物件可以直接拖动（时间 / 轨道 / 横向位置）
            selected = self.document.selected_notes()
            if selected:
                self._drag = {
                    "origin": (x, y),
                    "before": [n.to_dict() for n in selected],
                    "start_beat": self.view.y_to_beat(y),
                    "moved": False,
                }
            return
        if not ctrl:
            self.document.clear_selection()
        self._rubber_origin = (x, y)
        self._rubber_ctrl = ctrl
        self.state.rubber_band = (x, y, x, y)


    def _drag_move(self, x: float, y: float) -> None:
        """把选中的物件按“原始数据 + 偏移”实时重建（松手时才写一条撤销记录）。"""
        from model.notes import note_from_dict

        drag = self._drag
        if drag is None:
            return
        origin_x, origin_y = drag["origin"]  # type: ignore[misc]
        beats = self.view.snap_beat(self.view.y_to_beat(y)) - self.view.snap_beat(
            float(drag["start_beat"])  # type: ignore[arg-type]
        )
        lane_delta = 0
        lane_now = self.view.layout.lane_at(x)
        lane_was = self.view.layout.lane_at(origin_x)
        if lane_now is not None and lane_was is not None:
            lane_delta = lane_now - lane_was
        # 横向位移用鼠标光标的真实位移；吸附则在每个物件自己的“锚点”上做：
        # 滑键按起点、空域 / 禁区按起点（beat_start 处）左右边界的中点。
        # 这样即使物件是在另一套横向网格下创建的，拖动后锚点也一定落在当前网格线上，
        # 而且不会改变物件自身的长度 / 宽度。
        raw_delta = self.view.x_to_norm(x) - self.view.x_to_norm(origin_x)
        grid_on = self.view.settings.horizontal_divisions > 0
        if beats == 0.0 and lane_delta == 0 and abs(raw_delta) < 1e-9:
            return
        rebuilt: List[Dict[str, Any]] = []
        reported = raw_delta
        for item in drag["before"]:  # type: ignore[union-attr]
            note = note_from_dict(dict(item))
            x_delta = raw_delta
            anchor = self._anchor_x(note)
            if grid_on and anchor is not None:
                x_delta = self.view.snap_norm(anchor + raw_delta) - anchor
                reported = x_delta
            self._shift_note(
                note, beats, lane_delta, x_delta, self.view.layout.nine_key
            )
            rebuilt.append(note.to_dict())
        self.document._apply_notes_state([str(i["id"]) for i in drag["before"]], rebuilt)  # type: ignore[arg-type]
        drag["moved"] = True
        self.status(
            f"拖动中：{beats:+g} 拍"
            + (f" · 轨道 {lane_delta:+d}" if lane_delta else "")
            + (f" · 横向 {reported:+.3f}" if abs(reported) > 1e-9 else "")
        )


    @staticmethod
    def _anchor_x(note: Note) -> Optional[float]:
        """拖动的“对齐锚点”：滑键 = 起点；空域 / 禁区 = 起点处左右边界的中点。"""
        if isinstance(note, MouseSlide):
            return float(note.x_start)
        if isinstance(note, MouseRegion):
            return (float(note.left.start) + float(note.right.start)) / 2.0
        return None


    @staticmethod
    def _shift_note(
        note: Note, beats: float, lane_delta: int, x_delta: float, nine_key: bool = False
    ) -> None:
        """按偏移移动一个物件（时间 / 轨道 / 横向位置三类按类型处理）。

        lane_delta 以当前显示的轨道为单位；6K 模式折叠临时轨道，9K 模式包含
        临时轨道。轨道的实际编号由 _display_lane_to_position 还原。
        """
        note.shift(beats)
        if isinstance(note, LaneNote):
            if lane_delta:
                lane_count = (
                    config.NINE_KEY_LANE_COUNT if nine_key else config.LANE_COUNT
                )
                low, high = lane_display_span(
                    note.lane_start, note.lane_end, nine_key
                )
                span = high - low
                new_low = min(
                    max(0, low + lane_delta), lane_count - 1 - span
                )
                new_high = new_low + span
                start = _display_lane_to_position(note.lane_start, new_low, nine_key)
                end = _display_lane_to_position(note.lane_end, new_high, nine_key)
                if start > end:
                    start, end = end, start
                note.lane_start = start
                note.lane_end = end
            return
        if isinstance(note, MouseRegion):
            for curve in (note.left, note.right):
                curve.start = min(1.0, max(0.0, curve.start + x_delta))
                curve.end = min(1.0, max(0.0, curve.end + x_delta))
            return
        if isinstance(note, MouseSlide):
            note.x_start = min(1.0, max(0.0, note.x_start + x_delta))
            note.x_end = min(1.0, max(0.0, note.x_end + x_delta))
