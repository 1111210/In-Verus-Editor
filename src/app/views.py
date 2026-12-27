"""设置、视图、音量、网格与缩放命令。"""

from __future__ import annotations
import config
from editor_settings import normalize_test_player_path
from metronome import HIT_LABELS
from shortcuts import normalize_shortcuts
from ui.dialogs import (
    SettingsDialog,
    ShortcutDialog,
    TextInputDialog,
    VolumeDialog,
    run_dialog,
)


class ViewCommandsMixin:
    """设置、视图、音量、网格与缩放命令。"""

    def reset_zoom(self) -> None:
        self.editor_settings.zoom_seconds = config.DEFAULT_ZOOM_SECONDS
        self.status(f"缩放已重置为 {config.DEFAULT_ZOOM_SECONDS:g} 秒")


    def _scroll_steps(self, direction: int) -> None:
        self.view.scroll_beats(direction * self.view.grid_step())
        self.status(f"判定线：第 {self.view.current_beat:.3f} 拍")


    def _scroll_page(self, direction: int) -> None:
        self.view.scroll_beats(direction * self.view.visible_beats() * 0.5)
        self.status(f"判定线：第 {self.view.current_beat:.3f} 拍")


    def edit_settings(self, focus_test: bool = False) -> None:
        result = run_dialog(
            SettingsDialog,
            self,
            self.theme,
            self.document.chart,
            self.editor_settings,
            focus_test=focus_test,
        )
        if not result:
            return

        def _apply() -> None:
            settings = self.editor_settings
            settings.zoom_seconds = float(result["zoom_seconds"])
            settings.audio_latency_ms = float(result["audio_latency_ms"])
            settings.music_volume = float(result.get("music_volume", settings.music_volume))
            settings.metronome_volume = float(
                result.get("metronome_volume", settings.metronome_volume)
            )
            settings.hit_volume = float(result.get("hit_volume", settings.hit_volume))
            settings.invert_wheel_scroll = bool(
                result.get("invert_wheel_scroll", settings.invert_wheel_scroll)
            )
            settings.invert_wheel_zoom = bool(
                result.get("invert_wheel_zoom", settings.invert_wheel_zoom)
            )
            settings.region_opacity = float(
                result.get("region_opacity", settings.region_opacity)
            )
            settings.forbidden_opacity = float(
                result.get("forbidden_opacity", settings.forbidden_opacity)
            )
            settings.test_player_path = normalize_test_player_path(
                result.get("test_player_path", settings.test_player_path)
            )
            settings.normalize()

        _apply()
        self._maybe_save_settings()
        self.audio.latency_ms = self.editor_settings.audio_latency_ms
        self._apply_volumes()
        self.view.set_beat(self.view.current_beat)
        self.toolbar.sync()
        self.status(
            f"设置已更新：可视 {self.editor_settings.zoom_seconds:g} 秒 · "
            f"延迟 {self.editor_settings.audio_latency_ms:g} ms · "
            f"音量 音乐 {self.editor_settings.music_volume * 100:.0f}% / "
            f"节拍 {self.editor_settings.metronome_volume * 100:.0f}% / "
            f"打击 {self.editor_settings.hit_volume * 100:.0f}%"
        )


    def edit_shortcuts(self) -> None:
        result = run_dialog(
            ShortcutDialog, self, self.theme, self.editor_settings.shortcuts
        )
        if result is None:
            return
        self.editor_settings.shortcuts = normalize_shortcuts(result)
        self.document.chart.settings = self.editor_settings
        self._maybe_save_settings()
        self.toolbar.refresh_shortcuts(self.editor_settings.shortcuts)
        self.toolbar.sync()
        self.controller.refresh_divider_state()
        self._sync_overlay_cursor()
        self.status("快捷键设置已更新")


    def toggle_hit_sound(self, kind: str) -> None:
        if kind not in HIT_LABELS:
            return
        sounds = dict(self.editor_settings.hit_sounds)
        value = not bool(sounds.get(kind, False))
        sounds[kind] = value
        self.editor_settings.hit_sounds = sounds
        self._apply_volumes()
        self.status(f"打击音效 · {HIT_LABELS[kind]}：" + ("开启" if value else "关闭"))
        self.toolbar.sync()


    def toggle_side_lane_highlight(self) -> None:
        value = not self.editor_settings.side_lane_highlight
        self.editor_settings.side_lane_highlight = value
        self.status("侧轨高亮：" + ("开启" if value else "关闭"))
        self.toolbar.sync()


    def set_lane_count_mode(self, mode: str) -> None:
        """选择轨道数：固定 6K、固定 9K 或按谱面事件自动确定。"""
        if mode not in config.LANE_COUNT_MODES:
            return
        changed = self.editor_settings.lane_count_mode != mode
        self.editor_settings.lane_count_mode = mode
        self.view.sync_lane_count_mode()
        self.toolbar.sync()
        if changed:
            self.status("轨道数：" + config.LANE_COUNT_MODE_LABELS[mode])


    def toggle_overlay_view(self) -> None:
        self.set_overlay_view(not self.editor_settings.overlay_view)


    def set_overlay_view(self, enabled: bool, announce: bool = True) -> None:
        """切换叠加视图：同一画布绘制两层；关闭时回到左右双画布。"""
        enabled = bool(enabled)
        changed = bool(self.editor_settings.overlay_view) != enabled
        self.editor_settings.overlay_view = enabled
        self.view.set_overlay_mode(enabled)
        self._apply_overlay_widgets()
        self._last_render_key = None
        self._sync_canvas_layout()
        self.controller.refresh_divider_state()
        self._sync_overlay_cursor()
        self.toolbar.sync()
        if announce and changed:
            self.status("叠加视图：" + ("开启" if enabled else "关闭"))


    def cycle_focus_layer(self) -> None:
        order = config.FOCUS_ORDER
        current = self.editor_settings.focus_layer
        index = order.index(current) if current in order else 0
        self.set_focus_layer(order[(index + 1) % len(order)])


    def set_focus_layer(self, layer: str, announce: bool = True) -> None:
        """设置焦点图层：全部 / 仅 6K / 仅空域。"""
        layer = layer if layer in config.FOCUS_ORDER else config.FOCUS_ALL
        self.editor_settings.focus_layer = layer
        self.controller.refresh_divider_state()
        self._sync_overlay_cursor()
        self.toolbar.sync()
        if announce:
            text = f"焦点图层：{config.FOCUS_LABELS[layer]}"
            if not self.view.layout.overlay:
                text += "（叠加视图开启后生效）"
            self.status(text)


    def toggle_temporary_lane_highlight(self) -> None:
        value = not self.editor_settings.temporary_lane_highlight
        self.editor_settings.temporary_lane_highlight = value
        self.toolbar.sync()
        self.status("临时轨道高亮：" + ("开启" if value else "关闭"))


    def toggle_show_past_notes(self) -> None:
        value = not self.editor_settings.show_past_notes
        self.editor_settings.show_past_notes = value
        self.status("显示更早的物件：开启" if value else "显示更早的物件：关闭")
        self.toolbar.sync()


    def toggle_ignore_speed_groups(self) -> None:
        value = not self.editor_settings.ignore_speed_groups
        self.editor_settings.ignore_speed_groups = value
        self.status("忽略速度组：开启" if value else "忽略速度组：关闭")
        self.toolbar.sync()


    def edit_volumes(self) -> None:
        result = run_dialog(
            VolumeDialog,
            self,
            self.theme,
            self.document.chart,
            self.editor_settings,
        )
        if not result:
            return
        settings = self.editor_settings
        settings.music_volume = float(result["music_volume"])
        settings.metronome_volume = float(result["metronome_volume"])
        settings.hit_volume = float(result["hit_volume"])
        settings.normalize()
        self._apply_volumes()
        self.status(
            f"音量：音乐 {settings.music_volume * 100:.0f}% · "
            f"节拍音 {settings.metronome_volume * 100:.0f}% · "
            f"打击音 {settings.hit_volume * 100:.0f}%"
        )
        self.toolbar.sync()


    def set_grid_division_custom(self) -> None:
        settings = self.editor_settings
        value = run_dialog(
            TextInputDialog,
            self,
            self.theme,
            "自定义时间网格",
            "一拍细分为多少个音：",
            str(settings.grid_division),
            kind="int",
            minimum=config.GRID_DIVISION_MIN,
        )
        if value is None:
            self.status("已取消自定义时间网格")
            return
        self.set_grid_division(str(value))


    def set_horizontal_divisions_custom(self) -> None:
        settings = self.editor_settings
        value = run_dialog(
            TextInputDialog,
            self,
            self.theme,
            "自定义横向辅助网格",
            "0..1 合法区域几等分：",
            str(settings.horizontal_divisions),
            kind="int",
            minimum=0,
        )
        if value is None:
            self.status("已取消自定义横向辅助网格")
            return
        self.set_horizontal_divisions(str(value))


    def zoom(self, factor: float) -> None:
        self.view.zoom_by(factor)
        self.status(
            f"缩放：可视 {self.view.zoom_seconds:.3g} 秒 ≈ {self.view.visible_beats():.2f} 拍"
        )


    def set_grid_division(self, text: str) -> None:
        try:
            value = int(float(str(text).strip()))
        except (TypeError, ValueError):
            return
        settings = self.editor_settings
        settings.grid_division = max(config.GRID_DIVISION_MIN, value)
        self.view.set_beat(self.view.current_beat)
        self.status(f"时间网格：一拍细分为 {settings.grid_division} 份")
        self.toolbar.sync()


    def increase_grid_division(self) -> None:
        self.set_grid_division(
            str(config.step_grid_division(self.editor_settings.grid_division, 1))
        )


    def decrease_grid_division(self) -> None:
        self.set_grid_division(
            str(config.step_grid_division(self.editor_settings.grid_division, -1))
        )


    def set_horizontal_divisions(self, text: str) -> None:
        text = str(text).strip()
        value = 0 if text in ("", "关") else int(float(text))
        settings = self.editor_settings
        settings.horizontal_divisions = max(0, value)
        self.status(
            "横向辅助网格已关闭"
            if settings.horizontal_divisions == 0
            else f"横向辅助网格：0..1 合法区域 {settings.horizontal_divisions} 等分"
        )
        self.toolbar.sync()
