"""在独立工作进程中调用插件，提供超时、取消和错误详情。"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import config

from .errors import PluginCancelled, PluginError, STAGE_EXECUTION
from .manifest import FunctionSpec, LoadedPlugin


_DETAIL_LIMIT = 12000
ENV_PLUGIN_TEMP_DIR = "INFALSUS_PLUGIN_TEMP_DIR"


@contextmanager
def _plugin_temp_directory() -> Iterator[Path]:
    """创建普通权限的独立临时目录，并确保正常结束后删除。

    可通过 ``INFALSUS_PLUGIN_TEMP_DIR`` 指定基目录。清理失败时，原本没有异常的
    情况会抛出错误；已有插件异常时把清理失败并入该异常信息，避免掩盖原始错误。
    """

    override = os.environ.get(ENV_PLUGIN_TEMP_DIR)
    base = Path(override).resolve() if override else Path(tempfile.gettempdir())
    if override:
        base.mkdir(parents=True, exist_ok=True)
    folder: Optional[Path] = None
    for _ in range(10):
        candidate = base / f"inverus-plugin-{secrets.token_hex(4)}"
        try:
            # Windows 的 0o700 会生成仅 OWNER RIGHTS 的受限 ACL；普通目录
            # 已位于用户临时目录内，使用继承权限更便于调用方正常清理。
            if os.name == "nt":
                candidate.mkdir()
            else:
                candidate.mkdir(mode=0o700)
            folder = candidate
            break
        except FileExistsError:
            continue
    if folder is None:
        raise OSError(f"无法在临时目录中创建插件工作目录：{base}")
    primary: Optional[BaseException] = None
    try:
        yield folder
    except BaseException as exc:
        primary = exc
        raise
    finally:
        failure = _remove_plugin_temp_directory(folder)
        if failure is not None:
            cleanup_error, cleanup_traceback = failure
            cleanup_details = (
                f"无法清理插件临时工作目录：{folder}\n"
                f"{cleanup_traceback}"
            )
            if primary is None:
                raise _error("插件临时工作目录清理失败。", cleanup_details) from cleanup_error
            if isinstance(primary, PluginError):
                primary.message = (
                    f"{primary.message}；临时目录清理失败：{cleanup_error}"
                )
                primary.details = (
                    f"{primary.details}\n\n{cleanup_details}".strip()
                )
            else:
                primary_message = str(primary) or type(primary).__name__
                original_details = "".join(
                    traceback.format_exception(
                        type(primary), primary, primary.__traceback__
                    )
                )
                raise _error(
                    f"插件执行中断，且临时目录清理失败：{primary_message}；{cleanup_error}",
                    f"{original_details}\n{cleanup_details}",
                ) from primary


def _remove_plugin_temp_directory(
    folder: Path,
) -> Optional[tuple[OSError, str]]:
    """重试删除临时目录；失败时返回异常及堆栈，不静默忽略。"""

    last_error: Optional[OSError] = None
    last_traceback = ""
    for attempt in range(5):
        try:
            shutil.rmtree(folder)
            return None
        except FileNotFoundError:
            return None
        except OSError as exc:
            last_error = exc
            last_traceback = traceback.format_exc()
            if attempt < 4:
                time.sleep(0.05 * (attempt + 1))
    return (last_error, last_traceback) if last_error is not None else None


def _truncate(text: str, limit: int = _DETAIL_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，原长度 {len(text)} 字符）"


def _error(message: str, details: str = "") -> PluginError:
    return PluginError(STAGE_EXECUTION, message, details)


def _worker_command(request_path: str, response_path: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--plugin-worker", request_path, response_path]
    return [
        sys.executable,
        "-B",
        "-m",
        "plugin_system.worker",
        request_path,
        response_path,
    ]


def _worker_environment() -> dict[str, str]:
    env = dict(os.environ)
    source_root = str(Path(__file__).resolve().parent.parent)
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = source_root + (os.pathsep + previous if previous else "")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _stop_process(proc: subprocess.Popen) -> Optional[str]:
    """结束工作进程；成功返回 None，无法确认退出时返回具体原因。"""

    if proc.poll() is not None:
        return None
    try:
        proc.kill()
    except OSError as exc:
        if proc.poll() is not None:
            return None
        return f"无法结束插件工作进程：{exc}"
    try:
        proc.wait(timeout=3.0)
        return None
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()
        proc.wait(timeout=2.0)
        return None
    except OSError as exc:
        if proc.poll() is not None:
            return None
        return f"插件工作进程未退出，且再次结束失败：{exc}"
    except subprocess.TimeoutExpired:
        return "插件工作进程在结束后仍未退出。"


def _read_stderr(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"<无法读取工作进程错误输出：{exc}>"


def _crash_details(returncode: Optional[int], stderr: str) -> str:
    lines = [f"工作进程退出码：{returncode}"]
    if stderr.strip():
        lines.extend(("", "工作进程错误输出：", stderr.rstrip()))
    return _truncate("\n".join(lines))


def invoke_plugin(
    plugin: LoadedPlugin,
    function: FunctionSpec,
    snapshot: Mapping[str, Any],
    params: Mapping[str, Any],
    *,
    timeout: float = config.PLUGIN_TIMEOUT_SECONDS,
    cancel_event: Optional[threading.Event] = None,
) -> Any:
    """启动一次性工作进程调用处理函数，返回未检查的 changes 数据。

    调用方取消时抛出 ``PluginCancelled``；插件异常、协议错误或超时抛出带详情的
    ``PluginError``。返回值仍需由 ``prepare_changes`` 检查后才能写回文档。
    """

    if timeout <= 0:
        raise ValueError("插件超时时间必须大于 0。")
    with _plugin_temp_directory() as folder:
        request_path = folder / "request.json"
        response_path = folder / "response.json"
        stderr_path = folder / "stderr.txt"
        request = {
            "api_version": plugin.manifest.api_version,
            "plugin_dir": plugin.directory,
            "entry": plugin.manifest.entry,
            "handler": function.handler,
            "snapshot": snapshot,
            "params": dict(params),
        }
        try:
            with request_path.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(request, handle, ensure_ascii=False, allow_nan=False)
        except (OSError, TypeError, ValueError) as exc:
            raise _error(f"无法生成插件请求：{exc}", traceback.format_exc()) from exc

        command = _worker_command(str(request_path), str(response_path))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        started = time.monotonic()
        with stderr_path.open("wb") as stderr_file:
            try:
                proc = subprocess.Popen(
                    command,
                    cwd=plugin.directory,
                    env=_worker_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    creationflags=creationflags,
                )
            except OSError as exc:
                raise _error(f"无法启动插件进程：{exc}", traceback.format_exc()) from exc
            try:
                while proc.poll() is None:
                    if cancel_event is not None and cancel_event.is_set():
                        problem = _stop_process(proc)
                        if problem:
                            raise _error(
                                "取消插件时无法结束工作进程。",
                                _crash_details(proc.returncode, _read_stderr(stderr_path))
                                + "\n"
                                + problem,
                            )
                        raise PluginCancelled()
                    if time.monotonic() - started > timeout:
                        problem = _stop_process(proc)
                        stderr = _read_stderr(stderr_path)
                        if problem:
                            raise _error(
                                f"插件执行超时（{timeout:g} 秒），且无法结束工作进程。",
                                _crash_details(proc.returncode, stderr)
                                + "\n"
                                + problem,
                            )
                        raise _error(
                            f"插件执行超时（{timeout:g} 秒）。",
                            _crash_details(proc.returncode, stderr),
                        )
                    time.sleep(0.02)
                returncode = proc.returncode
            finally:
                if proc.poll() is None:
                    problem = _stop_process(proc)
                    if problem:
                        active = sys.exc_info()[1]
                        if active is None:
                            raise _error(
                                "无法结束插件工作进程。",
                                _crash_details(proc.returncode, _read_stderr(stderr_path))
                                + "\n"
                                + problem,
                            )
                        if isinstance(active, PluginError):
                            active.message = (
                                f"{active.message}；无法确认工作进程已结束：{problem}"
                            )
                        else:
                            active_details = "".join(
                                traceback.format_exception(
                                    type(active), active, active.__traceback__
                                )
                            )
                            raise _error(
                                "插件执行中断，且无法结束工作进程。",
                                active_details
                                + "\n"
                                + problem
                                + "\n"
                                + _read_stderr(stderr_path),
                            ) from active

        stderr = _read_stderr(stderr_path)
        if not response_path.is_file():
            raise _error(
                "插件进程未返回结果。",
                _crash_details(returncode, stderr),
            )
        try:
            size = response_path.stat().st_size
        except OSError as exc:
            raise _error(f"无法读取插件结果：{exc}", traceback.format_exc()) from exc
        if size > config.PLUGIN_MAX_RESPONSE_BYTES:
            raise _error(
                f"插件返回结果超过 {config.PLUGIN_MAX_RESPONSE_BYTES} 字节上限。",
                f"结果大小：{size} 字节",
            )
        try:
            response = json.loads(response_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise _error(
                "插件进程返回了无法解析的结果。",
                _truncate(f"{traceback.format_exc()}\n\n{stderr}"),
            ) from exc
        if not isinstance(response, Mapping) or type(response.get("ok")) is not bool:
            raise _error(
                "插件进程返回了无法识别的协议数据。",
                _truncate(f"{response!r}\n\n{stderr}"),
            )
        if response["ok"] is False:
            error = response.get("error")
            if not isinstance(error, Mapping):
                error = {}
            error_type = str(error.get("type") or "插件异常")
            error_message = str(error.get("message") or "")
            summary = f"{error_type}: {error_message}" if error_message else error_type
            details = str(error.get("traceback") or "")
            if stderr.strip():
                details = f"{details}\n\n工作进程错误输出：\n{stderr}"
            raise _error(summary, _truncate(details))
        if "changes" not in response:
            raise _error("插件进程返回了不完整的响应。", _truncate(stderr))
        return response["changes"]
