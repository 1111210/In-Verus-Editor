"""音频可选依赖、设备状态与 mixer 初始化。"""

from __future__ import annotations

import sys
from typing import Optional, Tuple

_PYGAME = None
_PYGAME_ERROR: Optional[str] = None
_MIXER_ERROR: Optional[str] = None
"""pygame 装了但音频设备打不开时的原因（用于区分解释器问题与设备问题）。"""
try:  # pragma: no cover - 依赖运行环境
    import pygame  # type: ignore

    _PYGAME = pygame
except Exception as exc:  # pragma: no cover
    _PYGAME_ERROR = str(exc)
    _PYGAME = None

_NP = None
try:  # pragma: no cover - 依赖运行环境
    import numpy as _numpy  # type: ignore

    _NP = _numpy
except Exception:  # pragma: no cover
    _NP = None

STRETCH_AVAILABLE = _PYGAME is not None and _NP is not None


def set_mixer_error(error: Optional[str]) -> None:
    """设置最近一次 mixer 设备错误；状态查询函数直接读取该模块状态。"""
    global _MIXER_ERROR
    _MIXER_ERROR = error


def audio_backend_name() -> str:
    if _PYGAME is None:
        return "silent"
    if STRETCH_AVAILABLE:
        return "pygame.mixer + resample"
    return "pygame.mixer"


def audio_setup_hint() -> str:
    """音频不可用时给用户一条能照着做的提示（正常情况返回空串）。"""
    if _PYGAME is None:
        detail = f"（{_PYGAME_ERROR}）" if _PYGAME_ERROR else ""
        return (
            f"未检测到 pygame{detail}：执行 pip install -r requirements.txt；"
            f"当前解释器：{sys.executable}"
        )
    if _MIXER_ERROR:
        return (
            f"pygame 已安装，但音频设备打不开（{_MIXER_ERROR}）："
            f"请检查系统输出设备，或关闭独占声卡的软件；"
            f"当前解释器：{sys.executable}"
        )
    return ""


def audio_backend_state() -> str:
    """音频状态：ok / missing（没 pygame）/ device（设备打不开）。"""
    if _PYGAME is None:
        return "missing"
    if _MIXER_ERROR:
        return "device"
    return "ok"


def _silent_reason() -> str:
    """静音回退的原因（给人看的一句话）。"""
    state = audio_backend_state()
    if state == "missing":
        return "未安装 pygame"
    if state == "device":
        return "音频设备不可用"
    return "未使用音频后端"


def audio_silent_reason() -> str:
    """对外：静音时的一句话原因（可用时为空串）。"""
    return "" if audio_backend_state() == "ok" else _silent_reason()


def _init_mixer(rate: int) -> Tuple[int, int, int]:
    """按指定采样率重新初始化 mixer；返回实际格式（Hz、位深、声道）。"""
    assert _PYGAME is not None
    _PYGAME.mixer.quit()
    _PYGAME.mixer.init(frequency=int(rate), size=-16, channels=2, buffer=1024)
    info = _PYGAME.mixer.get_init()
    if info is None:
        raise RuntimeError("pygame.mixer 初始化失败")
    try:
        # 0 号通道留给歌曲（拉伸后端固定用它），节拍音等自动选空闲通道，
        # 避免“滴”声把正在播放的歌曲顶掉
        _PYGAME.mixer.set_reserved(1)
    except Exception:  # pragma: no cover - 老版本 pygame
        pass
    return int(info[0]), int(info[1]), int(info[2])


def _ensure_mixer() -> Tuple[int, int, int]:
    """确保 mixer 已初始化（sndarray 需要已知格式）。"""
    assert _PYGAME is not None
    info = _PYGAME.mixer.get_init()
    if info is None:
        try:
            return _init_mixer(44100)
        except Exception:
            _PYGAME.mixer.quit()
            return _init_mixer(44100)
    return int(info[0]), int(info[1]), int(info[2])
