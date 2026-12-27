"""工具控制器核心、鼠标分发、分割线拖动与公共门面。"""

from __future__ import annotations
from typing import (
    Callable,
    Dict,
    Optional,
    Tuple,
)
import config
from model.document import Document
from ..geometry import notes_in_box
from ..renderer import RenderState
from ..view import ViewState
from .ghost import GhostMixin
from .placement import PlacementMixin
from .selection import RegionEditor, SelectionMixin


class ToolControllerCore:
    def __init__(
        self,
        document: Document,
        view: ViewState,
        state: RenderState,
        region_editor: RegionEditor,
        status: Callable[[str], None],
    ) -> None:
        self.document = document
        self.view = view
        self.state = state
        self.region_editor = region_editor
        self.status = status
        self.tool = config.TOOL_SELECT
        self.state.pending.hint = self._tool_hint()
        self.paste_mode = False
        self.hover: Optional[Tuple[float, float]] = None
        self._press: Optional[Tuple[float, float]] = None
        self._rubber_origin: Optional[Tuple[float, float]] = None
        self._rubber_ctrl = False
        # 拖动选中物件：按下时记录原始数据，移动时按原始数据 + 偏移实时重建
        self._drag: Optional[Dict[str, object]] = None
        # 叠加视图拖动 6K 边界：两侧按中心对称变化，不产生谱面撤销记录
        self._divider_drag: Optional[Dict[str, object]] = None
        # 未完成操作的“已提交”阶段：0 = 只有悬停预览，1 = 等待第二次点击
        self._stage = 0
        self._first_lane: Optional[float] = None
        self._first_beat: Optional[float] = None
        self._first_x: Optional[float] = None
        # 空域放置：结束时间与四条边界数值（未点击的为 None）
        self._region_end_beat: Optional[float] = None
        self._region_left_start: Optional[float] = None
        self._region_left_end: Optional[float] = None
        self._region_right_start: Optional[float] = None
        self._region_right_end: Optional[float] = None


    def set_tool(self, tool: str) -> None:
        if tool not in config.TOOL_ORDER:
            return
        if tool != self.tool:
            self.cancel_pending()
        self.tool = tool
        self.state.pending.hint = self._tool_hint()
        self.refresh_divider_state()
        self.status(f"当前工具：{config.TOOL_LABELS[tool]}")


    def _tool_hint(self) -> str:
        return config.TOOL_HINTS.get(self.tool, config.TOOL_HINTS[config.TOOL_SELECT])


    def cancel_pending(self) -> None:
        """放弃未完成的操作（切换工具 / Esc）。"""
        pending = self.state.pending
        pending.tool = ""
        pending.step = 0
        pending.lane_start = None
        pending.lane_end = None
        pending.beat_start = None
        pending.beat_end = None
        pending.x_start = None
        pending.x_end = None
        pending.left = None
        pending.right = None
        pending.hint = self._tool_hint()
        pending.clipboard = []
        pending.clipboard_beat = None
        self._stage = 0
        self._first_lane = None
        self._first_beat = None
        self._first_x = None
        self._region_end_beat = None
        self._region_left_start = None
        self._region_left_end = None
        self._region_right_start = None
        self._region_right_end = None
        self.paste_mode = False
        self._rubber_origin = None
        self.state.rubber_band = None
        self._divider_drag = None
        self.state.divider_active = False


    def has_pending(self) -> bool:
        return self._stage > 0 or self.paste_mode


    def on_press(self, x: float, y: float, ctrl: bool, shift: bool) -> None:
        self._press = (x, y)
        # 点击也算一次“光标位置已知”：这样不移动鼠标时的预览也有基准点
        self.hover = (x, y)
        layout = self.view.layout
        if y >= layout.play_bottom:
            hold_pending = (
                self.tool == config.TOOL_LANE_HOLD and self._stage == 1
            )
            if hold_pending and not self.paste_mode:
                self._place_lane_hold(x, y)
            return
        if self.paste_mode:
            self._do_paste(x, y)
            return
        tool = self.tool
        if tool == config.TOOL_SELECT:
            self._press_select(x, y, ctrl)
        elif tool == config.TOOL_LANE_TAP:
            self._place_lane_tap(x, y)
        elif tool == config.TOOL_LANE_MULTI:
            self._place_lane_multi(x, y)
        elif tool == config.TOOL_LANE_HOLD:
            self._place_lane_hold(x, y)
        elif tool == config.TOOL_MOUSE_REGION:
            self._place_region(x, y)
        elif tool == config.TOOL_MOUSE_FORBIDDEN:
            self._place_region(x, y)
        elif tool == config.TOOL_MOUSE_SLIDE:
            self._place_slide(x, y)


    def on_motion(self, x: float, y: float) -> None:
        self.hover = (x, y)
        self.state.hover = (x, y)
        if self._divider_drag is not None:
            self._drag_divider(x)
            return
        self._update_ghost(x, y)
        if self._drag is None and self._rubber_origin is None:
            self._update_divider_hover(x, y)
        else:
            self.state.divider_active = False
        if self._drag is not None:
            self._drag_move(x, y)
            return
        if self._rubber_origin is not None:
            ox, oy = self._rubber_origin
            self.state.rubber_band = (ox, oy, x, y)


    def on_release(self, x: float, y: float, ctrl: bool) -> None:
        if self._divider_drag is not None:
            self._finish_divider_drag()
            self._press = None
            return
        if self._drag is not None:
            before = self._drag["before"]
            self._drag = None
            after = [
                self.document.chart.find(str(item["id"])).to_dict()
                for item in before  # type: ignore[union-attr]
                if self.document.chart.find(str(item["id"])) is not None
            ]
            if after and after != before:
                self.document.commit(
                    self.document._notes_record(
                        "拖动物件", before, after, self.document.selection, self.document.selection  # type: ignore[arg-type]
                    )
                )
                self.status(f"已拖动 {len(after)} 个物件")
            self._press = None
            return
        if self.tool == config.TOOL_SELECT and self._rubber_origin is not None:
            ox, oy = self._rubber_origin
            width = abs(x - ox)
            height = abs(y - oy)
            self._rubber_origin = None
            self.state.rubber_band = None
            if width > 4 or height > 4:
                found = notes_in_box(
                    self.document.chart,
                    self.view,
                    ox,
                    oy,
                    x,
                    y,
                    cache=self.state.hit_cache,
                )
                if self.view.layout.overlay:
                    found = [n for n in found if self.view.note_selectable(n)]
                ids = [n.id for n in found]
                if ctrl or self._rubber_ctrl:
                    self.document.xor_selection(ids)
                else:
                    self.document.select_only(ids)
                self.status(f"区域选择：{len(ids)} 个物件（当前共 {len(self.document.selection)} 个）")
        self._press = None


    def on_wheel(self, notches: float, ctrl: bool, shift: bool) -> None:
        if ctrl:
            self.view.zoom_by(config.ZOOM_STEP ** (-notches))
            self.status(f"缩放：可视 {self.view.zoom_seconds:.3g} 秒 ≈ {self.view.visible_beats():.2f} 拍")
            return
        # 滚轮一格 = 时间网格一格（1 / grid_division 拍）；Shift 加快到 1 拍。
        # scroll_beats 默认 snap=True，即使有零碎滚动量也会落回网格，避免判定线偏离刻度。
        per_notch = config.SCROLL_WHEEL_FAST_BEATS if shift else self.view.grid_step()
        self.view.scroll_beats(-notches * per_notch, snap=config.SCROLL_WHEEL_SNAP)
        unit = f"{config.SCROLL_WHEEL_FAST_BEATS:g} 拍" if shift else (
            f"1/{self.view.grid_division} 拍"
        )
        self.status(
            f"判定线：第 {self.view.current_beat:.3f} 拍（每次滚轮 = {unit}）"
            f" · {self.view.time_label(self.view.current_beat)}"
        )


    def _divider_side_at(self, x: float, y: float) -> Optional[str]:
        """该点落在叠加视图哪一侧的 6K 边界抓取范围内。"""
        layout = self.view.layout
        if not layout.overlay:
            return None
        if y < layout.play_top or y > layout.play_bottom:
            return None
        for side, edge in layout.divider_sides():
            if abs(float(x) - edge) <= config.DIVIDER_GRAB_PX:
                return side
        return None


    def divider_draggable(self) -> bool:
        """叠加视图的选择工具下可拖动边界，不受焦点图层限制。

        边界绘制在 6K 图层内，命中判定则先于所有物件。
        """
        return self.view.layout.overlay and self.tool == config.TOOL_SELECT


    def _update_divider_hover(self, x: float, y: float) -> None:
        if self._divider_drag is not None:
            self.state.divider_active = True
            return
        self.state.divider_active = bool(
            self.divider_draggable() and self._divider_side_at(x, y) is not None
        )


    def refresh_divider_state(self) -> None:
        """焦点 / 视图 / 工具切换后按最后的光标位置刷新分割线悬停态。"""
        if self._divider_drag is not None:
            self.state.divider_active = True
            return
        if self.hover is None:
            self.state.divider_active = False
            return
        self._update_divider_hover(self.hover[0], self.hover[1])


    def _begin_divider_drag(self, side: str) -> None:
        self._divider_drag = {
            "side": side,
            "start_ratio": float(self.view.layout.split_ratio),
        }
        self.state.divider_active = True
        self._rubber_origin = None
        self.state.rubber_band = None
        self.status("拖动 6K 边界")


    def _drag_divider(self, x: float) -> None:
        ratio = self.view.layout.ratio_from_boundary(x)
        self.view.set_split_ratio(ratio, persist=False)
        self.status(f"6K 宽度 {ratio * 100:.0f}% · 中心对称")


    def _finish_divider_drag(self) -> None:
        self._divider_drag = None
        self.view.set_split_ratio(self.view.layout.split_ratio, persist=True)
        ratio = self.view.layout.split_ratio
        self.state.divider_active = False
        if self.hover is not None:
            self._update_divider_hover(self.hover[0], self.hover[1])
        self.status(f"6K 宽度 {ratio * 100:.0f}%")


    def _lane_at(self, x: float) -> Optional[float]:
        return self.view.layout.lane_position_at(x)


    def _in_play(self, x: float, y: float) -> bool:
        return self.view.in_play_area(x, y)


    def _region_label(self) -> str:
        return "禁区" if self.tool == config.TOOL_MOUSE_FORBIDDEN else "空域"


    def _norm_x(self, x: float) -> Optional[float]:
        """鼠标平面像素横坐标 -> 归一化位置。

        * 启用横向辅助网格时：吸附到最近的网格线，并夹进 0..1 合法区域内；
        * 未启用时：保留鼠标的真实位置 —— 即使超出合法区域（出界）也照常放置。
        * 只有当点击落在鼠标平面区域之外（例如点在 6K 区域里）才返回 None。
        """
        if not self.view.in_mouse_pane(x):
            return None
        value = self.view.x_to_norm(x)
        if self.view.settings.horizontal_divisions > 0:
            value = self.view.snap_norm(value)
            value = min(1.0, max(0.0, value))
        return float(value)


    def _slide_x(self, x: float) -> Optional[float]:
        return self._norm_x(x)


    def selection_summary(self) -> str:
        count = len(self.document.selection)
        if count == 0:
            return "未选择物件"
        if count == 1:
            note = self.document.single_selected()
            return f"已选择 {note.id}" if note else f"已选择 {count} 个物件"
        return f"已选择 {count} 个物件"


class ToolController(
    SelectionMixin,
    PlacementMixin,
    GhostMixin,
    ToolControllerCore,
):
    """工具控制器门面；具体工具逻辑位于同包各 Mixin 中。"""
