"""测试谱面的子进程编排：参数传递、就绪握手、超时与临时会话回收。

一次只管理一个编辑器自己启动的播放器进程。QProcess 在主事件循环中异步运行，
标准输出与标准错误持续排空，协议行之外的内容只留作诊断。进程结束或崩溃后
自动回到空闲并回收会话。本模块不依赖界面控件；状态与错误通过信号交给
EditorApp 决定如何提示。
"""

from __future__ import annotations

from collections import deque
from typing import Deque, Optional, Tuple

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

import config
from chart_testing import (
    ChartTestError,
    ChartTestRequest,
    ChartTestSession,
    create_chart_test_session,
    validate_player_program,
)

STATE_IDLE = "idle"
STATE_STARTING = "starting"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"

STATE_LABELS = {
    STATE_IDLE: "空闲",
    STATE_STARTING: "正在启动",
    STATE_RUNNING: "测试进行中",
    STATE_STOPPING: "正在停止",
}


class ChartTestRunner(QObject):
    """管理一个测试子进程与一个待启动请求。"""

    state_changed = Signal()
    status_message = Signal(str)
    error_message = Signal(str, str)
    setup_message = Signal(str, str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._state = STATE_IDLE
        self._process: Optional[QProcess] = None
        self._session: Optional[ChartTestSession] = None
        self._pending: Optional[Tuple[ChartTestRequest, str]] = None
        self._stop_intent: Optional[str] = None
        self._protocol_error: Optional[Tuple[str, str]] = None
        self._active_rate: Optional[float] = None
        self._closed = False
        self._out_buffer = bytearray()
        self._err_buffer = bytearray()
        self._diagnostics: Deque[str] = deque(
            maxlen=config.CHART_TEST_DIAGNOSTIC_LINES
        )
        self._start_timer = QTimer(self)
        self._start_timer.setSingleShot(True)
        self._start_timer.timeout.connect(self._on_start_timeout)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._on_stop_grace_timeout)

    # ------------------------------------------------------------ 只读状态
    @property
    def state(self) -> str:
        return self._state

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self._state, self._state)

    @property
    def is_active(self) -> bool:
        return self._state != STATE_IDLE

    @property
    def active_rate(self) -> Optional[float]:
        """当前测试实例的启动倍速；空闲时为 None。"""
        return self._active_rate

    @property
    def session_directory(self) -> Optional[str]:
        return self._session.directory if self._session is not None else None

    # ------------------------------------------------------------ 对外操作
    def submit(self, request: ChartTestRequest, program: str) -> None:
        """提交一次启动请求。

        已有测试实例时先结束旧实例，并在旧实例确认退出后才写入并启动本次会话；
        等待期间再次提交会替换尚未启动的请求。
        """
        if self._closed:
            return
        if self._process is None:
            self._launch(request, program)
            return
        self._pending = (request, program)
        if self._state != STATE_STOPPING:
            self._begin_stop("restart")

    def shutdown(self) -> None:
        """编辑器关闭时终止自己拥有的测试进程并回收当前会话。"""
        self._closed = True
        self._start_timer.stop()
        self._kill_timer.stop()
        self._pending = None
        process = self._process
        self._process = None
        if process is not None:
            try:
                process.blockSignals(True)
            except RuntimeError:
                process = None
            if process is not None:
                try:
                    if process.state() != QProcess.ProcessState.NotRunning:
                        process.terminate()
                        if not process.waitForFinished(300):
                            process.kill()
                            process.waitForFinished(1500)
                except RuntimeError:
                    pass
                process.deleteLater()
        self._cleanup_session()
        self._active_rate = None
        self._stop_intent = None
        self._protocol_error = None
        self._state = STATE_IDLE

    # ------------------------------------------------------------ 状态切换
    def _set_state(self, state: str) -> None:
        if self._state == state:
            return
        self._state = state
        self.state_changed.emit()

    def _cleanup_session(self) -> None:
        session = self._session
        self._session = None
        if session is not None:
            session.cleanup()

    # ------------------------------------------------------------ 启动
    def _launch(self, request: ChartTestRequest, program: str) -> None:
        if self._closed:
            return
        ok, problem = validate_player_program(program)
        if not ok:
            self._set_state(STATE_IDLE)
            self.status_message.emit("测试未启动")
            self.setup_message.emit("无法测试谱面", problem)
            return
        try:
            session = create_chart_test_session(request)
        except ChartTestError as exc:
            self._set_state(STATE_IDLE)
            self.status_message.emit("测试未启动")
            self.error_message.emit("无法测试谱面", str(exc))
            return

        self._session = session
        self._protocol_error = None
        self._stop_intent = None
        self._active_rate = float(request.rate)
        self._diagnostics.clear()
        self._out_buffer.clear()
        self._err_buffer.clear()
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.finished.connect(
            lambda code, status, p=process: self._on_process_finished(p, code, status)
        )
        process.errorOccurred.connect(
            lambda error, p=process: self._on_process_error(p, error)
        )
        process.readyReadStandardOutput.connect(
            lambda p=process: self._on_ready_read(p, False)
        )
        process.readyReadStandardError.connect(
            lambda p=process: self._on_ready_read(p, True)
        )
        self._process = process
        self._set_state(STATE_STARTING)
        self.status_message.emit("正在启动测试…")
        arguments = ["--", f"{config.CHART_TEST_ARGUMENT_PREFIX}{session.manifest_path}"]
        process.start(program, arguments)
        if self._process is not process:
            # start 失败等事件可能同步派发，并已经完成清理或转入下一次启动。
            return
        self._start_timer.start(
            max(1, int(round(config.CHART_TEST_START_TIMEOUT_SECONDS * 1000)))
        )

    # ------------------------------------------------------------ 输出与握手
    def _on_ready_read(self, process: QProcess, is_error: bool) -> None:
        if process is not self._process or self._closed:
            return
        data = (
            process.readAllStandardError()
            if is_error
            else process.readAllStandardOutput()
        )
        self._consume_output(process, bytes(data), is_error)

    def _consume_output(self, process: QProcess, data: bytes, is_error: bool) -> None:
        if process is not self._process:
            return
        buffer = self._err_buffer if is_error else self._out_buffer
        buffer.extend(data)
        while True:
            index = buffer.find(b"\n")
            if index < 0:
                break
            line = bytes(buffer[:index]).rstrip(b"\r")
            del buffer[: index + 1]
            self._handle_output_line(line.decode("utf-8", "replace"), is_error)
        limit = config.CHART_TEST_LINE_BUFFER_LIMIT
        if len(buffer) > limit:
            del buffer[: len(buffer) - limit]

    def _flush_stream(self, is_error: bool) -> None:
        buffer = self._err_buffer if is_error else self._out_buffer
        if not buffer:
            return
        line = bytes(buffer).rstrip(b"\r\n")
        buffer.clear()
        if line:
            self._handle_output_line(line.decode("utf-8", "replace"), is_error)

    def _handle_output_line(self, line: str, is_error: bool) -> None:
        text = line.strip()
        if not text:
            return
        tokens = text.split(maxsplit=3)
        head = tokens[0] if tokens else ""
        version = str(config.CHART_TEST_PROTOCOL_VERSION)
        if not is_error and head == "INFALSUS_CHART_TEST_READY":
            if len(tokens) == 2 and tokens[1] == version:
                self._handle_ready_line()
                return
        elif is_error and head == config.CHART_TEST_ERROR_PREFIX:
            if len(tokens) >= 2 and tokens[1] == version:
                code = tokens[2] if len(tokens) > 2 else ""
                reason = tokens[3].strip() if len(tokens) > 3 else ""
                self._handle_protocol_error_line(code, reason)
            else:
                bad_version = tokens[1] if len(tokens) > 1 else "（缺失）"
                self._handle_protocol_error_line(
                    "", f"不支持的测试协议版本：{bad_version}"
                )
            return
        self._remember_diagnostic(("[stderr] " if is_error else "[stdout] ") + text)

    def _handle_ready_line(self) -> None:
        if self._closed or self._state != STATE_STARTING or self._process is None:
            return
        self._start_timer.stop()
        self._set_state(STATE_RUNNING)
        self.status_message.emit("测试进行中")

    def _handle_protocol_error_line(self, code: str, reason: str) -> None:
        if self._closed or self._state != STATE_STARTING or self._process is None:
            return
        if self._protocol_error is not None:
            return
        self._protocol_error = (code, reason)
        self._start_timer.stop()
        self._begin_stop("error")

    def _remember_diagnostic(self, line: str) -> None:
        text = line.rstrip()
        if not text:
            return
        if len(text) > 1000:
            text = text[:1000] + "…"
        self._diagnostics.append(text)

    def _diagnostics_text(self) -> str:
        text = "\n".join(self._diagnostics)
        limit = config.CHART_TEST_DIAGNOSTIC_CHARS
        if len(text) > limit:
            text = "…" + text[-limit:]
        return text

    # ------------------------------------------------------------ 停止与超时
    def _begin_stop(self, intent: str) -> None:
        process = self._process
        if process is None:
            self._set_state(STATE_IDLE)
            return
        self._stop_intent = intent
        self._start_timer.stop()
        if self._state != STATE_STOPPING:
            self._set_state(STATE_STOPPING)
        if process.state() != QProcess.ProcessState.NotRunning:
            self._kill_timer.start(
                max(1, int(round(config.CHART_TEST_STOP_GRACE_SECONDS * 1000)))
            )
            process.terminate()

    def _on_stop_grace_timeout(self) -> None:
        if self._closed or self._state != STATE_STOPPING:
            return
        process = self._process
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()

    def _on_start_timeout(self) -> None:
        if self._closed or self._state != STATE_STARTING or self._process is None:
            return
        self._begin_stop("timeout")

    # ------------------------------------------------------------ 进程事件
    def _on_process_error(self, process: QProcess, error) -> None:
        if process is not self._process or self._closed:
            return
        if error == QProcess.ProcessError.FailedToStart:
            reason = process.errorString()
            program = process.program()
            intent = self._stop_intent
            self._start_timer.stop()
            self._kill_timer.stop()
            self._process = None
            self._cleanup_session()
            process.deleteLater()
            pending = self._pending
            self._pending = None
            self._stop_intent = None
            self._protocol_error = None
            self._active_rate = None
            if pending is not None:
                self._launch(*pending)
            else:
                self._set_state(STATE_IDLE)
            if intent != "restart":
                self.status_message.emit("无法启动播放器")
                self.setup_message.emit(
                    "无法启动播放器",
                    f"播放器程序无法启动：{reason}\n程序：{program}",
                )
            return
        if error == QProcess.ProcessError.Crashed:
            self._remember_diagnostic(
                f"[QProcess] 进程崩溃信号：{process.errorString()}"
            )
            return
        self._remember_diagnostic(f"[QProcess] {process.errorString()}")

    def _on_process_finished(self, process: QProcess, exit_code: int, exit_status) -> None:
        if process is not self._process:
            process.deleteLater()
            return
        # 排空管道里尚未读取的字节和没有换行的最后一行，再做状态判定。
        self._consume_output(process, bytes(process.readAllStandardOutput()), False)
        self._consume_output(process, bytes(process.readAllStandardError()), True)
        self._flush_stream(False)
        self._flush_stream(True)
        self._start_timer.stop()
        self._kill_timer.stop()
        state_before = self._state
        intent = self._stop_intent
        protocol_error = self._protocol_error
        diagnostics = self._diagnostics_text()
        self._process = None
        self._cleanup_session()
        self._stop_intent = None
        self._protocol_error = None
        self._active_rate = None
        process.deleteLater()
        pending = self._pending
        self._pending = None
        if pending is not None:
            self._launch(*pending)
        else:
            self._set_state(STATE_IDLE)
        self._report_exit(
            state_before,
            intent,
            protocol_error,
            exit_code,
            exit_status,
            diagnostics,
        )

    # ------------------------------------------------------------ 退出反馈
    def _report_exit(
        self,
        state_before: str,
        intent: Optional[str],
        protocol_error: Optional[Tuple[str, str]],
        exit_code: int,
        exit_status,
        diagnostics: str,
    ) -> None:
        if self._closed:
            return
        if intent == "restart":
            return
        if intent == "error":
            self.status_message.emit("测试启动失败")
            self.error_message.emit(
                "测试启动失败",
                self._protocol_error_text(protocol_error, exit_code, diagnostics),
            )
            return
        if intent == "timeout":
            self.status_message.emit("测试启动失败")
            self.setup_message.emit(
                "测试启动超时",
                f"等待 {config.CHART_TEST_START_TIMEOUT_SECONDS:g} 秒仍未收到播放器的测试就绪信号。\n"
                "播放器可能不支持测试协议，或启动超时。",
            )
            return
        if state_before == STATE_RUNNING:
            if exit_status == QProcess.ExitStatus.NormalExit and exit_code == 0:
                self.status_message.emit("测试已结束")
            else:
                self.status_message.emit("播放器异常退出")
                self.error_message.emit(
                    "播放器异常退出",
                    self._abnormal_exit_text(exit_code, exit_status, diagnostics),
                )
            return
        if state_before == STATE_STARTING:
            self.status_message.emit("测试启动失败")
            self.error_message.emit(
                "测试启动失败",
                self._early_exit_text(exit_code, exit_status, diagnostics),
            )
            return

    def _protocol_error_text(
        self,
        protocol_error: Optional[Tuple[str, str]],
        exit_code: int,
        diagnostics: str,
    ) -> str:
        code, reason = protocol_error or ("", "")
        lines = ["播放器拒绝了测试启动请求。"]
        if code:
            lines.append(f"错误码：{code}")
        if reason:
            lines.append(f"原因：{reason}")
        else:
            lines.append("原因：播放器未提供错误原因。")
        if exit_code:
            lines.append(f"退出码：{exit_code}")
        if diagnostics:
            lines.extend(["", "诊断输出：", diagnostics])
        return "\n".join(lines)

    def _abnormal_exit_text(self, exit_code: int, exit_status, diagnostics: str) -> str:
        lines = [
            "播放器在测试进行期间异常退出。",
            f"退出码：{exit_code}",
        ]
        if exit_status == QProcess.ExitStatus.CrashExit:
            lines.append("退出方式：进程崩溃")
        elif exit_code != 0:
            lines.append("退出方式：非零退出")
        if diagnostics:
            lines.extend(["", "诊断输出：", diagnostics])
        return "\n".join(lines)

    def _early_exit_text(self, exit_code: int, exit_status, diagnostics: str) -> str:
        lines = [f"播放器在进入测试前退出（退出码 {exit_code}）。"]
        if exit_status == QProcess.ExitStatus.CrashExit:
            lines.append("退出方式：进程崩溃")
        elif exit_code == 0:
            lines.append("未收到测试就绪信号，退出码 0 不视为测试完成。")
        if diagnostics:
            lines.extend(["", "诊断输出：", diagnostics])
        return "\n".join(lines)
