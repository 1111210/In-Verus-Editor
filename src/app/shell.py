"""主窗口界面构建、状态同步、画布事件与窗口状态。"""

from __future__ import annotations
from PySide6.QtCore import (
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QScrollBar,
    QSizePolicy,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)
import config
from model.lanes import (
    is_temporary_lane,
    lane_ui_number,
)
from model.notes import (
    NOTE_FORBIDDEN,
    NOTE_LANE,
    NOTE_REGION,
    NOTE_SLIDE,
)
from shortcuts import normalize_shortcut
from ui.toolbar import Toolbar


class ShellMixin:
    """主窗口界面构建、状态同步、画布事件与窗口状态。"""

    def _build_ui(self, width: int, height: int) -> None:
        self.setWindowTitle(f"{config.APP_TITLE} {config.VERSION}")
        self.setMinimumSize(640, 480)
        self.resize(width, height)

        self.toolbar = Toolbar(self, self.theme)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_label = QLabel("", self)
        self.info_label = QLabel("", self)
        self.info_label.setProperty("dim", True)
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.status_bar.addWidget(self.status_label, 1)
        self.status_bar.addPermanentWidget(self.info_label)

        central = QWidget(self)
        central.setObjectName("canvasHost")
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        self.body = QWidget(central)
        body_layout = QHBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.split_host = QWidget(self.body)
        host_layout = QHBoxLayout(self.split_host)
        host_layout.setContentsMargins(14, 0, 14, 0)
        host_layout.setSpacing(0)
        self.left_view.setMinimumWidth(int(config.SPLIT_MIN_PANE_PX))
        self.right_view.setMinimumWidth(int(config.SPLIT_MIN_PANE_PX))
        self.splitter.setParent(self.split_host)
        host_layout.addWidget(self.splitter)
        host_layout.addWidget(self.overlay_view)

        self.vscroll = QScrollBar(Qt.Orientation.Vertical, self.body)
        self.vscroll.setObjectName("vscroll")
        self.vscroll.setRange(0, 1000)
        self.vscroll.setPageStep(100)
        self.vscroll.setSingleStep(10)
        body_layout.addWidget(self.split_host, 1)
        body_layout.addWidget(self.vscroll)
        central_layout.addWidget(self.body, 1)
        self.setCentralWidget(central)


    def _bind_ui(self) -> None:
        for view in (self.left_view, self.right_view, self.overlay_view):
            view.pressed.connect(self._on_canvas_press)
            view.double_clicked.connect(self._on_canvas_double_click)
            view.moved.connect(self._on_canvas_motion)
            view.dragged.connect(self._on_canvas_drag)
            view.released.connect(self._on_canvas_release)
            view.wheel_scrolled.connect(self._on_canvas_wheel)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        self.vscroll.valueChanged.connect(self._on_scrollbar_changed)
        self.split_host.installEventFilter(self)
        self._split_persist_timer = QTimer(self)
        self._split_persist_timer.setSingleShot(True)
        self._split_persist_timer.timeout.connect(self._persist_split)
        self._split_persist_timer.setInterval(160)


    def _apply_overlay_widgets(self) -> None:
        """按当前视图模式切换可见画布：普通视图用分割器，叠加视图用单画布。"""
        overlay = bool(self.view.layout.overlay)
        self.splitter.setVisible(not overlay)
        self.overlay_view.setVisible(overlay)


    def _sync_canvas_layout(self) -> None:
        if self._syncing_splitter or not hasattr(self, "split_host"):
            return
        width = self.split_host.width()
        height = self.split_host.height()
        if width < 80 or height < 80:
            return
        self.view.resize(width, height)
        layout = self.view.layout
        if layout.overlay:
            self._refresh_scene_rects()
            return
        width6 = max(1, int(round(layout.pane_6k[1] - layout.pane_6k[0])))
        widthm = max(1, int(round(layout.pane_mouse[1] - layout.pane_mouse[0])))
        self._syncing_splitter = True
        try:
            self.splitter.setSizes([width6, widthm])
        finally:
            self._syncing_splitter = False
        self._refresh_scene_rects()


    def _refresh_scene_rects(self) -> None:
        layout = self.view.layout
        if layout.overlay:
            self.overlay_scene.set_scene_rect(
                QRectF(
                    float(layout.play_left),
                    0.0,
                    float(layout.play_width),
                    float(layout.height),
                )
            )
            self._last_render_key = None
            return
        width6 = max(1.0, layout.pane_6k[1] - layout.pane_6k[0])
        widthm = max(1.0, layout.pane_mouse[1] - layout.pane_mouse[0])
        self.left_scene.set_scene_rect(
            QRectF(layout.pane_6k[0], 0.0, width6, layout.height)
        )
        self.right_scene.set_scene_rect(
            QRectF(layout.pane_mouse[0], 0.0, widthm, layout.height)
        )
        self._last_render_key = None


    def _on_splitter_moved(self, pos: int, index: int) -> None:
        if self._syncing_splitter:
            return
        sizes = self.splitter.sizes()
        total = sizes[0] + sizes[1]
        if total <= 0:
            return
        width = self.split_host.width()
        height = self.split_host.height()
        self.view.resize(width, height)
        self.view.set_split_ratio(sizes[0] / float(total), persist=False)
        self._pending_split_ratio = self.view.layout.split_ratio
        self._refresh_scene_rects()
        self._split_dirty = True
        self._split_persist_timer.start()
        ratio = self.view.layout.split_ratio
        self.status(f"分栏宽度：6K {ratio * 100:.0f}% / 鼠标 {(1 - ratio) * 100:.0f}%")


    def _persist_split(self) -> None:
        if not self._split_dirty:
            return
        self._split_dirty = False
        if self._pending_split_ratio is not None:
            self.editor_settings.split_ratio = self._pending_split_ratio
            self._pending_split_ratio = None
        self._maybe_save_settings()


    def focus_canvas(self) -> None:
        if not hasattr(self, "left_view"):
            return
        target = (
            self.overlay_view
            if getattr(self.view.layout, "overlay", False)
            else self.left_view
        )
        target.setFocus(Qt.FocusReason.OtherFocusReason)


    def shortcut_text(self, action_id: str) -> str:
        if hasattr(self, "toolbar") and action_id in self.toolbar.actions_by_id:
            return self.toolbar.shortcut_text(action_id)
        return normalize_shortcut(self.editor_settings.shortcuts.get(action_id, ""))


    def _sync_ui(self) -> None:
        if not hasattr(self, "toolbar"):
            return
        self.toolbar.sync()
        counts = self.document.chart.note_counts()
        mode_info = ""
        if self.view.layout.overlay:
            mode_info = (
                "　|　叠加视图 · 焦点 "
                + config.FOCUS_LABELS.get(
                    self.view.focus_layer, self.view.focus_layer
                )
            )
        test_info = ""
        if self.chart_test.is_active:
            active_rate = self.chart_test.active_rate
            rate_text = f" · {active_rate:.2f}×" if active_rate is not None else ""
            test_info = f"　|　测试：{self.chart_test.state_label}{rate_text}"
        info = (
            f"倍速 {config.format_rate(self.audio.rate)}"
            f"　|　物件：6K {counts[NOTE_LANE]} · 区域 {counts[NOTE_REGION]}"
            f" · 滑键 {counts[NOTE_SLIDE]} · 禁区 {counts[NOTE_FORBIDDEN]}"
            f"　|　判定线：第 {self.view.current_beat:.3f} 拍"
            f"　|　{self.controller.selection_summary()}"
            + mode_info
            + test_info
        )
        if info != self._last_info:
            self.info_label.setText(info)
            self._last_info = info
        self._sync_scrollbar()
        title = f"{self.document.title} — {config.APP_TITLE}"
        if title != self._last_title:
            self.setWindowTitle(title)
            self._last_title = title


    def status(self, text: str) -> None:
        if hasattr(self, "status_label") and self.status_label.text() != text:
            self.status_label.setText(text)


    def _hover_status(self, x: float, y: float) -> None:
        if y >= self.view.layout.play_bottom:
            beat = self.view.y_to_beat(y)
            self.status(
                f"画布下方空白 · 第 {beat:.3f} 拍 · {self.view.time_label(beat)}"
            )
            return
        layout = self.view.layout
        beat = self.view.y_to_beat(y)
        lane = layout.lane_at(x)
        position = layout.lane_position_at(x) if lane is not None else None
        if lane is not None and position is not None:
            if layout.nine_key and is_temporary_lane(position):
                state = self.document.chart.lane_changes.state_at(beat)
                state_text = config.LANE_CHANGE_STATE_LABELS.get(state, state)
                where = (
                    f"9K 轨道 {lane + 1} · 临时轨道 {lane_ui_number(position):g}"
                    f" · {state_text}"
                )
            else:
                where = f"{'9K' if layout.nine_key else '6K'} 轨道 {lane + 1}"
        elif layout.overlay and layout.in_6k_pane(x):
            where = "6K 轨道间隙"
        elif layout.in_mouse_pane(x):
            where = f"鼠标平面 · 横向 {self.view.x_to_norm(x):+.3f}"
        else:
            where = "区域外"
        self.status(
            f"光标：{where} · 第 {beat:.3f} 拍（吸附 {self.view.snap_beat(beat):g}）"
            f" · {self.view.time_label(beat)}"
        )


    def _on_canvas_press(self, x: float, y: float, ctrl: bool, shift: bool) -> None:
        self.controller.on_press(x, y, ctrl, shift)


    def _on_canvas_double_click(self, x: float, y: float, ctrl: bool, shift: bool) -> None:
        self._on_canvas_press(x, y, ctrl, shift)


    def _on_canvas_motion(self, x: float, y: float) -> None:
        self.controller.on_motion(x, y)
        self._hover_status(x, y)
        self._sync_overlay_cursor()


    def _on_canvas_drag(self, x: float, y: float) -> None:
        self.controller.on_motion(x, y)
        self._sync_overlay_cursor()


    def _sync_overlay_cursor(self) -> None:
        """叠加视图的选择工具悬停在可拖动边界上时显示水平调整光标。"""
        if not hasattr(self, "overlay_view"):
            return
        if self.view.layout.overlay and self.render_state.divider_active:
            self.overlay_view.setCursor(Qt.CursorShape.SplitHCursor)
        else:
            self.overlay_view.unsetCursor()


    def _on_canvas_release(self, x: float, y: float, ctrl: bool) -> None:
        self.controller.on_release(x, y, ctrl)


    def _on_canvas_wheel(self, notches: float, ctrl: bool, shift: bool) -> None:
        settings = self.editor_settings
        if (ctrl and settings.invert_wheel_zoom) or (
            not ctrl and settings.invert_wheel_scroll
        ):
            notches = -notches
        self.controller.on_wheel(float(notches), ctrl, shift)


    def _on_escape(self) -> None:
        if self.controller.has_pending():
            self.controller.cancel_pending()
            self.status("已取消当前操作")


    def _sync_scrollbar(self, force: bool = False) -> None:
        first, last = self.view.scroll_fractions()
        key = (round(first, 4), round(last, 4))
        if not force and key == self._scroll_key:
            return
        self._scroll_key = key
        window = max(0.001, min(1.0, last - first))
        page = max(1, int(round(window * 1000)))
        maximum = max(0, 1000 - page)
        value = int(round(first * maximum))
        self._syncing_scrollbar = True
        try:
            self.vscroll.setRange(0, maximum)
            self.vscroll.setPageStep(page)
            self.vscroll.setSingleStep(max(1, page // 10))
            if not self.vscroll.isSliderDown():
                self.vscroll.setValue(value)
        finally:
            self._syncing_scrollbar = False


    def _on_scrollbar_changed(self, value: int) -> None:
        if self._syncing_scrollbar:
            return
        self.stop_playback()
        maximum = max(1, self.vscroll.maximum())
        fraction = float(value) / maximum
        self.view.set_from_fraction(fraction)
        self.status(f"时间轴：第 {self.view.current_beat:.3f} 拍")


    def toggle_fullscreen(self) -> None:
        self.set_fullscreen(not self.fullscreen)
        if self.fullscreen:
            self.maximized = False
        self.status("已进入全屏" if self.fullscreen else "已退出全屏")


    def set_fullscreen(self, enabled: bool) -> None:
        self.fullscreen = bool(enabled)
        if self.fullscreen:
            self.showFullScreen()
        elif self.maximized:
            self.showMaximized()
        else:
            self.showNormal()


    def maximize_window(self) -> bool:
        self.maximized = True
        self.fullscreen = False
        self.showMaximized()
        return True


    def restore_window(self) -> None:
        self.maximized = False
        self.fullscreen = False
        self.showNormal()


    def toggle_maximize(self) -> None:
        if self.fullscreen:
            self.set_fullscreen(False)
        if self.isMaximized() or self.maximized:
            self.restore_window()
            self.status("窗口已还原")
        else:
            self.maximize_window()
            self.status("窗口已最大化")
