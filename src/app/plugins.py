"""插件控制器：把插件运行流程从主窗口命令中分离。"""

from __future__ import annotations
import threading
import traceback
from typing import (
    Dict,
    Optional,
)
from PySide6.QtCore import QTimer
from plugin_system.errors import (
    PluginCancelled,
    PluginError,
    STAGE_EXECUTION,
    STAGE_MANIFEST,
    STAGE_PARAMETERS,
    STAGE_RESULT,
)
from plugin_system.parameters import coerce_parameters
from plugin_system.registry import PluginRegistry
from plugin_system.runner import invoke_plugin
from plugin_system.service import (
    apply_plugin_changes,
    document_state_key,
)
from plugin_system.snapshot import chart_snapshot
from ui.dialogs import (
    PluginErrorDialog,
    PluginParameterDialog,
    PluginRunningDialog,
    run_dialog,
)


class PluginController:
    """插件清单、参数对话框、工作进程执行与事务提交控制器。"""

    def __init__(
        self,
        parent,
        theme,
        document,
        editor_settings,
        view,
        status,
        reload_audio,
    ) -> None:
        self._parent = parent
        self.theme = theme
        self.document = document
        self.editor_settings = editor_settings
        self.view = view
        self._status = status
        self._reload_audio = reload_audio
        self.registry = PluginRegistry()
        self._running = False



    def enabled(self, plugin_id: str, function_id: str) -> bool:
        if self._running:
            return False
        found = self.registry.get(plugin_id, function_id)
        if found is None:
            return False
        function = found[1]
        count = len(self.document.selection)
        if count < function.selection_min:
            return False
        return function.selection_max is None or count <= function.selection_max


    def _show_error(self, error: PluginError) -> None:
        run_dialog(
            PluginErrorDialog,
            self._parent,
            self.theme,
            error.stage,
            error.message,
            error.details,
        )


    def _handle_exception(
        self, stage: str, exc: BaseException, details: str
    ) -> None:
        if isinstance(exc, PluginError):
            error = exc
        else:
            message = str(exc) or exc.__class__.__name__
            error = PluginError(stage, message, details)
        self._show_error(error)


    def show_load_errors(self) -> None:
        if not self.registry.errors:
            return
        lines = []
        details = []
        for item in self.registry.errors:
            lines.append(f"{item.folder}：{item.error.message}")
            details.append(
                f"[{item.folder}] {item.error.stage}：{item.error.message}"
                + (f"\n{item.error.details}" if item.error.details else "")
            )
        error = PluginError(
            STAGE_MANIFEST,
            f"{len(self.registry.errors)} 个插件无法加载：\n" + "\n".join(lines),
            "\n\n".join(details),
        )
        self._show_error(error)


    def _execute_process(
        self,
        plugin,
        function,
        snapshot: dict,
        params: dict,
    ) -> tuple[bool, object, object, str]:
        dialog = PluginRunningDialog(
            self._parent, self.theme, plugin.manifest.name, function.label
        )
        cancel_event = threading.Event()
        outcome: Dict[str, object] = {}

        def call_worker() -> None:
            try:
                outcome["changes"] = invoke_plugin(
                    plugin, function, snapshot, params, cancel_event=cancel_event
                )
            except BaseException as exc:
                outcome["error"] = exc
                outcome["traceback"] = traceback.format_exc()

        thread = threading.Thread(target=call_worker, name="inverus-plugin", daemon=True)
        thread.start()
        timer = QTimer(dialog)
        timer.setInterval(30)

        def poll() -> None:
            if "changes" in outcome or "error" in outcome:
                timer.stop()
                if dialog.isVisible():
                    dialog.mark_done()
            elif not dialog.isVisible():
                timer.stop()

        timer.timeout.connect(poll)
        timer.start()
        QTimer.singleShot(0, poll)
        dialog.exec()
        timer.stop()
        if dialog.result == "done" and ("changes" in outcome or "error" in outcome):
            thread.join(timeout=0.5)
            return (
                True,
                outcome.get("changes"),
                outcome.get("error"),
                str(outcome.get("traceback") or ""),
            )
        cancel_event.set()
        thread.join(timeout=3.5)
        if thread.is_alive():
            raise PluginError(
                STAGE_EXECUTION,
                "取消插件后，工作线程未在预期时间内结束。",
            )
        return (
            False,
            None,
            outcome.get("error"),
            str(outcome.get("traceback") or ""),
        )


    def run(self, plugin_id: str, function_id: str) -> None:
        if self._running:
            return
        found = self.registry.get(plugin_id, function_id)
        if found is None:
            self._show_error(PluginError(STAGE_MANIFEST, "找不到所选插件或函数。"))
            return
        plugin, function = found
        if not self.enabled(plugin_id, function_id):
            return
        stage = STAGE_PARAMETERS
        try:
            raw_values: Optional[Dict[str, object]] = {}
            if function.params:
                raw_values = run_dialog(
                    PluginParameterDialog,
                    self._parent,
                    self.theme,
                    plugin.manifest.name,
                    function,
                )
                if raw_values is None:
                    return
            params = coerce_parameters(function, raw_values)
            stage = STAGE_EXECUTION
            snapshot = chart_snapshot(
                self.document.chart,
                self.document.selection,
                self.editor_settings.grid_division,
            )
            base_state = document_state_key(self.document)
        except Exception as exc:
            self._handle_exception(stage, exc, traceback.format_exc())
            return

        self._running = True
        ui_error: Optional[BaseException] = None
        ui_traceback = ""
        completed = False
        changes: object = None
        worker_error: object = None
        worker_traceback = ""
        try:
            completed, changes, worker_error, worker_traceback = (
                self._execute_process(plugin, function, snapshot, params)
            )
        except Exception as exc:
            ui_error = exc
            ui_traceback = traceback.format_exc()
        finally:
            self._running = False
        if ui_error is not None:
            self._handle_exception(STAGE_EXECUTION, ui_error, ui_traceback)
            return
        if not completed:
            if worker_error is not None and not isinstance(worker_error, PluginCancelled):
                self._handle_exception(STAGE_EXECUTION, worker_error, worker_traceback)
            else:
                self._status("已取消插件执行")
            return
        if worker_error is not None:
            if isinstance(worker_error, PluginCancelled):
                self._status("已取消插件执行")
            else:
                self._handle_exception(STAGE_EXECUTION, worker_error, worker_traceback)
            return
        try:
            result = apply_plugin_changes(
                self.document,
                snapshot,
                changes,
                expected_state=base_state,
                label=f"插件：{function.label}",
            )
        except Exception as exc:
            self._handle_exception(STAGE_RESULT, exc, traceback.format_exc())
            return
        if result.timing_changed:
            self.view.set_beat(self.view.current_beat)
        if result.audio_changed:
            self._reload_audio()
        self._status(f"插件「{function.label}」：{result.summary()}")
