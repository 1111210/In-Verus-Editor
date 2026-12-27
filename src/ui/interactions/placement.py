"""轨道与鼠标平面的放置、完成逻辑。"""

from __future__ import annotations
import config
from model.lanes import (
    lane_span_ui_text,
    lane_ui_text,
)
from model.notes import (
    BoundaryCurve,
    ForbiddenRegion,
    LaneNote,
    MouseRegion,
    MouseSlide,
)


class PlacementMixin:
    def _place_lane_tap(self, x: float, y: float) -> None:
        if not self._in_play(x, y):
            self.status("请在游玩区域内点击放置物件")
            return
        lane = self._lane_at(x)
        if lane is None:
            self.status("请在 6K 轨道内点击")
            return
        beat = self.view.snap_beat(self.view.y_to_beat(y))
        note = LaneNote(self.document.chart.new_note_id("L"), lane, lane, beat, beat)
        self.document.add_note(note, "放置单轨按键")
        self.status(f"已放置单轨按键 {note.id}：轨道 {lane_ui_text(lane)}，第 {beat:g} 拍")


    def _place_lane_multi(self, x: float, y: float) -> None:
        if not self._in_play(x, y):
            self.status("请在游玩区域内点击放置物件")
            return
        lane = self._lane_at(x)
        if lane is None:
            self.status("请在 6K 轨道内点击")
            return
        if self._stage == 0:
            self._stage = 1
            self._first_lane = lane
            self._first_beat = self.view.snap_beat(self.view.y_to_beat(y))
            hint = "多轨按键：请点击结束轨道，同一轨道为单轨按键"
            self._set_hint(hint)
            self.status(hint)
            return
        start_lane = self._first_lane if self._first_lane is not None else lane
        beat = self._first_beat or 0.0
        low = min(start_lane, lane)
        high = max(start_lane, lane)
        note = LaneNote(
            self.document.chart.new_note_id("L"),
            low,
            high,
            beat,
            beat,
        )
        if low == high:
            self.document.add_note(note, "放置单轨按键")
            self.status(
                f"已放置单轨按键 {note.id}：轨道 {lane_ui_text(lane)}，第 {beat:g} 拍"
            )
        else:
            self.document.add_note(note, "放置多轨按键")
            self.status(
                f"已放置多轨按键 {note.id}："
                f"轨道 {lane_span_ui_text(note.lane_start, note.lane_end)}，第 {beat:g} 拍"
            )
        self.cancel_pending()


    def _place_lane_hold(self, x: float, y: float) -> None:
        if self._stage == 0:
            if not self._in_play(x, y):
                self.status("请在游玩区域内点击长按起点")
                return
            lane = self._lane_at(x)
            if lane is None:
                self.status("请在 6K 轨道内点击长按起点")
                return
            self._stage = 1
            self._first_lane = lane
            self._first_beat = self.view.snap_beat(self.view.y_to_beat(y))
            hint = "长按：请点击结束轨道与结束时刻"
            self._set_hint(hint)
            self.status(hint)
            return
        # 结束轨道与结束时刻：任意位置点击都接受（点到鼠标区域时轨道保持不变）
        end = self.view.snap_beat(self.view.y_to_beat(y))
        start = self._first_beat or 0.0
        if end <= start:
            end = start + self.view.grid_step()
        start_lane = self._first_lane if self._first_lane is not None else 0
        end_lane = start_lane
        # 第二次点击的横坐标决定结束轨道（不在 6K 区域内则沿用起始轨道）
        lane = self._lane_at(x)
        if lane is not None:
            end_lane = lane
        note = LaneNote(
            self.document.chart.new_note_id("L"),
            min(start_lane, end_lane),
            max(start_lane, end_lane),
            start,
            end,
        )
        self.document.add_note(note, "放置长按")
        self.status(
            f"已放置长按 {note.id}："
            f"轨道 {lane_span_ui_text(note.lane_start, note.lane_end)}，"
            f"第 {start:g} → {end:g} 拍"
        )
        self.cancel_pending()


    def _place_region(self, x: float, y: float) -> None:
        """放置空域 / 禁区：先定开始/结束时间，再依次点左边界首尾、右边界首尾，最后选线型。"""
        label = self._region_label()
        if self._stage <= 1:
            if not self._in_play(x, y):
                self.status("请在游玩区域内点击")
                return
            beat = self.view.snap_beat(self.view.y_to_beat(y))
            if self._stage == 0:
                self._stage = 1
                self._first_beat = beat
                # 结束时间还没选：保持为空，让预览跟着光标走（否则预览高度为 0，看不见）
                self._region_end_beat = None
                self._set_hint(f"{label}：请点击结束时间")
            else:
                start = self._first_beat if self._first_beat is not None else beat
                end = beat if beat > start else start + self.view.grid_step()
                self._region_end_beat = end
                self._stage = 2
                self._set_hint(
                    f"{label}：请点击左边界起点位置"
                )
            self.status(self.state.pending.hint)
            return

        value = self._norm_x(x)
        if value is None:
            self.status(f"{label}边界请点击鼠标平面区域")
            return
        if self._stage == 2:
            self._region_left_start = value
            self._set_hint(f"{label}：请点击左边界终点位置")
        elif self._stage == 3:
            self._region_left_end = value
            self._set_hint(f"{label}：请点击右边界起点位置")
        elif self._stage == 4:
            self._region_right_start = value
            self._set_hint(f"{label}：请点击右边界终点位置，之后选择线型")
        elif self._stage == 5:
            self._region_right_end = value
            self._set_hint(f"{label}：选择两条边界的线型")
            self._finish_region()
            return
        self._stage += 1
        self.status(self.state.pending.hint)


    def _finish_region(self) -> None:
        label = self._region_label()
        start = self._first_beat if self._first_beat is not None else 0.0
        end = self._region_end_beat if self._region_end_beat is not None else start
        left = (
            self._region_left_start
            if self._region_left_start is not None
            else config.REGION_PENDING_LEFT_DEFAULT,
            self._region_left_end
            if self._region_left_end is not None
            else config.REGION_PENDING_LEFT_DEFAULT,
        )
        right = (
            self._region_right_start
            if self._region_right_start is not None
            else config.REGION_PENDING_RIGHT_DEFAULT,
            self._region_right_end
            if self._region_right_end is not None
            else config.REGION_PENDING_RIGHT_DEFAULT,
        )
        data = self.region_editor(start, end, left, right)
        self.cancel_pending()
        if not data:
            self.status(f"已取消{label}")
            return
        note_class = (
            ForbiddenRegion if self.tool == config.TOOL_MOUSE_FORBIDDEN else MouseRegion
        )
        note = note_class(
            self.document.chart.new_note_id("M"),
            float(data.get("beat_start", start)),
            float(data.get("beat_end", end)),
            BoundaryCurve.from_dict(data.get("left")),
            BoundaryCurve.from_dict(data.get("right")),
            group=int(data.get("group", config.DEFAULT_GROUP_ID)),
        )
        self.document.add_note(note, f"放置{label}")
        self.status(f"已放置{label} {note.id}：第 {note.beat_start:g} → {note.beat_end:g} 拍")


    def _place_slide(self, x: float, y: float) -> None:
        if not self._in_play(x, y):
            self.status("请在游玩区域内点击")
            return
        if self._stage == 0:
            value = self._slide_x(x)
            if value is None:
                self.status("滑键请点击鼠标平面区域")
                return
            self._stage = 1
            self._first_beat = self.view.snap_beat(self.view.y_to_beat(y))
            self._first_x = value
            hint = "滑键：请点击第二次确定滑动方向与终点"
            self._set_hint(hint)
            self.status(hint)
            return
        x_end_value = self._slide_x(x)
        if x_end_value is None:
            self.status("滑键请点击鼠标平面区域")
            return
        x_start = self._first_x if self._first_x is not None else x_end_value
        x_end = x_end_value
        step = 1.0 / self.view.settings.horizontal_divisions if (
            self.view.settings.horizontal_divisions > 0
        ) else config.MIN_SLIDE_SPAN
        if abs(x_end - x_start) < 1e-9:
            # 吸附后落在同一格：用未吸附的点击位置判断方向，再按方向补一个最小跨度，
            # 这样“第二次点在左边就是向左滑”，不会一律变成向右。
            raw = self.view.x_to_norm(x)
            direction = -1.0 if raw < x_start else 1.0
            x_end = x_start + direction * max(step, config.MIN_SLIDE_SPAN)
        note = MouseSlide(
            self.document.chart.new_note_id("M"),
            self._first_beat or 0.0,
            x_start,
            x_end,
        )
        self.document.add_note(note, "放置鼠标滑键")
        direction = "右" if note.direction > 0 else "左"
        self.status(f"已放置滑键 {note.id}：第 {note.beat:g} 拍，向{direction}滑动")
        self.cancel_pending()
