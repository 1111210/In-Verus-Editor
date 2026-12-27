"""编辑器主窗口装配层；命令与控制器按职责位于同包模块。"""

from __future__ import annotations
import sys
import time
from typing import (
    Optional,
    Tuple,
)
from PySide6.QtCore import (
    QEvent,
    Qt,
    QTimer,
)
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
)
import config
from audio import (
    audio_backend_name,
    audio_setup_hint,
)
from chart_test_runner import ChartTestRunner
from chart_testing import (
    ChartTestError,
    cleanup_stale_sessions as cleanup_stale_chart_test_sessions,
    freeze_chart_test_request,
    validate_player_program,
)
from editor_settings import normalize_test_player_path
from global_settings import (
    load_settings,
    save_settings,
)
from model.document import Document
from ui.canvas import (
    CanvasView,
    PaneSplitter,
)
from ui.dialogs import (
    ask_open_settings_for_error,
    show_error,
)
from ui.interactions import ToolController
from ui.renderer import (
    NoteSkin,
    RenderState,
    Renderer,
)
from ui.scene import Scene
from ui.theme import (
    DARK,
    Theme,
    apply_theme,
)
from ui.view import ViewState
from .editing import EditCommandsMixin
from .files import FileCommandsMixin
from .playback import PlaybackController
from .plugins import PluginController
from .shell import ShellMixin
from .views import ViewCommandsMixin


_MODIFIER_KEY_NAMES = {
    int(Qt.Key.Key_Alt): "Alt",
    int(Qt.Key.Key_Control): "Ctrl",
    int(Qt.Key.Key_Shift): "Shift",
}
_MODIFIER_FLAGS = {
    "Alt": int(Qt.KeyboardModifier.AltModifier.value),
    "Ctrl": int(Qt.KeyboardModifier.ControlModifier.value),
    "Shift": int(Qt.KeyboardModifier.ShiftModifier.value),
}


class EditorApp(
    ShellMixin,
    FileCommandsMixin,
    EditCommandsMixin,
    ViewCommandsMixin,
    QMainWindow,
):
    """编辑器主窗口：装配界面、数据、控制器并协调命令。"""

    def __init__(
        self,
        chart_path: Optional[str] = None,
        width: int = 1360,
        height: int = 860,
        maximized: bool = True,
        fullscreen: bool = False,
        qt_app: Optional[QApplication] = None,
    ) -> None:
        qt = qt_app or QApplication.instance()
        if qt is None:
            qt = QApplication(sys.argv[:1])
        self.qt_app = qt
        apply_theme(self.qt_app, DARK)
        super().__init__()
        self.theme: Theme = DARK
        self.maximized = bool(maximized)
        self.fullscreen = bool(fullscreen)
        self._closed = False
        self._syncing_splitter = False
        self._syncing_scrollbar = False
        self._scroll_key: Optional[Tuple[float, float]] = None
        self._split_dirty = False
        self._pending_split_ratio: Optional[float] = None
        self._last_render_key: Optional[tuple] = None
        self._selection_revision_seen = -1
        self._last_info = ""
        self._last_title = ""
        self._modifier_tap: Optional[str] = None
        self._modifier_keys_down: set[str] = set()

        self.document = Document()
        self.editor_settings = load_settings()
        self.document.chart.settings = self.editor_settings
        self._settings_snapshot = self.editor_settings.to_dict()
        self.view = ViewState(self.document.chart, settings=self.editor_settings)
        self.render_state = RenderState()
        self.playback = PlaybackController(
            self.document,
            self.view,
            self.editor_settings,
            self.status,
            lambda: self.toolbar.sync() if hasattr(self, "toolbar") else None,
        )
        self.audio = self.playback.audio
        self.plugin_controller = PluginController(
            self,
            self.theme,
            self.document,
            self.editor_settings,
            self.view,
            self.status,
            self._load_audio,
        )

        try:
            cleanup_stale_chart_test_sessions()
        except Exception:
            pass
        self.chart_test = ChartTestRunner(self)
        self.chart_test.state_changed.connect(self._on_chart_test_state_changed)
        self.chart_test.status_message.connect(self.status)
        self.chart_test.error_message.connect(self._on_chart_test_error)
        self.chart_test.setup_message.connect(self._on_chart_test_setup_message)

        self.left_scene = Scene()
        self.right_scene = Scene()
        self.overlay_scene = Scene()
        self.skin = NoteSkin()
        self.left_renderer = Renderer(self.left_scene, self.theme, self.skin)
        self.right_renderer = Renderer(self.right_scene, self.theme, self.skin)
        self.overlay_renderer = Renderer(self.overlay_scene, self.theme, self.skin)
        self.left_view = CanvasView(self)
        self.right_view = CanvasView(self)
        self.overlay_view = CanvasView(self)
        self.left_view.set_backend(self.left_scene)
        self.right_view.set_backend(self.right_scene)
        self.overlay_view.set_backend(self.overlay_scene)
        self.splitter = PaneSplitter(self.left_view, self.right_view, self.theme, self)
        self.controller = ToolController(
            self.document,
            self.view,
            self.render_state,
            self._region_editor,
            self.status,
        )
        self._build_ui(width, height)
        self._apply_overlay_widgets()
        self._bind_ui()
        self._setup_timer()
        self.qt_app.installEventFilter(self)

        self.status(f"欢迎使用 {config.APP_SUBTITLE}")
        hint = audio_setup_hint()
        if hint:
            self.status(f"音频后端：{audio_backend_name()} · {hint}")
        else:
            self.status(f"音频后端：{audio_backend_name()}")
        self.status(f"解释器：{sys.executable}")
        self._apply_volumes()

        if chart_path:
            self.load_chart_file(chart_path)
        self._sync_ui()
        self._sync_canvas_layout()
        if self.fullscreen:
            self.showFullScreen()
        elif self.maximized:
            self.showMaximized()
        else:
            self.show()
        self._timer.start()


    def _setup_timer(self) -> None:
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)


    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        event_type = event.type()
        if watched is self.split_host and event_type == QEvent.Type.Resize:
            self._sync_canvas_layout()
        elif event_type in (
            QEvent.Type.ApplicationDeactivate,
            QEvent.Type.WindowDeactivate,
        ):
            self._modifier_tap = None
            self._modifier_keys_down.clear()
        elif event_type == QEvent.Type.MouseButtonPress:
            self._modifier_tap = None
        elif event_type in (QEvent.Type.ShortcutOverride, QEvent.Type.Shortcut):
            if self._modifier_tap is not None:
                if event_type == QEvent.Type.Shortcut:
                    # 有普通快捷键被触发：组合键优先于单按修饰键。
                    self._modifier_tap = None
                else:
                    key = int(event.key())
                    if _MODIFIER_KEY_NAMES.get(key) != self._modifier_tap:
                        self._modifier_tap = None
        elif event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if (
                isinstance(watched, QWidget)
                and watched.window() is self
                and self._handle_modifier_key(event)
            ):
                return True
        return super().eventFilter(watched, event)


    def _handle_modifier_key(self, event) -> bool:
        """识别单按修饰键；只要其间按下其它键或鼠标，就不把它当作单按。

        QShortcutMap 不处理只有修饰键的序列，因此由这里在松开时触发绑定动作。
        同一物理事件会因 Qt 的事件传播被观察到多次：按住集合用于去重，
        其它键的按下则取消候选，从而把组合键留给 QAction 的正常快捷键。
        """
        event_type = event.type()
        key = int(event.key())
        name = _MODIFIER_KEY_NAMES.get(key)
        if event_type == QEvent.Type.KeyPress:
            if name is None:
                # 任何非修饰键按下都说明这不是“单按修饰键”，让普通快捷键优先。
                self._modifier_tap = None
                return False
            if event.isAutoRepeat() or name in self._modifier_keys_down:
                return False
            self._modifier_keys_down.add(name)
            if self._modifier_tap is not None:
                self._modifier_tap = None
                return False
            modifiers = int(event.modifiers().value)
            if (
                modifiers & ~_MODIFIER_FLAGS[name] == 0
                and name in getattr(self.toolbar, "modifier_bindings", {})
            ):
                self._modifier_tap = name
            return False

        if name is None:
            return False
        if event.isAutoRepeat() or name not in self._modifier_keys_down:
            return False
        self._modifier_keys_down.discard(name)
        if self._modifier_tap != name:
            return False
        self._modifier_tap = None
        action = self.toolbar.actions_by_id.get(
            getattr(self.toolbar, "modifier_bindings", {}).get(name, "")
        )
        if action is None or not action.isEnabled():
            return False
        action.trigger()
        return True


    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.maximized = bool(self.isMaximized())
            self.fullscreen = bool(self.isFullScreen())
            if hasattr(self, "toolbar"):
                self.toolbar.sync()


    def _perform_command(self, action_id: str) -> None:
        if action_id.startswith("tool:"):
            self.set_tool(action_id.split(":", 1)[1])
            return
        if action_id == "new":
            self.new_chart()
        elif action_id == "open":
            self.open_chart()
        elif action_id == "open_last":
            self.open_last_chart()
        elif action_id == "save":
            self.save_chart(False)
        elif action_id == "save_as":
            self.save_chart(True)
        elif action_id == "undo":
            self.undo()
        elif action_id == "redo":
            self.redo()
        elif action_id == "cut":
            self.cut_selection()
        elif action_id == "copy":
            self.copy_selection()
        elif action_id == "paste":
            self.begin_paste()
        elif action_id == "select_all":
            self.select_all()
        elif action_id == "delete":
            self.delete_selection()
        elif action_id == "escape":
            self._on_escape()
        elif action_id == "settings":
            self.edit_settings()
        elif action_id == "mirror":
            self.mirror_selection()
        elif action_id == "edit_selected":
            self.edit_selected()
        elif action_id == "zoom_in":
            self.zoom(1 / config.ZOOM_STEP)
        elif action_id == "zoom_out":
            self.zoom(config.ZOOM_STEP)
        elif action_id == "scroll_back":
            self._scroll_steps(-1)
        elif action_id == "scroll_forward":
            self._scroll_steps(1)
        elif action_id == "page_up":
            self._scroll_page(1)
        elif action_id == "page_down":
            self._scroll_page(-1)
        elif action_id == "play":
            self.toggle_play()
        elif action_id == "test_chart":
            self.start_chart_test()
        elif action_id == "toggle_overlay":
            self.toggle_overlay_view()
        elif action_id == "focus_layer":
            self.cycle_focus_layer()
        elif action_id == "maximize":
            self.toggle_maximize()
        elif action_id == "fullscreen":
            self.toggle_fullscreen()


    def _schedule_next_tick(self, started: float) -> None:
        """单次定时器按帧起点对齐下一帧，避免周期定时器在慢帧后追帧连发。"""
        if self._closed:
            return
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        delay_ms = max(1, int(round(16.0 - elapsed_ms)))
        self._timer.start(delay_ms)


    def _render_key(self) -> tuple:
        state = self.render_state
        layout = self.view.layout
        settings = self.editor_settings
        return (
            self.document.content_version,
            self.document.selection_revision,
            settings.zoom_seconds,
            settings.grid_division,
            settings.horizontal_divisions,
            bool(settings.side_lane_highlight),
            bool(settings.show_past_notes),
            bool(settings.ignore_speed_groups),
            bool(layout.nine_key),
            bool(settings.overlay_view),
            str(settings.focus_layer),
            float(settings.region_opacity),
            float(settings.forbidden_opacity),
            bool(settings.temporary_lane_highlight),
            round(float(self.view.current_beat), 6),
            int(layout.width),
            int(layout.height),
            round(float(layout.split_ratio), 5),
            round(float(layout.pane_6k[1]), 3),
            round(float(layout.pane_mouse[0]), 3),
            bool(state.playing),
            bool(state.divider_active),
            state.message,
        )


    def _maybe_save_settings(self) -> None:
        data = self.editor_settings.to_dict()
        if data != self._settings_snapshot:
            self._settings_snapshot = data
            save_settings(self.editor_settings)


    def start_chart_test(self) -> None:
        """按当前判定线、内存谱面与编辑器播放倍速启动播放器测试。"""
        if self._closed:
            return
        settings = self.editor_settings
        player_path = normalize_test_player_path(settings.test_player_path)
        if player_path != settings.test_player_path:
            settings.test_player_path = player_path
            self._maybe_save_settings()
        ok, problem = validate_player_program(player_path)
        if not ok:
            self.status("测试未启动")
            self._show_chart_test_setup_message("无法测试谱面", problem)
            return
        if self.audio.is_playing:
            self.pause()
        beat = float(self.view.current_beat)
        try:
            request = freeze_chart_test_request(
                self.document.chart,
                self.document.path,
                beat,
                float(self.audio.rate),
            )
        except ChartTestError as exc:
            self.status("测试未启动")
            show_error(self, "无法测试谱面", str(exc))
            return
        self.chart_test.submit(request, player_path)
        self.toolbar.sync()


    def edit_test_settings(self) -> None:
        """打开编辑器设置并聚焦测试谱面区域。"""
        self.edit_settings(focus_test=True)


    def _show_chart_test_setup_message(self, title: str, text: str) -> None:
        self.status(title)
        if ask_open_settings_for_error(self, title, text):
            self.edit_test_settings()


    def _on_chart_test_state_changed(self) -> None:
        if hasattr(self, "toolbar"):
            self.toolbar.sync()


    def _on_chart_test_error(self, title: str, text: str) -> None:
        self.status(title)
        show_error(self, title, text)


    def _on_chart_test_setup_message(self, title: str, text: str) -> None:
        self._show_chart_test_setup_message(title, text)


    def _tick(self) -> None:
        if self._closed:
            return
        started = time.perf_counter()
        try:
            self.playback.refresh_effects()
            self.playback.advance()
            self.view.sync_lane_count_mode()
            self.audio.poll()
            state = self.render_state
            state.playing = self.audio.is_playing
            self.controller.refresh_preview()
            state.pending = self.controller.state.pending
            selection_revision = self.document.selection_revision
            if selection_revision != self._selection_revision_seen:
                state.selection = set(self.document.selection)
                self._selection_revision_seen = selection_revision
            render_key = self._render_key()
            # 帧屏障：一起暂停当前画布（普通视图两侧、叠加视图一块）的视口更新，
            # 等全部场景完成本帧图元提交后再一起恢复并排队重绘。Scene.end 不触发
            # QGraphicsItem.update，避免异步 changed 信号绕过屏障。
            overlay = bool(self.view.layout.overlay)
            if overlay:
                canvases = [(self.overlay_scene, self.overlay_view)]
            else:
                canvases = [
                    (self.left_scene, self.left_view),
                    (self.right_scene, self.right_view),
                ]
            revisions = [scene.revision for scene, _view in canvases]
            viewports = [view.viewport() for _scene, view in canvases]
            for viewport in viewports:
                viewport.setUpdatesEnabled(False)
            try:
                if render_key != self._last_render_key:
                    self._last_render_key = render_key
                    Renderer.begin_hit_cache(self.view, state)
                    if overlay:
                        self.overlay_renderer.draw_overlay(
                            self.document.chart, self.view, state
                        )
                    else:
                        self.left_renderer.draw_6k(self.document.chart, self.view, state)
                        self.right_renderer.draw_mouse(self.document.chart, self.view, state)
                if overlay:
                    self.overlay_renderer.draw_preview(
                        self.document.chart, self.view, state
                    )
                else:
                    self.left_renderer.draw_preview(self.document.chart, self.view, state)
                    self.right_renderer.draw_preview(self.document.chart, self.view, state)
            finally:
                for (scene, _view), before, viewport in zip(
                    canvases, revisions, viewports
                ):
                    viewport.setUpdatesEnabled(True)
                    if scene.revision != before:
                        viewport.update()
            self._sync_ui()
            self._maybe_save_settings()
        finally:
            self._schedule_next_tick(started)


    @property
    def plugins(self):
        return self.plugin_controller.registry

    def plugin_enabled(self, plugin_id: str, function_id: str) -> bool:
        return self.plugin_controller.enabled(plugin_id, function_id)

    def show_plugin_load_errors(self) -> None:
        self.plugin_controller.show_load_errors()

    def run_plugin(self, plugin_id: str, function_id: str) -> None:
        self.plugin_controller.run(plugin_id, function_id)


    def _load_audio(self) -> None:
        self.playback.load_audio()


    def stop_playback(self) -> None:
        self.playback.stop_playback()


    def toggle_play(self) -> None:
        self.playback.toggle_play()


    def play(self) -> None:
        self.playback.play()


    def pause(self) -> None:
        self.playback.pause()


    def _apply_volumes(self) -> None:
        self.playback.apply_volumes()


    def set_metronome(self, mode: str) -> None:
        self.playback.set_metronome(mode)


    def set_playback_rate(self, rate: float, announce: bool = True) -> None:
        self.playback.set_rate(rate, announce)


    def increase_playback_rate(self) -> None:
        self.playback.increase_rate()


    def decrease_playback_rate(self) -> None:
        self.playback.decrease_rate()
