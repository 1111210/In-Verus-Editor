"""PCM 时间伸缩、音效窗口辅助与离线分析样本解码。"""

from __future__ import annotations

import bisect
import os
from typing import Optional, Tuple

import config
from .deps import _NP, _PYGAME, _ensure_mixer, _init_mixer
from .formats import audio_file_sample_rate

# 时间伸缩参数
STRETCH_FRAME = 2048          # 每帧样本数（约 46ms @44.1kHz）
STRETCH_OVERLAP = 4           # 75% 重叠
# 一个窗口覆盖多少输出音频（原始窗口 = 这个值 × rate）。
# 通道只支持一个排队块（见 StretchedSoundBackend.poll），所以窗口取长一点：
# 8 秒的余量足够 16ms 的 tick 从容补窗口，单次重采样也只有 ~15ms。
STRETCH_TARGET_OUTPUT_MS = 8_000.0
# 源窗口下限：极慢倍速下也至少给插值这么多样本（否则一次插值的跨度太大）
STRETCH_SOURCE_MIN_MS = 250.0
STRETCH_WINDOW_MAX_MS = 8_000.0   # 源窗口上限

# 音效混音时向窗口起点左侧回看的余量（毫秒）：音效不参与时间伸缩，
# 长度固定（编辑器当前是 45ms 的“滴”声），取 100ms 留足余量，
# 保证跨窗口边界的音效尾巴也能接着混完（见 StretchedSoundBackend._mix_effects）
EFFECT_TAIL_MS = 100.0


def stretch_window_ms(rate: float) -> float:
    """一个窗口覆盖多少源音频：按“输出约 8 秒”换算，再取源窗口下限。"""
    return min(
        STRETCH_WINDOW_MAX_MS,
        max(STRETCH_SOURCE_MIN_MS, STRETCH_TARGET_OUTPUT_MS * max(0.0, float(rate))),
    )


def _events_in_range(events, start_ms: float, stop_ms: float) -> list:
    """取出 (start_ms, stop_ms) 之间的音效（events 已按时刻排序）。"""
    result = []
    first = bisect.bisect_right(events, start_ms, key=lambda item: item[0])
    for index in range(first, len(events)):
        item = events[index]
        if item[0] >= stop_ms:
            break
        result.append(item)
    return result


def time_stretch(
    samples,
    rate: float,
    frame: int = STRETCH_FRAME,
    overlap: int = STRETCH_OVERLAP,
    search: int = 64,
    probe: int = 256,
):
    """把 PCM 样本按 1/rate 拉长（rate < 1 变慢、音调随之变低）。

    实现是线性插值重采样 —— 等价于“把采样率按 rate 倍降低后再按原速播放”：
    慢放 0.5x 时长度翻倍、频率减半。比 WSOLA 便宜得多（一次 O(n) 查表），
    单个窗口的合成开销为几毫秒，不需要相似度搜索。
    """
    if _NP is None:  # pragma: no cover - 无 numpy 时直接原样返回
        return samples
    np = _NP
    rate = max(config.RATE_MIN, float(rate))
    if abs(rate - 1.0) < 1e-6:
        return samples
    data = np.asarray(samples)
    squeeze = False
    if data.ndim == 1:
        data = data.reshape(-1, 1)
        squeeze = True
    total = data.shape[0]
    if total < 2:
        return samples
    # 采样位置 = 0, rate, 2*rate, ...（rate<1 时样本被拉开 -> 变慢变低）
    out_len = max(1, int(round(total / rate)))
    index = np.arange(out_len, dtype=np.float32) * rate
    low = np.floor(index).astype(np.int64)
    frac = (index - low)[:, None].astype(np.float32)
    np.clip(low, 0, total - 2, out=low)
    left = data[low].astype(np.float32)
    right = data[low + 1].astype(np.float32)
    out = left + (right - left) * frac
    result = out[:, 0] if squeeze else out
    if data.dtype == np.int16:
        return np.clip(result, -32768, 32767).astype(np.int16)
    return result.astype(data.dtype)


def load_analysis_samples(path: str) -> Optional[Tuple[object, int]]:
    """把整首音频按原始采样率解码成 float32 样本，供离线 BPM 分析使用。

    会按文件头解析出的原生采样率初始化 mixer，避免 SDL 重采样改变时长；
    单声道返回一维数组，多声道保留 (帧, 声道) 形状，不做声道平均。
    返回 (samples, sample_rate)。pygame 不可用或文件不存在时返回 None；
    无法按已知的原始采样率解码时抛出 RuntimeError。
    """
    if _PYGAME is None or _NP is None:
        return None
    if not os.path.isfile(path):
        return None
    _ensure_mixer()
    info = _PYGAME.mixer.get_init()
    current = int(info[0]) if info else None
    native = audio_file_sample_rate(path)
    if native and current and int(native) != int(current):
        # 用文件头里解析出的原生采样率重新初始化，避免 SDL 的 48k↔44.1k
        # 重采样改变时长（约 0.05%～0.09%），否则 BPM 会出现缓慢漂移。
        try:
            _init_mixer(int(native))
        except Exception:
            pass
    info = _PYGAME.mixer.get_init()
    actual_rate = int(info[0]) if info else None
    if native and actual_rate and int(native) != actual_rate:
        raise RuntimeError(
            f"无法按原始采样率 {int(native)} Hz 解码音频（当前 mixer 为 {actual_rate} Hz）"
        )
    sound = _PYGAME.mixer.Sound(path)
    try:
        sndarray = getattr(_PYGAME, "sndarray", None)
        if sndarray is None:  # pygame 的 sndarray 是独立子模块
            import pygame.sndarray as sndarray  # type: ignore
        raw = sndarray.samples(sound)
        data = _NP.array(raw, copy=True)
    finally:
        del sound
    scale = 1.0
    if data.dtype.kind == "i":
        scale = float(max(_NP.iinfo(data.dtype).max, 1))
    data = data.astype(_NP.float32)
    if scale != 1.0:
        data /= scale
    rate = int(_PYGAME.mixer.get_init()[0])
    return _NP.ascontiguousarray(data), rate
