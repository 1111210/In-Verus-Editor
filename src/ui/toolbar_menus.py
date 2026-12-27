"""顶部工具栏菜单组构建逻辑。"""

from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QToolButton
import config
from shortcuts import EDITABLE_COMMANDS
from metronome import (
    HIT_KINDS,
    HIT_LABELS,
)
from metronome import LABELS as METRONOME_LABELS
from metronome import (
    MODE_BAR,
    MODE_BEAT,
    MODE_OFF,
)


class ToolbarMenusMixin:
    """工具栏菜单组与动作构建；由 Toolbar 组合使用。"""

    def _build_file_menu(self) -> None:
        app = self.app
        # 文件
        doc_menu = self._menu()
        self._add(doc_menu, "新建谱面", app.new_chart, action_id="new")
        self._add(doc_menu, "打开谱面…", app.open_chart, action_id="open")
        self._add(doc_menu, "快速打开上次谱面", app.open_last_chart, action_id="open_last")
        doc_menu.addSeparator()
        self._add(doc_menu, "保存", lambda: app.save_chart(False), action_id="save")
        self._add(doc_menu, "另存为…", lambda: app.save_chart(True), action_id="save_as")
        doc_menu.addSeparator()
        self._add(doc_menu, "退出", app.on_close)
        self._menu_layout.addWidget(self._menu_button("文件", doc_menu))


    def _build_edit_menu(self) -> None:
        app = self.app
        has_selection = lambda: bool(app.document.selection)
        single_selection = lambda: app.document.single_selected() is not None
        can_undo = lambda: app.document.can_undo()
        can_redo = lambda: app.document.can_redo()
        has_clipboard = lambda: bool(app.document.clipboard)
        # 编辑
        edit_menu = self._menu()
        self._add(
            edit_menu,
            "撤销",
            app.undo,
            action_id="undo",
            enabled=can_undo,
            label_fn=lambda: (
                f"撤销 {app.document.undo_label()}".strip()
                if app.document.can_undo()
                else "撤销"
            ),
        )
        self._add(
            edit_menu,
            "重做",
            app.redo,
            action_id="redo",
            enabled=can_redo,
            label_fn=lambda: (
                f"重做 {app.document.redo_label()}".strip()
                if app.document.can_redo()
                else "重做"
            ),
        )
        edit_menu.addSeparator()
        self._add(edit_menu, "剪切", app.cut_selection, action_id="cut", enabled=has_selection)
        self._add(edit_menu, "复制", app.copy_selection, action_id="copy", enabled=has_selection)
        self._add(edit_menu, "粘贴", app.begin_paste, action_id="paste", enabled=has_clipboard)
        edit_menu.addSeparator()
        self._add(
            edit_menu,
            "编辑选中物件",
            app.edit_selected,
            action_id="edit_selected",
            enabled=single_selection,
        )
        self._add(edit_menu, "沿中轴线镜像", app.mirror_selection, action_id="mirror", enabled=has_selection)
        self._add(edit_menu, "删除", app.delete_selection, action_id="delete", enabled=has_selection)
        edit_menu.addSeparator()
        self._add(edit_menu, "全选", app.select_all, action_id="select_all")
        self._add(edit_menu, "清空选择", app.clear_selection)
        edit_menu.addSeparator()
        self._add(edit_menu, "自动检查…", app.run_auto_check)
        self._menu_layout.addWidget(self._menu_button("编辑", edit_menu))


    def _build_place_menu(self) -> None:
        app = self.app
        # 放置
        place_menu = self._menu()
        for tool in config.TOOL_ORDER:
            if tool in (config.TOOL_LANE_TAP, config.TOOL_MOUSE_REGION):
                place_menu.addSeparator()
            action = self._make_action(
                config.TOOL_LABELS[tool],
                lambda t=tool: app.set_tool(t),
                action_id=f"tool:{tool}",
                checkable=True,
                checked=lambda t=tool: app.controller.tool == t,
            )
            self.tool_group.addAction(action)
            place_menu.addAction(action)
        place_menu.addSeparator()
        self._add(place_menu, "取消当前放置流程", app.cancel_pending, action_id="escape")
        self._menu_layout.addWidget(self._menu_button("放置", place_menu))


    def _build_edit_button(self) -> None:
        app = self.app
        single_selection = lambda: app.document.single_selected() is not None
        # 编辑物件（直接按钮）
        direct_edit = self._make_action(
            "编辑物件", app.edit_selected, enabled=single_selection
        )
        edit_button = QToolButton(self)
        edit_button.setText("编辑物件")
        edit_button.setDefaultAction(direct_edit)
        edit_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        # setDefaultAction 只接管按钮文字；快捷键仍由带 action_id 的菜单动作负责。
        self._menu_layout.addWidget(edit_button)


    def _build_metadata_menu(self) -> None:
        app = self.app
        # 元数据
        metadata_menu = self._menu()
        self._add(metadata_menu, "元数据设置…", app.edit_metadata)
        self._add(metadata_menu, "BPM 与偏移…", app.edit_timing)
        self._add(metadata_menu, "轨道数改变设置…", app.edit_lane_changes)
        self._add(metadata_menu, "速度组设置…", app.edit_speed_groups)
        self._menu_layout.addWidget(self._menu_button("元数据", metadata_menu))


    def _build_view_menu(self) -> QAction:
        app = self.app
        view_menu = self._menu()
        play_action = self._make_action(
            "▶ 播放",
            app.toggle_play,
            action_id="play",
            label_fn=lambda: "⏸ 暂停" if app.audio.is_playing else "▶ 播放",
        )
        view_menu.addAction(play_action)
        self._add(view_menu, "测试谱面", app.start_chart_test, action_id="test_chart")
        view_menu.addSeparator()
        self._add(
            view_menu,
            "放大",
            lambda: app.zoom(1 / config.ZOOM_STEP),
            action_id="zoom_in",
        )
        self._add(
            view_menu,
            "缩小",
            lambda: app.zoom(config.ZOOM_STEP),
            action_id="zoom_out",
        )
        self._add(view_menu, "重置缩放", app.reset_zoom)
        grid_menu = view_menu.addMenu("时间网格细分")
        grid_choices = config.GRID_DIVISION_CHOICES
        for value in grid_choices:
            self._add(
                grid_menu,
                f"1/{value}",
                lambda v=value: app.set_grid_division(str(v)),
                enabled=None,
                checkable=False,
            )
            # 用独立的可勾选动作记录当前档位。
            grid_menu.actions()[-1].setCheckable(True)
            self._specs[-1].checked_fn = lambda v=value: app.editor_settings.grid_division == v
        grid_menu.addSeparator()
        self._add(
            grid_menu,
            "",
            app.set_grid_division_custom,
            checkable=True,
            label_fn=lambda: f"自定义… · 当前 1/{app.editor_settings.grid_division}",
        )
        self._specs[-1].checked_fn = (
            lambda: app.editor_settings.grid_division not in grid_choices
        )
        hgrid_menu = view_menu.addMenu("横向辅助网格")
        self._add(
            hgrid_menu,
            "关闭",
            lambda: app.set_horizontal_divisions("0"),
            checkable=True,
        )
        self._specs[-1].checked_fn = lambda: app.editor_settings.horizontal_divisions == 0
        for value in (2, 3, 4, 6, 8, 10, 12, 16):
            self._add(
                hgrid_menu,
                f"{value} 等分",
                lambda v=value: app.set_horizontal_divisions(str(v)),
                checkable=True,
            )
            self._specs[-1].checked_fn = (
                lambda v=value: app.editor_settings.horizontal_divisions == v
            )
        hgrid_menu.addSeparator()
        self._add(hgrid_menu, "自定义…", app.set_horizontal_divisions_custom)
        view_menu.addSeparator()
        self._add(
            view_menu,
            "显示更早的物件",
            app.toggle_show_past_notes,
            checked=lambda: app.editor_settings.show_past_notes,
            checkable=True,
        )
        self._add(
            view_menu,
            "忽略速度组",
            app.toggle_ignore_speed_groups,
            checked=lambda: app.editor_settings.ignore_speed_groups,
            checkable=True,
        )
        view_menu.addSeparator()
        self._add(
            view_menu,
            "叠加视图",
            app.toggle_overlay_view,
            action_id="toggle_overlay",
            checked=lambda: app.editor_settings.overlay_view,
            checkable=True,
        )
        focus_menu = view_menu.addMenu("焦点图层")
        for focus_layer in config.FOCUS_ORDER:
            self._add(
                focus_menu,
                config.FOCUS_LABELS[focus_layer],
                lambda value=focus_layer: app.set_focus_layer(value),
                checkable=True,
            )
            self._specs[-1].checked_fn = (
                lambda value=focus_layer: app.editor_settings.focus_layer == value
            )
        view_menu.addSeparator()
        lane_count_menu = view_menu.addMenu("轨道数")
        for mode in config.LANE_COUNT_MODES:
            if mode == config.LANE_COUNT_MODE_AUTO:
                lane_count_menu.addSeparator()
            self._add(
                lane_count_menu,
                config.LANE_COUNT_MODE_LABELS[mode],
                lambda value=mode: app.set_lane_count_mode(value),
                checkable=True,
            )
            self._specs[-1].checked_fn = (
                lambda value=mode: app.editor_settings.lane_count_mode == value
            )
        self._add(
            view_menu,
            "侧轨高亮",
            app.toggle_side_lane_highlight,
            checked=lambda: app.editor_settings.side_lane_highlight,
            checkable=True,
        )
        self._add(
            view_menu,
            "临时轨道高亮",
            app.toggle_temporary_lane_highlight,
            checked=lambda: app.editor_settings.temporary_lane_highlight,
            checkable=True,
        )
        view_menu.addSeparator()
        self._add(
            view_menu,
            "最大化 / 还原窗口",
            app.toggle_maximize,
            action_id="maximize",
            checkable=True,
            checked=lambda: bool(app.maximized),
        )
        self._add(
            view_menu,
            "全屏切换",
            app.toggle_fullscreen,
            action_id="fullscreen",
            checkable=True,
            checked=lambda: bool(app.fullscreen),
        )
        self._menu_layout.addWidget(self._menu_button("视图", view_menu))
        return play_action


    def _build_settings_menu(self) -> None:
        app = self.app
        # 设置：第一节为音量与音效
        settings_menu = self._menu()
        hits_menu = settings_menu.addMenu("打击音效")
        for kind in HIT_KINDS:
            self._add(
                hits_menu,
                HIT_LABELS[kind],
                lambda k=kind: app.toggle_hit_sound(k),
                checkable=True,
            )
            self._specs[-1].checked_fn = (
                lambda k=kind: bool(app.editor_settings.hit_sounds.get(k, False))
            )
        metro_menu = settings_menu.addMenu("节拍音")
        for mode in (MODE_OFF, MODE_BAR, MODE_BEAT):
            self._add(
                metro_menu,
                METRONOME_LABELS[mode],
                lambda m=mode: app.set_metronome(m),
                checkable=True,
            )
            self._specs[-1].checked_fn = (
                lambda m=mode: app.editor_settings.metronome == m
            )
        self._add(settings_menu, "音量…", app.edit_volumes)
        settings_menu.addSeparator()
        self._add(settings_menu, "编辑器设置…", app.edit_settings, action_id="settings")
        self._add(settings_menu, "修改快捷键…", app.edit_shortcuts)
        self._menu_layout.addWidget(self._menu_button("设置", settings_menu))


    def _build_plugin_menu(self) -> None:
        app = self.app
        plugin_menu = self._menu()
        registry = getattr(app, "plugins", None)
        plugin_count = 0
        if registry is not None:
            for loaded in registry.plugins:
                manifest = loaded.manifest
                if len(manifest.functions) == 1:
                    function = manifest.functions[0]
                    self._add(
                        plugin_menu,
                        manifest.name,
                        lambda pid=manifest.id, fid=function.id: app.run_plugin(pid, fid),
                        enabled=lambda pid=manifest.id, fid=function.id: app.plugin_enabled(pid, fid),
                    )
                    plugin_count += 1
                else:
                    submenu = plugin_menu.addMenu(manifest.name)
                    for function in manifest.functions:
                        self._add(
                            submenu,
                            function.label,
                            lambda pid=manifest.id, fid=function.id: app.run_plugin(pid, fid),
                            enabled=lambda pid=manifest.id, fid=function.id: app.plugin_enabled(pid, fid),
                        )
                    plugin_count += 1
            if registry.errors:
                if plugin_count:
                    plugin_menu.addSeparator()
                self._add(plugin_menu, "插件加载错误…", app.show_plugin_load_errors)
        if not plugin_count and not (registry is not None and registry.errors):
            self._add(plugin_menu, "无可用插件", None, enabled=lambda: False)
        self._menu_layout.addWidget(self._menu_button("插件", plugin_menu))


    def _build_shortcut_only_actions(self) -> None:
        app = self.app
        for command in EDITABLE_COMMANDS:
            if command.action_id not in self._shortcut_actions:
                self._make_action(
                    command.label,
                    lambda action_id=command.action_id: app._perform_command(action_id),
                    action_id=command.action_id,
                )
