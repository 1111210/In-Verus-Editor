"""粘贴幽灵与放置预览更新。"""

from __future__ import annotations
import config
from model.notes import BoundaryCurve


class GhostMixin:
    def begin_paste(self) -> None:
        if not self.document.clipboard:
            self.status("剪贴板为空：先用 Ctrl+C 复制物件")
            return
        self.paste_mode = True
        self._stage = 0
        self.state.pending.tool = ""
        self.state.pending.clipboard = list(self.document.clipboard)
        self.state.pending.clipboard_beat = self.view.snap_beat(self.view.current_beat)
        self.state.pending.hint = "粘贴：请点击目标开始时间"
        self.status(self.state.pending.hint)


    def _do_paste(self, x: float, y: float) -> None:
        beat = self.view.snap_beat(self.view.y_to_beat(y))
        created = self.document.paste_clipboard(beat)
        self.cancel_pending()
        self.status(f"已粘贴 {len(created)} 个物件，起始时间第 {beat:g} 拍")


    def _set_hint(self, text: str) -> None:
        self.state.pending.hint = text


    def refresh_preview(self) -> None:
        """按最后一次光标位置重算预览（主循环每帧调用）。

        点击会记录光标位置；每帧重算使提示与边界在阶段推进后立即更新，
        不依赖鼠标再次移动。
        """
        if self.hover is None:
            return
        self._update_ghost(self.hover[0], self.hover[1])


    def _update_ghost(self, x: float, y: float) -> None:
        pending = self.state.pending
        pending.step = self._stage
        if self.paste_mode:
            pending.clipboard_beat = self.view.snap_beat(self.view.y_to_beat(y))
            return
        tool = self.tool
        in_play = self._in_play(x, y)
        lane = self._lane_at(x) if in_play else None
        beat = self.view.snap_beat(self.view.y_to_beat(y))
        pending.tool = tool
        if tool == config.TOOL_LANE_TAP:
            if lane is None:
                pending.tool = ""
                pending.hint = self._tool_hint()
                return
            pending.lane_start = lane
            pending.lane_end = lane
            pending.beat_start = beat
            pending.beat_end = beat
            pending.hint = self._tool_hint()
        elif tool == config.TOOL_LANE_MULTI:
            if self._stage == 0:
                if lane is None:
                    pending.tool = ""
                    pending.hint = self._tool_hint()
                    return
                pending.lane_start = lane
                pending.lane_end = lane
                pending.beat_start = beat
                pending.beat_end = beat
                pending.hint = self._tool_hint()
            else:
                pending.lane_start = self._first_lane
                pending.beat_start = self._first_beat
                pending.beat_end = self._first_beat
                pending.lane_end = lane if lane is not None else pending.lane_start
                pending.hint = "多轨按键：请点击结束轨道，同一轨道为单轨按键"
        elif tool == config.TOOL_LANE_HOLD:
            if self._stage == 0:
                if lane is None:
                    pending.tool = ""
                    pending.hint = self._tool_hint()
                    return
                pending.lane_start = lane
                pending.lane_end = lane
                pending.beat_start = beat
                pending.beat_end = beat
                pending.hint = self._tool_hint()
            else:
                pending.lane_start = self._first_lane
                pending.beat_start = self._first_beat
                pending.beat_end = beat
                pending.lane_end = lane if lane is not None else self._first_lane
                pending.hint = "长按：请点击结束轨道与结束时间"
        elif tool in (config.TOOL_MOUSE_REGION, config.TOOL_MOUSE_FORBIDDEN):
            label = self._region_label()
            stage_hints = {
                1: f"{label}：点击结束时间",
                2: f"{label}：点击左边界起点",
                3: f"{label}：点击左边界终点",
                4: f"{label}：点击右边界起点",
                5: f"{label}：点击右边界终点，之后选择线型",
            }
            if not in_play:
                pending.tool = ""
                pending.hint = stage_hints.get(self._stage, self._tool_hint())
                return
            default_left = config.REGION_PENDING_LEFT_DEFAULT
            default_right = config.REGION_PENDING_RIGHT_DEFAULT
            if self._stage == 0:
                pending.beat_start = beat
                pending.beat_end = beat + self.view.grid_step()
                pending.left = BoundaryCurve(default_left, default_left)
                pending.right = BoundaryCurve(default_right, default_right)
                pending.hint = f"{label}：点击开始时间"
                return
            pending.beat_start = self._first_beat
            if self._stage == 1 or self._region_end_beat is None:
                # 正在选结束时间：结束拍跟随光标预览（至少一个网格格）
                end = max(beat, (self._first_beat or 0.0) + self.view.grid_step())
            else:
                end = self._region_end_beat
            pending.beat_end = end
            cursor = self._norm_x(x)
            left_start = self._region_left_start
            left_end = self._region_left_end
            right_start = self._region_right_start
            right_end = self._region_right_end
            # 尚未放置的点按默认值显示（左边界 0 / 右边界 1），正在等待的那个点跟随光标
            if self._stage == 2 and cursor is not None:
                left_start = cursor
            elif self._stage == 3 and cursor is not None:
                left_end = cursor
            elif self._stage == 4 and cursor is not None:
                right_start = cursor
            elif self._stage == 5 and cursor is not None:
                right_end = cursor
            pending.left = BoundaryCurve(
                left_start if left_start is not None else default_left,
                left_end if left_end is not None else default_left,
            )
            pending.right = BoundaryCurve(
                right_start if right_start is not None else default_right,
                right_end if right_end is not None else default_right,
            )
            pending.hint = stage_hints.get(self._stage, self._tool_hint())
        elif tool == config.TOOL_MOUSE_SLIDE:
            if not in_play:
                pending.tool = ""
                pending.hint = self._tool_hint()
                return
            cursor = self._slide_x(x)
            if cursor is None:
                pending.tool = ""
                pending.hint = "滑键请点击鼠标平面区域"
                return
            if self._stage == 0:
                pending.beat_start = beat
                pending.x_start = cursor
                pending.x_end = pending.x_start
                pending.hint = self._tool_hint()
            else:
                pending.beat_start = self._first_beat
                pending.x_start = self._first_x
                pending.x_end = cursor
                pending.hint = "滑键：请点击终点与滑动方向"
        else:
            pending.tool = ""
            pending.hint = self._tool_hint()
