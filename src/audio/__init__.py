"""音频后端与播放门面。

实现按职责拆在 deps、formats、pcm、backends、player 子模块中；
原有的公开名称继续从本包导出。
"""

from __future__ import annotations

from .backends import PygameBackend, SilentBackend, StretchedSoundBackend
from .deps import (
    STRETCH_AVAILABLE,
    audio_backend_name,
    audio_backend_state,
    audio_setup_hint,
    audio_silent_reason,
)
from .formats import audio_file_sample_rate
from .pcm import (
    EFFECT_TAIL_MS,
    STRETCH_FRAME,
    STRETCH_OVERLAP,
    STRETCH_SOURCE_MIN_MS,
    STRETCH_TARGET_OUTPUT_MS,
    STRETCH_WINDOW_MAX_MS,
    load_analysis_samples,
    stretch_window_ms,
    time_stretch,
)
from .player import AudioPlayer

__all__ = [
    "AudioPlayer",
    "EFFECT_TAIL_MS",
    "PygameBackend",
    "STRETCH_AVAILABLE",
    "STRETCH_FRAME",
    "STRETCH_OVERLAP",
    "STRETCH_SOURCE_MIN_MS",
    "STRETCH_TARGET_OUTPUT_MS",
    "STRETCH_WINDOW_MAX_MS",
    "SilentBackend",
    "StretchedSoundBackend",
    "audio_backend_name",
    "audio_backend_state",
    "audio_file_sample_rate",
    "audio_setup_hint",
    "audio_silent_reason",
    "load_analysis_samples",
    "stretch_window_ms",
    "time_stretch",
]
