"""测试谱面：冻结编辑器状态，生成测试会话的快照、启动清单与临时目录。

本模块只依赖标准库与数据层，不接触 Qt。触发测试时先调用
``freeze_chart_test_request`` 取得不可变输入；待旧测试进程确认退出后，再调用
``create_chart_test_session`` 写盘，随后把清单路径交给播放器。
"""

from __future__ import annotations

import json
import math
import os
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import config
from model.audio_file import audio_file_problem, resolve_audio_path
from model.chart import Chart


class ChartTestError(RuntimeError):
    """测试会话无法生成，或播放器程序不可用。"""


@dataclass(frozen=True)
class ChartTestRequest:
    """触发测试时冻结的输入：标准谱面 JSON 文本、起点秒数与编辑器播放倍速。"""

    chart_json: str
    start_sec: float
    rate: float
    beat: float


@dataclass(frozen=True)
class ChartTestSession:
    """已经写入临时目录的一次测试会话。"""

    directory: str
    chart_path: str
    manifest_path: str
    start_sec: float
    rate: float

    def cleanup(self) -> None:
        """删除本次会话的临时目录；目录名不含专用前缀时不做删除。"""
        remove_chart_test_session(self.directory)


def validate_player_program(program: object) -> Tuple[bool, str]:
    """启动前检查播放器程序路径；返回 (是否可用, 不可用原因)。

    只检查本机绝对路径与可执行文件类型，真正的可启动性由进程启动结果确认。
    """
    path = str(program or "").strip()
    if not path:
        return False, "尚未配置播放器程序。请在「编辑器设置 → 测试谱面」中选择播放器程序。"
    if not os.path.isabs(path):
        return False, f"播放器程序路径必须是绝对路径：{path}"
    if not os.path.isfile(path):
        return False, f"播放器程序不存在：{path}"
    if os.name == "nt":
        # 批处理会经 cmd.exe 解析参数，不能作为独立参数传给测试协议。
        if os.path.splitext(path)[1].lower() not in (".exe", ".com"):
            return False, f"播放器程序不是可执行文件（.exe）：{path}"
    elif not os.access(path, os.X_OK):
        return False, f"播放器程序不可执行：{path}"
    return True, ""


def _resolve_test_audio(chart: Chart, chart_path: Optional[str]) -> Optional[str]:
    """按编辑器的音频解析规则定位已声明的音频并检查可读性。

    返回源音频的绝对路径；谱面未声明音频时返回 None。
    """
    declared = str(chart.metadata.audio_file or "").strip()
    if not declared:
        return None
    source = resolve_audio_path(declared, chart_path)
    if source is None:
        raise ChartTestError(
            f"音频不可用：找不到谱面声明的音频文件「{declared}」。\n未启动测试。"
        )
    problem = audio_file_problem(source)
    if problem is not None:
        raise ChartTestError(f"音频不可用：{source}\n{problem}\n未启动测试。")
    return source


def freeze_chart_test_request(
    chart: Chart,
    chart_path: Optional[str],
    beat: float,
    rate: float,
) -> ChartTestRequest:
    """按当前内存谱面、判定线与编辑器播放倍速生成不可变的测试输入。

    只读谱面与音频解析结果，不修改谱面、文档路径、脏标记或撤销栈。快照中的
    ``metadata.audio_file`` 写为源音频的绝对路径，原谱面保持不变。
    """
    source_audio = _resolve_test_audio(chart, chart_path)
    try:
        data = chart.to_dict()
    except Exception as exc:  # pragma: no cover - 依赖异常的数据
        raise ChartTestError(f"无法生成谱面快照：{exc}\n未启动测试。") from exc
    if source_audio is not None:
        metadata = data.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
            data["metadata"] = metadata
        metadata["audio_file"] = source_audio
    try:
        chart_json = (
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        )
    except (TypeError, ValueError) as exc:
        raise ChartTestError(f"无法生成谱面快照：{exc}\n未启动测试。") from exc

    touched_beat = float(beat)
    try:
        start_sec = float(chart.timing.beat_to_song_ms(touched_beat)) / 1000.0
    except (TypeError, ValueError) as exc:
        raise ChartTestError(f"无法计算测试起点：{exc}\n未启动测试。") from exc
    if not math.isfinite(start_sec):
        raise ChartTestError("无法计算测试起点：判定线位置不是有效数字。\n未启动测试。")
    if start_sec <= 0.0:
        start_sec = 0.0
    try:
        frozen_rate = config.clamp_rate(rate)
    except (TypeError, ValueError) as exc:
        raise ChartTestError(f"无法读取编辑器播放倍速：{exc}\n未启动测试。") from exc
    return ChartTestRequest(
        chart_json=chart_json,
        start_sec=start_sec,
        rate=frozen_rate,
        beat=touched_beat,
    )


def _write_utf8(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _make_session_directory() -> str:
    """在系统临时区创建带专用前缀的唯一目录。

    使用普通目录权限创建：``tempfile.mkdtemp`` 在部分 Windows 环境下生成的
    私有目录可能无法被当前进程再次打开。
    """
    root = tempfile.gettempdir()
    for _ in range(100):
        path = os.path.join(
            root, config.CHART_TEST_SESSION_PREFIX + secrets.token_hex(8)
        )
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        return os.path.abspath(path)
    raise OSError("无法生成唯一的测试会话目录")


def create_chart_test_session(request: ChartTestRequest) -> ChartTestSession:
    """把冻结的测试输入写入新的临时会话目录。

    目录位于系统临时区并带专用前缀；快照与清单使用 UTF-8。任何写入失败都会
    删除本次目录并抛出 ChartTestError，不留下可被启动的半成品。
    """
    try:
        directory = _make_session_directory()
    except OSError as exc:
        raise ChartTestError(f"无法创建测试会话目录：{exc}\n未启动测试。") from exc
    chart_path = os.path.join(directory, config.CHART_TEST_CHART_FILENAME)
    manifest_path = os.path.join(directory, config.CHART_TEST_MANIFEST_FILENAME)
    manifest = {
        "protocol": config.CHART_TEST_PROTOCOL_VERSION,
        "chart": chart_path,
        "start_sec": float(request.start_sec),
        "rate": float(request.rate),
    }
    try:
        _write_utf8(chart_path, request.chart_json)
        manifest_text = (
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        )
        _write_utf8(manifest_path, manifest_text)
    except Exception as exc:
        remove_chart_test_session(directory)
        raise ChartTestError(f"无法写入测试会话：{exc}\n未启动测试。") from exc
    return ChartTestSession(
        directory=directory,
        chart_path=chart_path,
        manifest_path=manifest_path,
        start_sec=float(request.start_sec),
        rate=float(request.rate),
    )


def remove_chart_test_session(directory: str) -> None:
    """删除带测试会话前缀的临时目录；失败时留给下次启动时清理。"""
    try:
        path = os.path.abspath(directory)
        if not os.path.basename(os.path.normpath(path)).startswith(
            config.CHART_TEST_SESSION_PREFIX
        ):
            return
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        return


def cleanup_stale_sessions(max_age_seconds: Optional[float] = None) -> int:
    """清理系统临时区中超过年龄阈值的测试会话目录，返回尝试删除的数量。

    只处理带编辑器专用前缀的目录；年龄阈值保护其它正在运行的编辑器实例
    的新会话，不能读取的目录原样跳过。
    """
    if max_age_seconds is None:
        max_age_seconds = config.CHART_TEST_STALE_SESSION_SECONDS
    try:
        entries = list(os.scandir(tempfile.gettempdir()))
    except OSError:
        return 0
    removed = 0
    now = time.time()
    for entry in entries:
        try:
            if not entry.name.startswith(config.CHART_TEST_SESSION_PREFIX):
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            if now - entry.stat(follow_symlinks=False).st_mtime < float(max_age_seconds):
                continue
        except OSError:
            continue
        shutil.rmtree(entry.path, ignore_errors=True)
        removed += 1
    return removed
