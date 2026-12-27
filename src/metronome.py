"""播放音效：节拍音（打拍器）与打击音效。

* effect_events —— 纯函数，预先算出整条时间轴上所有音效的时刻
  （歌曲毫秒），播放时由音频层直接混进输出流，无需逐帧判断；
* effect_samples —— 按种类合成波形（正弦“滴”声 / 白噪声打击声）。

走的是“预计算 + 混音”：音效在音频窗口合成时按时刻叠加，所以极高 BPM / 掉帧
也不会漏响、迟到；音效各自带音量（音乐 / 节拍音 / 打击音三个音量互相独立）。
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Dict, List, Optional

from model.notes import (
    LaneNote,
    NOTE_FORBIDDEN,
    NOTE_REGION,
    NOTE_SLIDE,
    beat_from_key,
    beat_key,
)

if TYPE_CHECKING:  # 只用于类型标注，避免和 model 包循环导入
    from model.chart import Chart

MODE_OFF = "off"
MODE_BAR = "bar"
MODE_BEAT = "beat"
METRONOME_MODES = (MODE_OFF, MODE_BAR, MODE_BEAT)

LABELS = {
    MODE_OFF: "关闭",
    MODE_BAR: "小节音",
    MODE_BEAT: "节拍音",
}

# 打击音类别（全局设置键与菜单顺序共用这一份定义）
HIT_TAP = "tap"
HIT_HOLD_HEAD = "hold_head"
HIT_HOLD_TAIL = "hold_tail"
HIT_REGION_HEAD = "region_head"
HIT_REGION_INTER = "region_inter"
HIT_FORBIDDEN_HEAD = "forbidden_head"
HIT_FORBIDDEN_INTER = "forbidden_inter"
HIT_SLIDE = "slide"
HIT_KINDS = (
    HIT_TAP,
    HIT_HOLD_HEAD,
    HIT_HOLD_TAIL,
    HIT_REGION_HEAD,
    HIT_REGION_INTER,
    HIT_FORBIDDEN_HEAD,
    HIT_FORBIDDEN_INTER,
    HIT_SLIDE,
)
HIT_LABELS = {
    HIT_TAP: "单键",
    HIT_HOLD_HEAD: "长按头",
    HIT_HOLD_TAIL: "长按尾",
    HIT_REGION_HEAD: "空域（组头）",
    HIT_REGION_INTER: "空域（组间）",
    HIT_FORBIDDEN_HEAD: "禁区（组头）",
    HIT_FORBIDDEN_INTER: "禁区（组间）",
    HIT_SLIDE: "滑键",
}
HIT_EVENT_KIND = "hit"

# 声音参数
SAMPLE_RATE = 44100
CLICK_MS = 45.0            # 短促一声，避免盖住音乐
FADE_MS = 12.0             # 尾部渐隐，消除爆音
BAR_FREQ = 1320.0          # 小节音高一点（更容易和节拍音区分）
BEAT_FREQ = 880.0
VOLUME = 0.20
# 打击音：白噪声（与节拍音同长度、同包络、同基准音量）
HIT_NOISE_SEED = 20240929


def default_hit_sounds(enabled: bool = True) -> Dict[str, bool]:
    """默认各类开关；长按尾是新增音源，默认关闭以保留原有可听结果。"""
    values = {kind: bool(enabled) for kind in HIT_KINDS}
    if enabled:
        values[HIT_HOLD_TAIL] = False
    return values


def normalize_hit_sounds(
    value: object, legacy_enabled: bool = True
) -> Dict[str, bool]:
    """把各类开关规整为完整字典；缺少新设置时按旧总开关迁移。"""
    if not isinstance(legacy_enabled, bool):
        legacy_enabled = True
    result = default_hit_sounds(legacy_enabled)
    if isinstance(value, Mapping):
        for kind in HIT_KINDS:
            if kind in value and isinstance(value[kind], bool):
                result[kind] = value[kind]
    return result


def click_samples(freq: float, sample_rate: int = SAMPLE_RATE, channels: int = 1):
    """合成一声“滴”（长度固定为 CLICK_MS 毫秒，与播放倍速无关）。

    返回 numpy 数组（int16）。播放倍速只影响歌曲：节拍音走独立的
    pygame.mixer.Sound 通道，不做时间伸缩，所以慢放时这一声依然是这么长。
    """
    import numpy as np

    total = max(1, int(sample_rate * CLICK_MS / 1000.0))
    fade = max(1, int(sample_rate * FADE_MS / 1000.0))
    phase = np.arange(total, dtype=np.float32) / float(sample_rate)
    wave = np.sin(2.0 * np.pi * freq * phase).astype(np.float32)
    tail = np.ones(total, dtype=np.float32)
    fade_len = min(fade, total)
    tail[total - fade_len:] = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
    data = (wave * tail * 32767.0 * VOLUME).astype(np.int16)
    if channels > 1:
        data = np.repeat(data.reshape(-1, 1), channels, axis=1)
    return np.ascontiguousarray(data)


def hit_samples(sample_rate: int = SAMPLE_RATE, channels: int = 1):
    """合成一声“打击音”：白噪声，长度 / 包络 / 基准音量都与节拍音一致。"""
    import numpy as np

    total = max(1, int(sample_rate * CLICK_MS / 1000.0))
    fade = max(1, int(sample_rate * FADE_MS / 1000.0))
    rng = np.random.default_rng(HIT_NOISE_SEED)
    wave = rng.uniform(-1.0, 1.0, size=total).astype(np.float32)
    tail = np.ones(total, dtype=np.float32)
    fade_len = min(fade, total)
    tail[total - fade_len:] = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
    data = (wave * tail * 32767.0 * VOLUME).astype(np.int16)
    if channels > 1:
        data = np.repeat(data.reshape(-1, 1), channels, axis=1)
    return np.ascontiguousarray(data)


def effect_samples(kind: str, sample_rate: int = SAMPLE_RATE, channels: int = 1):
    """按音效种类合成波形（供音频层直接混进输出）。"""
    if kind == HIT_EVENT_KIND:
        return hit_samples(sample_rate, channels)
    freq = BAR_FREQ if kind == "bar" else BEAT_FREQ
    return click_samples(freq, sample_rate, channels)


def _chart_end_ms(chart: "Chart") -> float:
    """谱面最后一个物件的结束时刻（歌曲毫秒；没有物件时为 0）。"""
    end_beat = 0.0
    for note in chart.all_notes():
        end_beat = max(end_beat, float(note.tail_beat))
    return chart.timing.beat_to_song_ms(end_beat)


def hit_event_streams(
    chart: "Chart", until_ms: Optional[float] = None
) -> Dict[str, List[float]]:
    """按各类来源生成已排序、类内按拍去重的歌曲毫秒流。

    空域与禁区的归属分别读取各自的派生缓存；所有类别共用整数拍键去重，再换算为毫秒，
    同一时刻不同类别是否合并由选择开关后的 ``select_hit_events`` 处理。
    """
    timing = chart.timing
    end_ms = float(until_ms) if until_ms is not None else _chart_end_ms(chart)
    ticks: Dict[str, set[int]] = {kind: set() for kind in HIT_KINDS}
    region_heads = chart.region_head_ids()
    forbidden_heads = chart.forbidden_region_head_ids()
    for note in chart.sorted_notes():
        if isinstance(note, LaneNote):
            if note.is_hold:
                ticks[HIT_HOLD_HEAD].add(beat_key(note.beat_start))
                ticks[HIT_HOLD_TAIL].add(beat_key(note.beat_end))
            else:
                ticks[HIT_TAP].add(beat_key(note.beat_start))
        elif note.kind == NOTE_REGION:
            kind = (
                HIT_REGION_HEAD
                if note.id in region_heads
                else HIT_REGION_INTER
            )
            ticks[kind].add(beat_key(note.beat_start))
        elif note.kind == NOTE_FORBIDDEN:
            kind = (
                HIT_FORBIDDEN_HEAD
                if note.id in forbidden_heads
                else HIT_FORBIDDEN_INTER
            )
            ticks[kind].add(beat_key(note.beat_start))
        elif note.kind == NOTE_SLIDE:
            ticks[HIT_SLIDE].add(beat_key(note.head_beat))
    streams: Dict[str, List[float]] = {}
    for kind in HIT_KINDS:
        times: List[float] = []
        for value in sorted(ticks[kind]):
            ms = timing.beat_to_song_ms(beat_from_key(value))
            if ms <= end_ms:
                times.append(ms)
        streams[kind] = times
    return streams


def select_hit_events(
    streams: Mapping[str, Sequence[float]],
    hit_sounds: Mapping[str, object],
    until_ms: Optional[float] = None,
) -> List[tuple]:
    """选择已开启的类别并合成统一打击音时刻表。

    不同类别命中同一歌曲毫秒时只保留一条，输出仍沿用现有的 ``hit`` 音色。
    """
    enabled = [
        streams.get(kind, ())
        for kind in HIT_KINDS
        if hit_sounds.get(kind, False)
    ]
    if not enabled:
        return []
    events: List[tuple] = []
    previous: Optional[float] = None
    for ms in heapq.merge(*enabled):
        if until_ms is not None and ms > float(until_ms):
            break
        if previous is not None and ms == previous:
            continue
        events.append((ms, HIT_EVENT_KIND))
        previous = ms
    return events


def effect_events(
    chart: "Chart",
    mode: str = MODE_OFF,
    hit_enabled: bool = True,
    until_ms: Optional[float] = None,
    hit_sounds: Optional[Mapping[str, object]] = None,
) -> List[tuple]:
    """预先算出整条时间轴上所有音效的歌曲毫秒时刻。

    * 节拍音：MODE_BAR 取小节线（BPM 变更处一定有），MODE_BEAT 取整数拍；
    * 打击音：按各类来源取时刻，同一时刻只响一声，共用现有 hit 音色；
    * 未提供 ``hit_sounds`` 时，``hit_enabled`` 沿用旧总开关语义（不含长按尾）；
    * 返回按时间排序的 [(song_ms, kind)]，kind ∈ bar / beat / hit。

    音频层按这张表把音效混进输出流；起播位置之前的条目不会被混（等于
    “跳转 / 暂停恢复不补发一串滴声”）。
    """
    timing = chart.timing
    events: List[tuple] = []
    end_ms = float(until_ms) if until_ms else _chart_end_ms(chart)
    if mode in (MODE_BAR, MODE_BEAT):
        end_beat = timing.song_ms_to_beat(end_ms)
        if mode == MODE_BAR:
            for beat in timing.bar_lines(0.0, end_beat):
                events.append((timing.beat_to_song_ms(float(beat)), "bar"))
        else:
            last = int(math.floor(end_beat)) + 1
            for beat in range(0, max(0, last)):
                events.append((timing.beat_to_song_ms(float(beat)), "beat"))
    sounds = (
        normalize_hit_sounds(hit_sounds)
        if hit_sounds is not None
        else default_hit_sounds(bool(hit_enabled))
    )
    if any(sounds.values()):
        streams = hit_event_streams(chart, end_ms)
        events.extend(select_hit_events(streams, sounds, end_ms))
    events.sort(key=lambda item: (item[0], item[1]))
    return events
