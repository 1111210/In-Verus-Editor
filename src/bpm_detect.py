"""自动测定 BPM：onset 包络 + 频域谐波求和 + DP 拍点追踪 + 短窗相位 + 梳状强度。

流程：

* 直接使用原生采样率，按秒定义的窗长与帧移换算样本数，不重采样；
* 多声道在各频带的功率/能量域取平方和，避免波形相加造成反相抵消；
* 把整首歌压成 onset 包络（mel 谱通量，约 86 fps），减去 0.5 秒滑动均值；
* 各频段用局部中位数、局部尺度和锐度权重合成，不再使用固定频段权重；
* 一次 FFT 求包络的幅度谱，取 30..600 BPM 范围内的全部谱峰，做对数抛物插值；
* 对每个谱峰做谐波求和（f、2f、3f、4f 处谱峰相对频段中位数的平均倍率）作为谐波强度；
* 按谐波强度筛选前列候选，对每个候选跑动态规划拍点追踪（周期取该候选），
  再用最小二乘与梳状匹配细化，随后在平滑的高斯梳状相关度上做阻尼牛顿精修；
* 用短窗宽带能量包络和能量导数峰测相位，全曲匹配后做 Huber 稳健回归；
* 以最终 BPM 与相位生成梳状模板，与 onset 包络做最小二乘回归，
  以相关系数作为周期强度，供排序与显示；周期强度接近时优先较低 BPM，
  避免采样率或编码差异让两个速度级在排序上翻转。

只依赖 numpy，不依赖 GUI / pygame，便于无界面测试。

单位约定：包络帧率 fps = 采样率 / hop；偏移以毫秒表示，
含义与 `TimingMap.offset_ms` 一致，即第 0 拍对应的歌曲位置；
周期强度是 0..1 的相关系数，不是 BPM 正确性的概率。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

import config


class BpmDetectionError(RuntimeError):
    """无法给出可靠 BPM；异常消息可直接显示给用户。"""


@dataclass(frozen=True)
class BpmCandidate:
    """一个 BPM 候选：拍长、周期强度、相位偏移（毫秒）与频域谐波强度。

    ``score`` 是最终梳状模板与 onset 包络的最小二乘相关系数（0..1），
    只表示拍点是否贴近包络的周期性，不代表 BPM 一定正确。
    ``harmonic`` 是频域谐波强度，只用于候选过滤，不显示。
    """

    bpm: float
    score: float
    offset_ms: float
    harmonic: float = 0.0


def _mel_filterbank(
    sample_rate: int, n_fft: int, n_mels: int = 128
) -> Tuple[np.ndarray, np.ndarray]:
    """三角 mel 滤波器组；返回 (滤波器矩阵, 每个 mel 带的中心频率 Hz)。"""

    def hz_to_mel(freq: float) -> float:
        return 2595.0 * math.log10(1.0 + freq / 700.0)

    def mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    fmax = sample_rate / 2.0
    mels = np.linspace(hz_to_mel(0.0), hz_to_mel(fmax), n_mels + 2)
    hz = np.array([mel_to_hz(value) for value in mels])
    bins = np.floor((n_fft + 1) * hz / sample_rate).astype(int)
    bins = np.clip(bins, 0, n_fft // 2)
    filters = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for index in range(n_mels):
        low, center, high = int(bins[index]), int(bins[index + 1]), int(bins[index + 2])
        center = max(center, low + 1)
        high = max(high, center + 1)
        left = np.arange(low, center)
        right = np.arange(center, high)
        if len(left):
            filters[index, low:center] = (left - low) / float(center - low)
        if len(right):
            filters[index, center:high] = (high - right) / float(high - center)
    return filters, hz[1:-1]


def _band_flux(db: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """某一频段的谱通量（未归一化，单位是每帧的平均 dB 增量）。"""
    if not bool(mask.any()):
        return np.zeros(len(db), dtype=np.float32)
    band = db[:, mask]
    diff = np.diff(band, axis=0)
    flux = np.zeros(len(band), dtype=np.float32)
    if len(diff):
        flux[1:] = np.maximum(diff, 0.0).mean(axis=1)
    if len(flux) >= 3:
        flux = np.convolve(flux, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
    flux = np.maximum(flux, 0.0)
    return flux.astype(np.float32)


def _analysis_lengths(sample_rate: int) -> Tuple[int, int]:
    """按原生采样率把秒定义的窗长/帧移换算成样本数，返回 (FFT 长度, hop)。"""

    sample_rate = int(sample_rate)
    window = max(256, int(round(sample_rate * float(config.BPM_DETECT_WINDOW_SECONDS))))
    hop = max(1, int(round(sample_rate * float(config.BPM_DETECT_HOP_SECONDS))))
    return window, hop


def _moving_median(values: np.ndarray, window: int) -> np.ndarray:
    """居中滑动中位数，首尾按边缘值延伸；分块计算以限制临时数组大小。"""

    n = len(values)
    window = max(1, int(window))
    values = np.asarray(values, dtype=np.float32)
    if n == 0 or window <= 1:
        return values.copy()
    if window >= n:
        return np.full(n, float(np.median(values)), dtype=np.float32)
    left = window // 2
    right = window - 1 - left
    padded = np.pad(values, (left, right), mode="edge")
    out = np.empty(n, dtype=np.float32)
    middle = window // 2
    block = 512
    for start in range(0, n, block):
        stop = min(n, start + block)
        segment = padded[start : stop + window - 1]
        windows = np.lib.stride_tricks.sliding_window_view(segment, window)
        out[start:stop] = np.partition(windows, middle, axis=1)[:, middle]
    return out


def _moving_rms(values: np.ndarray, window: int) -> np.ndarray:
    """居中滑动均方根，首尾按边缘值延伸；和 ``_moving_median`` 使用同一对齐。"""

    n = len(values)
    window = max(1, int(window))
    values = np.asarray(values, dtype=np.float64)
    if n == 0 or window <= 1:
        return np.sqrt(np.maximum(values * values, 0.0)).astype(np.float32)
    left = window // 2
    right = window - 1 - left
    padded = np.pad(values * values, (left, right), mode="edge")
    cumulative = np.concatenate(([0.0], np.cumsum(padded, dtype=np.float64)))
    mean_square = (cumulative[window : window + n] - cumulative[:n]) / float(window)
    return np.sqrt(np.maximum(mean_square, 0.0)).astype(np.float32)


def _sharpness_envelope(
    db: np.ndarray, centers: np.ndarray, fps: float
) -> np.ndarray:
    """锐度加权合成包络：局部稳健归一化后的频段凸显度作为时变权重。

    对每个频段先减去局部中位数，再除以突出量的局部 RMS（带相对全曲峰值的
    保护下限）。所得无量纲锐度经 ``u/(1+u)`` 饱和后，同时作为该频段在合成中
    的权重与贡献；不再使用全曲峰值归一化和固定频段权重。
    """

    windows = max(
        1, int(round(float(config.BPM_DETECT_SHARPNESS_WINDOW) * float(fps)))
    )
    floor_ratio = float(config.BPM_DETECT_SHARPNESS_FLOOR_RATIO)
    weighted_square = np.zeros(len(db), dtype=np.float64)
    weight_total = np.zeros(len(db), dtype=np.float64)
    for low_hz, high_hz in config.BPM_DETECT_BANDS:
        mask = (centers >= float(low_hz)) & (centers < float(high_hz))
        if not bool(mask.any()):
            continue
        raw = _band_flux(db, mask)
        peak = float(raw.max()) if len(raw) else 0.0
        if peak <= 0.0:
            continue
        baseline = _moving_median(raw, windows)
        prominence = np.maximum(raw - baseline, 0.0).astype(np.float32)
        if float(prominence.max()) <= 0.0:
            continue
        scale = _moving_rms(prominence, windows)
        floor = max(floor_ratio * peak, 1e-12)
        sharpness = prominence.astype(np.float64) / (
            scale.astype(np.float64) + floor
        )
        weight = sharpness / (1.0 + sharpness)
        weighted_square += weight * weight
        weight_total += weight
    combined = np.zeros(len(db), dtype=np.float32)
    np.divide(weighted_square, weight_total, out=combined, where=weight_total > 0.0)
    peak = float(combined.max()) if len(combined) else 0.0
    if peak > 0.0:
        combined /= peak
    return combined.astype(np.float32)


def _onset_envelope(samples: np.ndarray, sample_rate: int) -> Tuple[np.ndarray, int]:
    """返回 (锐度加权的打分用包络, hop)；帧 i 的时间是 i * hop / sample_rate。

    多声道保留到功率域再求和：mel 带功率是各声道功率之和，不对波形求均值。
    窗长和帧移按秒配置，在当前文件的原始采样率下直接换算为样本数。
    """

    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 1:
        channels = data[:, None]
    elif data.ndim == 2:
        channels = data
    else:
        raise BpmDetectionError("音频样本维度无法识别。")
    n_fft, hop = _analysis_lengths(int(sample_rate))
    if channels.shape[0] < n_fft or channels.shape[1] == 0:
        return np.zeros(0, dtype=np.float32), hop

    pad = n_fft // 2
    window = np.hanning(n_fft).astype(np.float32)
    filters, centers = _mel_filterbank(int(sample_rate), n_fft)
    # 各声道具有相同的帧数与帧时刻；第一声道决定帧数。
    probe = np.pad(channels[:, 0], (pad, pad), mode="reflect")
    frame_count = len(
        np.lib.stride_tricks.sliding_window_view(probe, n_fft)[::hop]
    )
    mel_power = np.zeros((frame_count, filters.shape[0]), dtype=np.float32)
    block = max(1, int(config.BPM_DETECT_BLOCK_FRAMES))
    for channel in range(channels.shape[1]):
        padded = np.pad(channels[:, channel], (pad, pad), mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
        for start in range(0, frame_count, block):
            stop = min(frame_count, start + block)
            segment = frames[start:stop].astype(np.float32) * window
            spectrum = np.abs(np.fft.rfft(segment, axis=1))
            mel_power[start:stop] += (spectrum.astype(np.float32) ** 2) @ filters.T

    db = 10.0 * np.log10(np.maximum(mel_power, 1e-10))
    if db.size:
        db -= float(db.max())
        # 低于下限的 mel 带视为静音，避免空带的 dB 抖动在频段平均后变成起音
        np.maximum(db, float(config.BPM_DETECT_DB_FLOOR), out=db)

    fps = float(sample_rate) / float(hop)
    combined = _sharpness_envelope(db, centers, fps)
    return combined, hop


def _detrend(env: np.ndarray, fps: float) -> np.ndarray:
    """去掉包络的慢变成分（滑动均值），只保留瞬态；窗长取奇数，避免半样本偏移。"""
    win = max(3, int(round(float(config.BPM_DETECT_TREND_SECONDS) * fps)))
    if win % 2 == 0:
        win += 1
    if len(env) <= win:
        return np.maximum(env.astype(np.float64), 0.0)
    kernel = np.ones(win, dtype=np.float64) / win
    slow = np.convolve(env.astype(np.float64), kernel, mode="same")
    return np.maximum(env - slow, 0.0)


def _spectrum(env: np.ndarray, fps: float) -> Tuple[np.ndarray, np.ndarray]:
    """一次 FFT 求包络幅度谱；返回 (幅度, 每个 bin 的频率 Hz)。

    加 Hann 窗抑制强低音的泄漏；补零只影响取样密度，不增加分辨率。
    """
    n = len(env)
    if n < 8:
        raise BpmDetectionError("音频太短，无法分析节拍。")
    pad = max(1, int(config.BPM_DETECT_SPECTRUM_PAD))
    size = 1 << int(math.ceil(math.log2(max(8, n * pad))))
    window = np.hanning(n)
    values = (env.astype(np.float64) - float(env.mean())) * window
    spec = np.abs(np.fft.rfft(values, size))
    freqs = np.arange(len(spec), dtype=np.float64) * fps / size
    return spec, freqs


def _interp(values: np.ndarray, x: float) -> float:
    """线性插值（x 为小数下标）；越界返回 0。"""
    if x <= 0 or x >= len(values) - 2:
        return 0.0
    i = int(x)
    frac = x - i
    return float(values[i] * (1.0 - frac) + values[i + 1] * frac)


def _refine_peak(values: np.ndarray, index: int) -> Tuple[float, float]:
    """三点对数抛物插值，把整数下标细化到亚格点；返回 (位置, 峰值)。

    取对数是为了让峰顶附近的曲率更均匀；峰值为负或不是凹峰时退回整数下标。
    """
    y0, y1, y2 = float(values[index - 1]), float(values[index]), float(values[index + 1])
    if y0 <= 0.0 or y1 <= 0.0 or y2 <= 0.0:
        return float(index), max(y1, 0.0)
    a, b, c = math.log(y0), math.log(y1), math.log(y2)
    denominator = a - 2.0 * b + c
    if denominator >= -1e-12:
        return float(index), y1
    delta = 0.5 * (a - c) / denominator
    delta = max(-0.5, min(0.5, delta))
    return index + delta, y1 * math.exp(-0.25 * (a - c) * delta)


def _spectral_peaks(spec: np.ndarray, freqs: np.ndarray) -> List[Tuple[float, float]]:
    """30..600 BPM 范围内的全部谱峰，返回 [(频率 Hz, 幅度)]。"""
    bin_hz = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 0.0
    if bin_hz <= 0.0:
        return []
    low = float(config.BPM_DETECT_MIN) / 60.0
    high = min(float(config.BPM_DETECT_MAX) / 60.0, float(freqs[-1]) * 0.98)
    band = (freqs >= low) & (freqs <= high)
    indices = np.flatnonzero(band)
    if len(indices) < 3:
        return []
    segment = spec[indices]
    local = np.flatnonzero((segment[1:-1] > segment[:-2]) & (segment[1:-1] >= segment[2:])) + 1
    peaks: List[Tuple[float, float]] = []
    for offset in local:
        position, value = _refine_peak(spec, int(indices[offset]))
        hz = position * bin_hz
        if value <= 0.0 or not (low <= hz <= high):
            continue
        peaks.append((float(hz), float(value)))
    return peaks


def _spectral_score(
    spec: np.ndarray, bin_hz: float, hz: float, floor: float, high: float
) -> float:
    """频域谐波强度：f、2f、3f… 处幅度相对频段中位数的平均倍率。

    真正的拍在它的每个谐波上都是谱峰，所以多项同时突出才是可靠证据；
    除以中位数（而不是最大值）让谐波强度与音量无关，也让噪声的谐波强度接近 1。
    """
    weights = config.BPM_DETECT_HARMONIC_WEIGHTS
    total = 0.0
    weight = 0.0
    for multiple, value in enumerate(weights, 1):
        frequency = hz * multiple
        if frequency > high:
            break
        total += float(value) * _interp(spec, frequency / bin_hz) / floor
        weight += float(value)
    if weight <= 0.0:
        return 0.0
    return total / weight


def _track_beats(env: np.ndarray, period: float) -> np.ndarray:
    """Ellis 的动态规划拍点追踪，返回拍点帧号（升序）。

    状态 C[t] 表示“第 t 帧是某一拍时能达到的最高总分”：
    C[t] = env[t] + max_{τ} (C[t-τ] - λ·ln²(τ/period))，τ 在半个到两个周期之间。
    λ 取较大值，因为这里假设整首歌 BPM 不变：允许小幅贴合 onset，禁止跳拍。
    """
    n = len(env)
    period = max(2.0, float(period))
    low = max(1, int(round(period * 0.5)))
    high = max(low + 1, int(round(period * 2.0)))
    taus = np.arange(low, high + 1, dtype=np.int64)
    penalty = float(config.BPM_DETECT_DP_TIGHTNESS) * np.log(taus / period) ** 2
    score = np.zeros(n, dtype=np.float64)
    back = np.full(n, -1, dtype=np.int64)
    score[:low] = env[:low]
    for t in range(low, n):
        count = min(len(taus), t - low + 1)
        candidates = score[t - taus[:count]] - penalty[:count]
        best = int(np.argmax(candidates))
        score[t] = env[t] + candidates[best]
        back[t] = t - taus[best]
    tail = max(1, int(round(period)))
    end = int(np.argmax(score[-tail:])) + n - tail
    frames = []
    while end >= 0:
        frames.append(int(end))
        end = int(back[end])
    # back 为 -1 的帧只是 DP 的起点，不是拍点
    if frames and back[frames[-1]] < 0:
        frames.pop()
    return np.array(sorted(frames), dtype=np.int64)


def _fit_tempo(beat_frames: np.ndarray, fps: float) -> Optional[Tuple[float, float]]:
    """拍点帧号 -> (BPM, 第 0 拍时间秒)；两端各裁 10%，最小二乘压掉帧量化。"""
    if len(beat_frames) < int(config.BPM_DETECT_MIN_BEATS):
        return None
    times = beat_frames.astype(np.float64) / fps
    indices = np.arange(len(times), dtype=np.float64)
    trim = max(1, len(times) // 10)
    times = times[trim:-trim]
    indices = indices[trim:-trim]
    if len(times) < 4:
        return None
    slope, intercept = np.polyfit(indices, times, 1)
    if not np.isfinite(slope) or slope <= 0.0:
        return None
    return 60.0 / float(slope), float(intercept)


def _comb_scores(
    env: np.ndarray,
    fps: float,
    bpms: np.ndarray,
    phases: np.ndarray,
    count: int,
    index: np.ndarray,
    grid: np.ndarray,
) -> np.ndarray:
    """一组 (BPM, 相位) 的梳状匹配值：拍点上的包络平均值。

    越界拍点按 0 计，并要求至少一半拍点落在音频内；整批一次插值完成。
    """
    periods = 60.0 / bpms
    positions = (phases[:, None] + index[None, :] * periods[:, None]) * fps
    values = np.interp(positions, grid, env, left=0.0, right=0.0)
    valid = (positions > 0.0) & (positions < len(env) - 2)
    counts = valid.sum(axis=1)
    sums = values.sum(axis=1)
    out = np.full(len(bpms), -1.0)
    ok = counts * 2 >= count
    out[ok] = sums[ok] / np.maximum(counts[ok], 1)
    return out


def _parabolic_peak(x: np.ndarray, y: np.ndarray, index: int) -> float:
    """三点抛物线插值，返回峰值位置；不是凹峰时退回 x[index]。"""
    if index <= 0 or index >= len(y) - 1:
        return float(x[index])
    y0, y1, y2 = float(y[index - 1]), float(y[index]), float(y[index + 1])
    denominator = y0 - 2.0 * y1 + y2
    if denominator >= -1e-12:
        return float(x[index])
    delta = 0.5 * (y0 - y2) / denominator
    if not math.isfinite(delta):
        return float(x[index])
    delta = max(-0.5, min(0.5, delta))
    step = float(x[1] - x[0]) if len(x) > 1 else 0.0
    return float(x[index] + delta * step)


def _refine_tempo_phase(
    env: np.ndarray, fps: float, bpm_hint: float, bpm: float, phase: float, count: int
) -> Tuple[float, float]:
    """用梳状匹配值细化 BPM 与相位，返回 (BPM, 第 0 拍时间秒)。

    DP 的拍点只能落在整数帧上，间隔被量化成整数后会发现系统性偏慢
    （实测 0.1%～0.3%），最小二乘压不掉；这里以谱峰给出的 BPM 为中心重新估计
    （DP 拟合偶尔会偏 1% 以上，不能拿它当搜索中心），相位以 DP 结果为起点。
    BPM 与相位必须联合粗搜：坐标下降会卡在“差半拍、差 0.1%”的局部最优上。
    每级一维搜索的最后一点用三点抛物线插值，减少网格步长带来的量化误差。
    """
    if count < 8:
        return bpm, phase
    index = np.arange(count, dtype=np.float64)
    grid = np.arange(len(env), dtype=np.float64)

    coarse_bpms = np.linspace(bpm_hint * 0.99, bpm_hint * 1.01, 41)
    coarse_phases = phase + (60.0 / bpm_hint) * np.linspace(-0.5, 0.5, 31)
    grid_bpm, grid_phase = np.meshgrid(coarse_bpms, coarse_phases, indexing="ij")
    scores = _comb_scores(
        env, fps, grid_bpm.ravel(), grid_phase.ravel(), count, index, grid
    )
    best = int(np.argmax(scores))
    bpm = float(grid_bpm.ravel()[best])
    phase = float(grid_phase.ravel()[best])

    for bpm_span, phase_span, points in (
        (0.002, 0.02, 81),
        (0.0005, 0.002, 81),
        (0.0001, 0.0005, 61),
    ):
        bpms = np.linspace(bpm * (1.0 - bpm_span), bpm * (1.0 + bpm_span), 201)
        scores = _comb_scores(env, fps, bpms, np.full_like(bpms, phase), count, index, grid)
        bpm = _parabolic_peak(bpms, scores, int(np.argmax(scores)))
        periods = 60.0 / bpm
        phases = phase + periods * np.linspace(-phase_span, phase_span, points)
        scores = _comb_scores(env, fps, np.full_like(phases, bpm), phases, count, index, grid)
        phase = _parabolic_peak(phases, scores, int(np.argmax(scores)))
    return bpm, phase


def _tempo_correlation_derivatives(
    env: np.ndarray,
    fps: float,
    bpm: float,
    phase: float,
    count: int,
    u: float = 0.0,
    v: float = 0.0,
) -> Optional[Tuple[float, np.ndarray, np.ndarray]]:
    """返回高斯梳状相关度及其对 (u, v) 的一、二阶导数。

    参数化：``P = P0 * exp(u)``，``c = c0 + P0 * v``，其中 c 是拍号中点的
    时间。模板为固定 ``count`` 个高斯脉冲之和；模板宽度固定为配置的
    ``BPM_DETECT_COMB_SIGMA``。所有拍点索引在优化期间固定。
    """

    env = np.asarray(env, dtype=np.float64)
    n_frames = len(env)
    if n_frames < 4 or count < 2:
        return None
    centered_env = env - float(env.mean())
    env_energy = float(centered_env @ centered_env)
    if env_energy <= 0.0:
        return None

    period0 = 60.0 / float(bpm)
    sigma = float(config.BPM_DETECT_COMB_SIGMA)
    if period0 <= 0.0 or sigma <= 0.0:
        return None
    axis = np.arange(n_frames, dtype=np.float64) / float(fps)
    indices = np.arange(count, dtype=np.float64)
    middle = 0.5 * float(count - 1)
    center0 = float(phase) + middle * period0
    period = period0 * math.exp(float(u))
    center = center0 + period0 * float(v)

    template = np.zeros(n_frames, dtype=np.float64)
    template_u = np.zeros(n_frames, dtype=np.float64)
    template_v = np.zeros(n_frames, dtype=np.float64)
    template_uu = np.zeros(n_frames, dtype=np.float64)
    template_uv = np.zeros(n_frames, dtype=np.float64)
    template_vv = np.zeros(n_frames, dtype=np.float64)
    # 5σ 处高斯值约 3.7e-6，比最终评分使用的 3σ 截断更平滑，边界项可忽略。
    radius = 5.0 * sigma
    inv_sigma = 1.0 / sigma
    for index in indices:
        beat_time = center + (index - middle) * period
        lo = max(0, int(math.floor((beat_time - radius) * fps)))
        hi = min(n_frames, int(math.ceil((beat_time + radius) * fps)) + 1)
        if hi <= lo:
            continue
        h = axis[lo:hi] - beat_time
        scaled = h * inv_sigma
        pulse = np.exp(-0.5 * scaled * scaled)
        pulse_t = pulse * h * (inv_sigma * inv_sigma)
        pulse_tt = pulse * (
            scaled * scaled * (inv_sigma * inv_sigma) - inv_sigma * inv_sigma
        )
        offset = index - middle
        dt_du = offset * period
        dt_dv = period0
        template[lo:hi] += pulse
        template_u[lo:hi] += pulse_t * dt_du
        template_v[lo:hi] += pulse_t * dt_dv
        template_uu[lo:hi] += pulse_tt * dt_du * dt_du + pulse_t * dt_du
        template_uv[lo:hi] += pulse_tt * dt_du * dt_dv
        template_vv[lo:hi] += pulse_tt * dt_dv * dt_dv

    template_mean = float(template.mean())
    centered_template = template - template_mean
    template_energy = float(centered_template @ centered_template)
    if template_energy <= 1e-30 or not math.isfinite(template_energy):
        return None
    covariance = float(centered_env @ centered_template)
    if abs(covariance) <= 1e-30:
        return None
    denominator = math.sqrt(env_energy * template_energy)
    correlation = covariance / denominator

    c_u = float(centered_env @ template_u)
    c_v = float(centered_env @ template_v)
    c_uu = float(centered_env @ template_uu)
    c_uv = float(centered_env @ template_uv)
    c_vv = float(centered_env @ template_vv)
    v_u = 2.0 * float(centered_template @ template_u)
    v_v = 2.0 * float(centered_template @ template_v)
    v_uu = 2.0 * (
        float(template_u @ template_u) + float(centered_template @ template_uu)
    )
    v_uv = 2.0 * (
        float(template_u @ template_v) + float(centered_template @ template_uv)
    )
    v_vv = 2.0 * (
        float(template_v @ template_v) + float(centered_template @ template_vv)
    )

    gradient = np.array(
        [
            c_u / denominator - correlation * v_u / (2.0 * template_energy),
            c_v / denominator - correlation * v_v / (2.0 * template_energy),
        ],
        dtype=np.float64,
    )

    def second(c_k: float, c_l: float, c_kl: float, v_k: float, v_l: float, v_kl: float) -> float:
        return correlation * (
            c_kl / covariance
            - (c_k * v_l + c_l * v_k) / (2.0 * covariance * template_energy)
            - v_kl / (2.0 * template_energy)
            + 3.0 * v_k * v_l / (4.0 * template_energy * template_energy)
        )

    hessian = np.array(
        [
            [second(c_u, c_u, c_uu, v_u, v_u, v_uu), second(c_u, c_v, c_uv, v_u, v_v, v_uv)],
            [second(c_v, c_u, c_uv, v_v, v_u, v_uv), second(c_v, c_v, c_vv, v_v, v_v, v_vv)],
        ],
        dtype=np.float64,
    )
    if not (
        math.isfinite(correlation)
        and np.all(np.isfinite(gradient))
        and np.all(np.isfinite(hessian))
    ):
        return None
    return float(correlation), gradient, hessian


def _newton_refine_tempo_phase(
    env: np.ndarray,
    fps: float,
    bpm: float,
    phase: float,
    count: int,
) -> Tuple[float, float]:
    """在现有估计附近用阻尼牛顿法最大化平滑的高斯梳状相关度。

    使用相对拍长 ``u = ln(P/P0)`` 与以拍号中点为零点的相位 ``v``，降低
    BPM 与相位的相关性。只在初值附近局部精修；失败或没有改善时原样返回。
    """

    initial = _tempo_correlation_derivatives(env, fps, bpm, phase, count)
    if initial is None:
        return bpm, phase
    best_score = float(initial[0])
    initial_score = best_score
    theta = np.zeros(2, dtype=np.float64)
    # 局部信任域：不寻找新候选，只把现有网格结果抛光。0.2% 已远大于
    # 频谱候选误差，1/4 拍则限制不跳到相邻拍或半拍。
    limit_bpm = 0.002
    limit_phase = 0.25
    for _ in range(20):
        moments = _tempo_correlation_derivatives(
            env, fps, bpm, phase, count, float(theta[0]), float(theta[1])
        )
        if moments is None:
            break
        score, gradient, hessian = moments
        if abs(score - best_score) > 1e-12:
            best_score = float(score)
        # 最大化的牛顿修正；Hessian 不正定时向梯度方向退化为阻尼牛顿。
        eigenvalues = np.linalg.eigvalsh(hessian)
        largest = float(eigenvalues[-1])
        damping = max(0.0, largest) + 1e-12 if largest >= 0.0 else 0.0
        try:
            step = np.linalg.solve(
                hessian - damping * np.eye(2), -gradient
            )
        except np.linalg.LinAlgError:
            break
        if not np.all(np.isfinite(step)):
            break
        slope = float(gradient @ step)
        if slope <= 1e-16:
            break
        # 把整步缩到信任域内，保持搜索方向。
        scale = 1.0
        for value, delta, limit in (
            (theta[0], step[0], limit_bpm),
            (theta[1], step[1], limit_phase),
        ):
            if abs(delta) <= 0.0:
                continue
            if value + delta > limit:
                scale = min(scale, (limit - value) / delta)
            elif value + delta < -limit:
                scale = min(scale, (-limit - value) / delta)
        if scale <= 0.0:
            break
        step = step * min(1.0, scale)
        slope = float(gradient @ step)
        if slope <= 1e-16:
            break
        accepted = False
        alpha = 1.0
        for _line in range(16):
            trial = theta + alpha * step
            trial_score = _tempo_correlation_derivatives(
                env, fps, bpm, phase, count, float(trial[0]), float(trial[1])
            )
            if (
                trial_score is not None
                and trial_score[0] > score + 1e-4 * alpha * slope
            ):
                theta = trial
                best_score = float(trial_score[0])
                accepted = True
                break
            alpha *= 0.5
        if not accepted:
            break
        if max(abs(alpha * step[0]), abs(alpha * step[1])) < 1e-10:
            break
    if not math.isfinite(best_score) or best_score <= initial_score + 1e-12:
        return bpm, phase
    period = (60.0 / bpm) * math.exp(float(theta[0]))
    refined_bpm = 60.0 / period
    refined_phase = (
        phase
        + 0.5 * (count - 1) * (60.0 / bpm) * (1.0 - math.exp(float(theta[0])))
        + (60.0 / bpm) * float(theta[1])
    )
    return float(refined_bpm), float(refined_phase)


def _phase_envelope(samples: np.ndarray, sample_rate: int) -> Tuple[np.ndarray, int]:
    """短窗宽带 RMS 包络；返回 (包络, hop)，帧 i 的时间为 i * hop / sample_rate。

    窗长与帧移按毫秒配置；各声道平方后求和再开方，包络按峰值归一化。
    """

    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 1:
        channels = data[:, None]
    elif data.ndim == 2:
        channels = data
    else:
        raise BpmDetectionError("音频样本维度无法识别。")
    window_size = max(
        32,
        int(round(float(sample_rate) * float(config.BPM_DETECT_PHASE_WINDOW_MS) / 1000.0)),
    )
    hop = max(
        1,
        int(round(float(sample_rate) * float(config.BPM_DETECT_PHASE_HOP_MS) / 1000.0)),
    )
    if channels.shape[0] < window_size or channels.shape[1] == 0:
        return np.zeros(0, dtype=np.float32), hop
    pad = window_size // 2
    probe = np.pad(channels[:, 0], (pad, pad), mode="reflect")
    frame_count = len(
        np.lib.stride_tricks.sliding_window_view(probe, window_size)[::hop]
    )
    energy = np.zeros(frame_count, dtype=np.float32)
    block = max(1, int(config.BPM_DETECT_BLOCK_FRAMES))
    for channel in range(channels.shape[1]):
        padded = np.pad(channels[:, channel], (pad, pad), mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, window_size)[::hop]
        for start in range(0, frame_count, block):
            stop = min(frame_count, start + block)
            segment = frames[start:stop]
            energy[start:stop] += np.mean(segment * segment, axis=1)
    envelope = np.sqrt(energy)
    peak = float(envelope.max()) if len(envelope) else 0.0
    if peak > 0.0:
        envelope /= peak
    return envelope.astype(np.float32), hop


def _phase_peaks(envelope: np.ndarray, fps: float) -> Tuple[np.ndarray, np.ndarray]:
    """短窗能量峰及低滞后的起音时间；返回 (亚帧时间秒, 强度)。

    先用强度门限筛掉弱峰，再按强度从高到低做最小间隔抑制。保留的每个能量
    峰只用来限定前一个保留峰到自身之间的上升区间；时间戳取该区间内中心
    对数能量差分的峰，并做三点抛物线插值。这样不会把衰减前的 RMS 峰值
    当作起音时刻。若上升区间没有正的导数峰，则退回原能量峰时间。
    """
    if len(envelope) < 3:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    minimum = float(config.BPM_DETECT_PHASE_MIN_HEIGHT)
    indices = np.flatnonzero(
        (envelope[1:-1] > envelope[:-2])
        & (envelope[1:-1] >= envelope[2:])
        & (envelope[1:-1] >= minimum)
    ) + 1
    if not len(indices):
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    min_gap = max(
        1, int(round(float(config.BPM_DETECT_PHASE_MIN_GAP_MS) / 1000.0 * fps))
    )
    order = indices[np.argsort(envelope[indices])[::-1]]
    removed = np.zeros(len(envelope), dtype=bool)
    kept: List[int] = []
    for index in order:
        index = int(index)
        if removed[index]:
            continue
        kept.append(index)
        lo = max(0, index - min_gap + 1)
        hi = min(len(envelope), index + min_gap)
        removed[lo:hi] = True
    kept.sort()
    log_power = np.log(
        np.maximum(envelope.astype(np.float64) ** 2, 1e-12)
    )
    rise = np.zeros(len(envelope), dtype=np.float64)
    if len(envelope) >= 3:
        # 帧 i 的中心差分近似与帧 i 的时刻对齐（比较 i-1 与 i+1）。
        rise[1:-1] = log_power[2:] - log_power[:-2]
    times = np.empty(len(kept), dtype=np.float64)
    strengths = np.empty(len(kept), dtype=np.float64)
    for slot, index in enumerate(kept):
        y0, y1, y2 = (
            float(envelope[index - 1]),
            float(envelope[index]),
            float(envelope[index + 1]),
        )
        denominator = y0 - 2.0 * y1 + y2
        delta = 0.0
        if denominator < -1e-12:
            delta = 0.5 * (y0 - y2) / denominator
            delta = max(-0.5, min(0.5, delta))
        energy_time = (index + delta) / fps
        lower = (kept[slot - 1] + 1) if slot else 1
        best_index = -1
        best_rise = 0.0
        if lower <= index < len(rise):
            position = lower + int(np.argmax(rise[lower : index + 1]))
            value = float(rise[position])
            if value > 0.0:
                best_index = position
                best_rise = value
        if best_index >= 0:
            r0 = float(rise[best_index - 1])
            r1 = best_rise
            r2 = float(rise[min(best_index + 1, len(rise) - 1)])
            second = r0 - 2.0 * r1 + r2
            rise_delta = 0.0
            if second < -1e-12:
                rise_delta = 0.5 * (r0 - r2) / second
                rise_delta = max(-0.5, min(0.5, rise_delta))
            times[slot] = (best_index + rise_delta) / fps
        else:
            times[slot] = energy_time
        strengths[slot] = y1
    return times, strengths


def _fit_phase_from_peaks(
    envelope: np.ndarray, fps: float, bpm: float, phase: float
) -> Optional[Tuple[float, float, int]]:
    """把理想拍点匹配到最近的短窗起音，做全曲 Huber 稳健回归。

    起音时间来自上升沿对数能量导数峰。匹配不足、拟合不是正斜率或结果
    偏离输入 BPM 超过 2% 时返回 None，表示短窗包络不支持这个候选。
    """
    times, _strengths = _phase_peaks(envelope, fps)
    if len(times) < int(config.BPM_DETECT_MIN_BEATS):
        return None
    period = 60.0 / bpm
    duration = float(len(envelope)) / fps
    window = min(0.20 * period, 0.12)
    first = int(math.ceil((0.0 - phase) / period))
    last = int(math.floor((duration - phase) / period))
    if last - first + 1 < int(config.BPM_DETECT_MIN_BEATS):
        return None
    used = np.zeros(len(times), dtype=bool)
    beat_indices: List[float] = []
    peak_times: List[float] = []
    for beat in range(first, last + 1):
        ideal = phase + beat * period
        if ideal < 0.0 or ideal > duration:
            continue
        left = int(np.searchsorted(times, ideal - window))
        right = int(np.searchsorted(times, ideal + window, side="right"))
        best = -1
        best_distance = window + 1.0
        for position in range(left, right):
            if used[position]:
                continue
            distance = abs(float(times[position]) - ideal)
            if distance < best_distance:
                best_distance = distance
                best = position
        if best < 0:
            continue
        used[best] = True
        beat_indices.append(float(beat))
        peak_times.append(float(times[best]))
    if len(beat_indices) < int(config.BPM_DETECT_MIN_BEATS):
        return None
    indices = np.asarray(beat_indices, dtype=np.float64)
    observed = np.asarray(peak_times, dtype=np.float64)
    weights = np.ones(len(indices), dtype=np.float64)
    slope = 0.0
    intercept = 0.0
    # 当前短窗帧率下时间抖动的下限取一帧；Huber 的 1.345 是标准默认值。
    scale_floor = 1.0 / float(fps)
    huber = 1.345
    for _ in range(6):
        total = float(weights.sum())
        if total <= 0.0:
            return None
        index_mean = float((weights * indices).sum() / total)
        time_mean = float((weights * observed).sum() / total)
        denominator = float(
            (weights * (indices - index_mean) ** 2).sum()
        )
        if denominator <= 0.0:
            return None
        slope = float(
            (weights * (indices - index_mean) * (observed - time_mean)).sum()
            / denominator
        )
        intercept = time_mean - slope * index_mean
        residuals = observed - (intercept + slope * indices)
        center = float(np.median(residuals))
        scale = max(
            1.4826 * float(np.median(np.abs(residuals - center))),
            scale_floor,
        )
        normalized = np.abs(residuals - center) / scale
        weights = np.ones(len(indices), dtype=np.float64)
        outside = normalized > huber
        weights[outside] = huber / normalized[outside]
        if not np.all(np.isfinite(weights)):
            return None
    if not np.isfinite(slope) or not np.isfinite(intercept) or slope <= 0.0:
        return None
    fitted_bpm = 60.0 / float(slope)
    if not (0.98 * bpm <= fitted_bpm <= 1.02 * bpm):
        return None
    return fitted_bpm, float(intercept), len(beat_indices)


def _comb_correlation(env: np.ndarray, fps: float, bpm: float, phase: float) -> float:
    """最终 BPM / 相位下的梳状模板与 onset 包络的最小二乘相关系数。

    模板是每个拍点处的高斯脉冲之和；相关系数等价于把包络对模板做
    一元线性回归的决定系数开方。返回 0..1，越接近 1 表示拍点越贴近包络。
    """
    if len(env) < 2:
        return 0.0
    period = 60.0 / bpm
    duration = float(len(env)) / fps
    sigma = float(config.BPM_DETECT_COMB_SIGMA)
    axis = np.arange(len(env), dtype=np.float64) / fps
    template = np.zeros(len(env), dtype=np.float64)
    first = int(math.ceil((0.0 - phase) / period))
    last = int(math.floor((duration - phase) / period))
    for beat in range(first, last + 1):
        center = phase + beat * period
        lo = max(0, int((center - 3.0 * sigma) * fps))
        hi = min(len(env), int((center + 3.0 * sigma) * fps) + 1)
        if hi > lo:
            template[lo:hi] += np.exp(-0.5 * ((axis[lo:hi] - center) / sigma) ** 2)
    if float(template.std()) <= 0.0 or float(env.std()) <= 0.0:
        return 0.0
    correlation = float(np.corrcoef(env, template)[0, 1])
    if not math.isfinite(correlation):
        return 0.0
    return max(0.0, min(1.0, correlation))


def _validate(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    samples = np.asarray(samples, dtype=np.float32)
    if sample_rate <= 0 or samples.size == 0:
        raise BpmDetectionError("没有可分析的音频数据。")
    if samples.ndim not in (1, 2) or samples.shape[0] == 0:
        raise BpmDetectionError("没有可分析的音频数据。")
    if samples.ndim == 2 and samples.shape[1] == 0:
        raise BpmDetectionError("没有可分析的音频数据。")
    if not np.all(np.isfinite(samples)):
        samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
    minimum = int(float(sample_rate) * float(config.BPM_DETECT_MIN_DURATION))
    if samples.shape[0] < minimum:
        raise BpmDetectionError(
            f"音频过短（不足 {float(config.BPM_DETECT_MIN_DURATION):g} 秒），无法测定 BPM。"
        )
    return samples


def detect_bpm(samples: np.ndarray, sample_rate: int) -> List[BpmCandidate]:
    """估计 BPM 候选，按周期强度（最终梳状模板相关系数）从高到低返回。

    ``samples`` 可以是单声道或立体声；``sample_rate`` 是它的采样率。
    分析直接使用传入的原始采样率，不做重采样。
    无法给出可靠结果时抛 ``BpmDetectionError``，消息可直接显示给用户。
    """
    samples = _validate(samples, int(sample_rate))
    envelope, hop = _onset_envelope(samples, int(sample_rate))
    if len(envelope) < 16:
        raise BpmDetectionError("音频太短，无法分析节拍。")
    fps = float(sample_rate) / float(hop)

    envelope = _detrend(envelope, fps)
    peak = float(envelope.max()) if len(envelope) else 0.0
    if peak <= 0.0:
        raise BpmDetectionError("音频里没有检测到明显的起音，无法测定 BPM。")
    envelope = envelope / peak

    spec, freqs = _spectrum(envelope, fps)
    bin_hz = float(freqs[1] - freqs[0])
    low_hz = float(config.BPM_DETECT_MIN) / 60.0
    high_hz = min(float(config.BPM_DETECT_MAX) / 60.0, float(freqs[-1]) * 0.98)
    band = (freqs >= low_hz) & (freqs <= high_hz)
    floor = float(np.median(spec[band])) if bool(band.any()) else 0.0
    if floor <= 0.0:
        raise BpmDetectionError("音频里没有检测到明显的起音，无法测定 BPM。")

    peaks = _spectral_peaks(spec, freqs)
    if not peaks:
        raise BpmDetectionError("音频里没有找到稳定的节拍周期。")

    scored = sorted(
        (
            (_spectral_score(spec, bin_hz, hz, floor, high_hz), hz)
            for hz, _value in peaks
        ),
        reverse=True,
    )
    limit = max(1, int(config.BPM_DETECT_CANDIDATES))
    ratio = float(config.BPM_DETECT_CANDIDATE_RATIO)
    floor_harmonic = scored[0][0] * ratio if scored else 0.0
    picked: List[Tuple[float, float, float]] = []
    for harmonic, hz in scored:
        if harmonic < floor_harmonic:
            break
        bpm = hz * 60.0
        if not (config.BPM_DETECT_MIN <= bpm <= config.BPM_DETECT_MAX):
            continue
        if any(abs(bpm / old[1] - 1.0) <= 0.01 for old in picked):
            continue
        picked.append((float(harmonic), float(bpm), float(hz)))
        if len(picked) >= limit:
            break
    if not picked:
        raise BpmDetectionError("音频里没有找到稳定的节拍周期。")

    phase_envelope: Optional[np.ndarray] = None
    phase_fps = 0.0
    results: List[BpmCandidate] = []
    for harmonic, bpm_hint, hz in picked:
        frames = _track_beats(envelope, fps / hz)
        fitted = _fit_tempo(frames, fps)
        if fitted is None:
            continue
        fitted_bpm, offset_seconds = fitted
        fitted_bpm, offset_seconds = _refine_tempo_phase(
            envelope, fps, bpm_hint, fitted_bpm, offset_seconds, len(frames)
        )
        fitted_bpm, offset_seconds = _newton_refine_tempo_phase(
            envelope, fps, fitted_bpm, offset_seconds, len(frames)
        )
        if phase_envelope is None:
            phase_envelope, phase_hop = _phase_envelope(samples, int(sample_rate))
            phase_fps = float(sample_rate) / float(phase_hop)
        if len(phase_envelope) >= 16:
            phase_fit = _fit_phase_from_peaks(
                phase_envelope, phase_fps, fitted_bpm, offset_seconds
            )
            if phase_fit is not None:
                fitted_bpm, offset_seconds, _matched = phase_fit
        period_ms = 60000.0 / fitted_bpm
        offset_ms = float(offset_seconds * 1000.0 % period_ms)
        # 拍点必须真的落在起音上：拍点处的平均包络不能明显低于全曲平均
        positions = (offset_seconds + np.arange(len(frames)) * (60.0 / fitted_bpm)) * fps
        valid = (positions > 0.0) & (positions < len(envelope) - 2)
        if int(valid.sum()) < int(config.BPM_DETECT_MIN_BEATS):
            continue
        values = np.interp(positions[valid], np.arange(len(envelope)), envelope)
        if float(values.mean()) < float(config.BPM_DETECT_MIN_BEAT_RATIO) * float(envelope.mean()):
            continue
        correlation = _comb_correlation(envelope, fps, fitted_bpm, offset_seconds)
        results.append(
            BpmCandidate(
                bpm=round(float(fitted_bpm), 3),
                score=float(correlation),
                offset_ms=float(offset_ms),
                harmonic=float(harmonic),
            )
        )
    if not results:
        raise BpmDetectionError("没有找到可靠的拍点序列。")

    results.sort(key=lambda item: item.score, reverse=True)
    unique: List[BpmCandidate] = []
    for candidate in results:
        if any(abs(candidate.bpm / old.bpm - 1.0) <= 0.01 for old in unique):
            continue
        unique.append(candidate)
    tolerance = float(config.BPM_DETECT_SCORE_TOLERANCE)
    if len(unique) > 1 and unique[0].score - unique[1].score <= tolerance:
        tied = [
            candidate
            for candidate in unique
            if unique[0].score - candidate.score <= tolerance
        ]
        tied.sort(key=lambda candidate: candidate.bpm)
        first = tied[0]
        if first is not unique[0]:
            unique.remove(first)
            unique.insert(0, first)
    threshold = float(config.BPM_DETECT_MIN_HARMONIC)
    best_harmonic = max(candidate.harmonic for candidate in results)
    if best_harmonic < threshold:
        raise BpmDetectionError(
            f"没有找到可靠的节拍周期（最高谐波强度 {best_harmonic:.2f}，低于阈值 "
            f"{threshold:g}）。"
        )
    return unique[:limit]
