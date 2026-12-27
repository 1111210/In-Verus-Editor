"""音频播放后端：静音时钟、pygame 流式播放与重采样播放。"""

from __future__ import annotations

import bisect
import os
import time
from typing import List, Optional, Tuple

import config
from .deps import _NP, _PYGAME, _ensure_mixer
from .pcm import (
    EFFECT_TAIL_MS,
    STRETCH_FRAME,
    _events_in_range,
    stretch_window_ms,
    time_stretch,
)

class SilentBackend:
    """不发声的时钟后端：保证没有音频依赖时编辑器依然可用（支持倍速）。"""

    name = "silent"
    supports_seek = True

    def __init__(self) -> None:
        self._start = 0.0
        self._base_ms = 0.0
        self._playing = False
        self._length_ms = 300_000.0
        self.rate = 1.0

    def load(self, path: str) -> bool:
        self._length_ms = max(60_000.0, 300_000.0)
        return True

    def unload(self) -> None:
        self.stop()

    def set_rate(self, rate: float) -> None:
        # 变速时保持“当前位置”不变
        self._base_ms = self.position_ms()
        self._start = time.perf_counter()
        self.rate = max(config.RATE_MIN, float(rate))

    def play(self, start_ms: float) -> None:
        self._base_ms = float(start_ms)
        self._start = time.perf_counter()
        self._playing = True

    def stop(self) -> None:
        self._playing = False
        self._base_ms = 0.0

    def pause(self) -> None:
        if self._playing:
            self._base_ms = self.position_ms()
        self._playing = False

    def position_ms(self) -> float:
        if self._playing:
            return self._base_ms + (time.perf_counter() - self._start) * 1000.0 * self.rate
        return self._base_ms

    def poll(self) -> None:
        return

    def set_volume(self, volume: float) -> None:
        return

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def length_ms(self) -> float:
        return self._length_ms


class PygameBackend:  # pragma: no cover - 依赖 pygame
    """流式播放后端（倍速 1.0x）。"""

    name = "pygame.mixer"
    supports_seek = True

    def __init__(self) -> None:
        assert _PYGAME is not None
        _ensure_mixer()
        self._loaded: Optional[str] = None
        self._volume = 1.0
        self._seek_base_ms = 0.0
        self.rate = 1.0

    def load(self, path: str) -> bool:
        if not os.path.isfile(path):
            return False
        _PYGAME.mixer.music.load(path)
        self._loaded = path
        return True

    def unload(self) -> None:
        try:
            _PYGAME.mixer.music.unload()
        except Exception:
            pass
        self._loaded = None

    def set_rate(self, rate: float) -> None:
        # 流式后端不支持变速；倍速由 StretchedSoundBackend 负责
        self._seek_base_ms = self.position_ms()
        self.rate = max(config.RATE_MIN, float(rate))

    def play(self, start_ms: float) -> None:
        self._seek_base_ms = max(0.0, float(start_ms))
        _PYGAME.mixer.music.play(start=self._seek_base_ms / 1000.0)

    def stop(self) -> None:
        _PYGAME.mixer.music.stop()

    def pause(self) -> None:
        _PYGAME.mixer.music.pause()

    def poll(self) -> None:
        return

    def position_ms(self) -> float:
        pos = _PYGAME.mixer.music.get_pos()
        if pos is None or pos < 0:
            return self._seek_base_ms
        return self._seek_base_ms + float(pos)

    def set_volume(self, volume: float) -> None:
        self._volume = float(volume)
        _PYGAME.mixer.music.set_volume(max(0.0, min(1.0, float(volume))))

    @property
    def is_playing(self) -> bool:
        try:
            return bool(_PYGAME.mixer.music.get_busy())
        except Exception:
            return False

    @property
    def length_ms(self) -> float:
        return 0.0


class StretchedSoundBackend:  # pragma: no cover - 依赖 pygame + numpy
    """重采样播放后端：把 PCM 分窗口按倍速拉伸后用 Sound 播放（慢放音调随之变低）。"""

    name = "pygame+resample"
    supports_seek = True

    def __init__(self) -> None:
        assert _PYGAME is not None and _NP is not None
        self.freq, self.size, self.channels = _ensure_mixer()
        self._samples = None
        self._loaded: Optional[str] = None
        self._volume = 1.0
        self.rate = 1.0
        self._channel = None
        # 播放窗口：当前窗口 + 一个排队窗口（见 poll）
        self._anchor: Optional[Tuple[object, float, float]] = None
        self._anchor_time = 0.0
        self._queued: Optional[Tuple[object, float, float]] = None
        self._handed_end_ms = 0.0
        self._playing = False
        self._start_source_ms = 0.0
        self._start_time = 0.0
        self._paused_ms = 0.0
        self._length_ms = 0.0
        # 预计算的音效轨道（歌曲毫秒 + 种类）：合成窗口时直接混进输出
        self._effects: List[Tuple[float, str]] = []
        self._effect_gains: dict = {}
        self._effect_factory = None
        self._effect_cache: dict = {}
        # 窗口起点往左回看多少：把上一个窗口里开始的音效尾巴接着混完（见 _mix_effects）
        self._effect_margin_ms = EFFECT_TAIL_MS

    # ------------------------------------------------------------------ 载入
    def load(self, path: str) -> bool:
        if not os.path.isfile(path):
            return False
        sound = _PYGAME.mixer.Sound(path)
        array = _PYGAME.sndarray.array(sound)
        self._samples = _NP.ascontiguousarray(array)
        self._loaded = path
        self._length_ms = float(self._samples.shape[0]) / self.freq * 1000.0
        self._queued = None
        self._handed_end_ms = 0.0
        return True

    def unload(self) -> None:
        self.stop()
        self._samples = None
        self._loaded = None
        self._queued = None
        self._handed_end_ms = 0.0

    def set_rate(self, rate: float) -> None:
        self._paused_ms = self.position_ms()
        self.rate = max(config.RATE_MIN, float(rate))
        self._queued = None
        self._handed_end_ms = 0.0

    # ------------------------------------------------------------------ 音效
    def set_effects(self, events, factory=None) -> None:
        """设置预先算好、且已按时间排序的音效轨道：events = [(歌曲毫秒, 种类)]。

        只做一次浅拷贝（不排序、不重建时间数组）——时刻表由上层增量维护，
        避免每次编辑都全量重算。factory(kind, rate, channels) 合成波形。
        """
        previous = self._effects
        self._effects = list(events)
        if factory is not None and factory is not self._effect_factory:
            self._effect_factory = factory
            self._effect_cache.clear()      # 换工厂才需要重合成
            self._effect_margin_ms = EFFECT_TAIL_MS
        if self._playing and self._channel is not None and self._anchor is not None:
            # 变化落在当前窗口还没播到的那一段（例如播放中在判定线前方
            # 放了物件）时，光换排队窗口不够：这一段缓冲里永远不会有它
            position = self.position_ms()
            stop = self._anchor[2]
            if _events_in_range(previous, position, stop) != _events_in_range(
                self._effects, position, stop
            ):
                self._apply_now()           # 变化落在当前窗口：立刻重合成
                return
        self._refresh_queued()

    def set_effect_gains(self, gains) -> None:
        """每种音效的音量（0..1）：与歌曲音量互相独立。"""
        self.set_mix(self._volume, gains)

    def set_mix(self, volume: float, gains) -> None:
        """一次设置歌曲音量 + 各音效音量，混音模式下只重合成一次。

        混音模式把歌曲音量烘进缓冲、音效各自带增益，所以两者只有在下次
        合成窗口时才会变 —— 要立刻生效就得重合成正在播的窗口。
        合并成一个入口是为了“同时改音乐与音效音量”时只重合成一次。
        """
        volume = max(0.0, min(1.0, float(volume)))
        normalized = {str(k): float(v) for k, v in gains.items()}
        if abs(volume - self._volume) < 1e-9 and normalized == self._effect_gains:
            return
        self._volume = volume
        self._effect_gains = normalized
        if self._effect_factory is not None:
            self._apply_now()                   # 混音音量：重合成当前窗口
            return
        # 没有混音：音量直接作用于 Sound 通道，立即生效，不需要重合成
        for window in [w for w in (self._anchor, self._queued) if w is not None]:
            try:
                window[0].set_volume(volume)
            except Exception:
                pass

    def _apply_now(self) -> None:
        """让音量 / 时刻表变化立刻生效：重合成正在播的窗口，再补排队窗口。"""
        if self._playing and self._channel is not None and self._anchor is not None:
            if self._restart_current(self.position_ms()):
                self.poll()                     # 立刻补上下一个排队窗口
                return
        self._refresh_queued()

    def _refresh_queued(self) -> None:
        """用当前的时刻表 / 音量重新合成已排队的窗口。

        正在播的窗口已经交给通道、改不了；排队窗口是马上要播的那一段，
        重新合成它就能让改设置 / 编辑在下一个窗口生效，不必等两个窗口
        （约 16 秒）。改动不频繁，一次重合成的代价可以接受。

        只有确认“锚点窗口还在播、排队窗口还没开始”时才替换：排队窗口一旦
        已经开始播，替换会让同一段音乐播两遍（或整段断流），此时按 poll()
        的规则把它滚动成锚点，改动留到下一个窗口。
        """
        if not self._playing or self._queued is None or self._channel is None:
            return
        try:
            playing = self._channel.get_sound()
        except Exception:  # pragma: no cover - 依赖驱动
            return
        if playing is self._queued[0]:
            due = self._anchor_time + (
                (self._queued[1] - self._anchor[1]) / 1000.0 / max(1e-6, self.rate)
            )
            self._anchor = self._queued
            self._anchor_time = due
            self._queued = None
            return
        if self._anchor is None or playing is not self._anchor[0]:
            return                              # 正在切换：这一轮不替换
        window = self._make_window(self._queued[1])
        if window is None:
            return
        try:
            self._channel.queue(window[0])      # 用当前窗口替换被动队列
        except Exception:  # pragma: no cover - 依赖驱动
            return
        self._queued = window

    def _restart_current(self, position_ms: float) -> bool:
        """从当前位置重新合成正在播的窗口（时刻表在没播到的部分变了）。

        已经交给通道的音频改不了：不重合成的话，播放中在判定线前方新增 /
        删除的音效要么不响、要么多响一声。新窗口从当前位置开始，音乐接着
        往下走；正好在响的那一声会被截掉尾巴（音效只有 45ms，代价很小）。
        """
        window = self._make_window(position_ms)
        if window is None:
            return False
        try:
            self._channel.play(window[0])       # 用当前窗口替换播放队列
        except Exception:  # pragma: no cover - 依赖驱动
            return False
        self._anchor = window
        # 让 position_ms() 在新窗口上仍然返回 position_ms（音乐不跳时间）
        self._anchor_time = time.perf_counter() - (
            (float(position_ms) - window[1]) / 1000.0 / max(1e-6, self.rate)
        )
        self._queued = None
        self._handed_end_ms = window[2]
        return True

    def _effect_data(self, kind: str):
        data = self._effect_cache.get(kind)
        if data is None and self._effect_factory is not None:
            data = self._effect_factory(kind, self.freq, self.channels)
            self._effect_cache[kind] = data
            length_ms = float(data.shape[0]) / self.freq * 1000.0
            self._effect_margin_ms = max(self._effect_margin_ms, length_ms)
        return data

    def _mix_effects(self, output, start_ms: float, stop_ms: float) -> None:
        """把落在这一窗口里的音效混进输出缓冲。

        音效按自己的采样长度叠加（不参与歌曲的时间伸缩），所以慢放时
        “滴”声依然是 45ms；输出位置 = (音效时刻 − 窗口起点) / 倍速。
        窗口起点左侧 音效长度 × 倍速 内开始的音效也要回看：它们在本窗口
        里只剩尾巴，不回看就会被窗口边界截断。
        """
        if not self._effects or self._effect_factory is None or output.size == 0:
            return
        rate = max(1e-6, float(self.rate))
        index = bisect.bisect_left(
            self._effects, start_ms - self._effect_margin_ms * rate, key=lambda item: item[0]
        )
        total = int(output.shape[0])
        for position in range(index, len(self._effects)):
            song_ms, kind = self._effects[position]
            if song_ms >= stop_ms:
                break
            data = self._effect_data(kind)
            if data is None:
                continue
            offset = int(round((song_ms - start_ms) / rate * self.freq / 1000.0))
            skip = 0
            if offset < 0:                       # 上一个窗口就开始的音效：接尾巴
                skip = min(int(data.shape[0]), -offset)
                offset = 0
            if offset >= total:
                break
            count = min(int(data.shape[0]) - skip, total - offset)
            if count <= 0:
                continue
            gain = float(self._effect_gains.get(kind, 1.0))
            piece = output[offset:offset + count].astype(_NP.int32)
            mix = data[skip:skip + count].astype(_NP.int32)
            if abs(gain - 1.0) > 1e-9:
                mix = (mix * gain).astype(_NP.int32)
            output[offset:offset + count] = _NP.clip(
                piece + mix, -32768, 32767
            ).astype(_NP.int16)

    # ------------------------------------------------------------------ 播放
    def _make_window(self, start_ms: float):
        if self._samples is None:
            return None
        start = max(0, int(round(start_ms / 1000.0 * self.freq)))
        if start >= self._samples.shape[0]:
            return None
        # 源窗口大小随倍速缩放：输出窗口长度大致固定，单次合成开销可控
        window_ms = stretch_window_ms(self.rate)
        stop = min(
            int(self._samples.shape[0]),
            start + int(round(window_ms / 1000.0 * self.freq)),
        )
        if stop - start < max(2, min(STRETCH_FRAME, int(round(self.freq * 0.05)))):
            return None
        chunk = self._samples[start:stop]
        stretched = time_stretch(chunk, self.rate)
        volume = max(0.0, min(1.0, self._volume))
        if self._effect_factory is not None:
            # 音效混音模式：歌曲音量烘进缓冲，音效按各自音量叠加（两者互不影响）；
            # 通道 / Sound 音量固定 1.0，避免把音效一起缩放
            stretched = _NP.array(stretched, copy=True)
            if volume < 0.999:
                stretched = _NP.clip(
                    stretched.astype(_NP.float32) * volume, -32768, 32767
                ).astype(_NP.int16)
            self._mix_effects(
                stretched, start / self.freq * 1000.0, stop / self.freq * 1000.0
            )
            volume = 1.0
        sound = _PYGAME.sndarray.make_sound(_NP.ascontiguousarray(stretched))
        sound.set_volume(volume)
        return sound, start / self.freq * 1000.0, stop / self.freq * 1000.0

    def play(self, start_ms: float) -> None:
        if self._samples is None:
            return
        self.stop()
        first = self._make_window(start_ms)
        if first is None:
            return
        self._channel = _PYGAME.mixer.Channel(0)
        self._channel.play(first[0])
        self._anchor = first                   # 正在播的窗口
        self._anchor_time = time.perf_counter()
        self._queued = None                    # 已排队的下一个窗口（通道只有一个槽位）
        self._handed_end_ms = first[2]         # 已经交给通道的音频末端（严格单调）
        self._playing = True
        self.poll()

    def poll(self) -> None:
        """每帧调用：维护“当前 + 一个排队”的窗口，保证连续、不重不漏。

        关键：必须等排队的那一段真的开始播了，才把槽位让给下一段。
        只看时间近似判断会让下一段还没开始播就被 Channel.queue() 顶掉，
        那一段就再也听不到（表现就是音乐漏片段），所以以实际播放位置为准。
        """
        if not self._playing or self._channel is None or self._anchor is None:
            return
        now = time.perf_counter()
        try:
            playing = self._channel.get_sound()
        except Exception:  # pragma: no cover - 依赖驱动
            playing = None
        try:
            busy = bool(self._channel.get_busy())
        except Exception:  # pragma: no cover
            busy = True
        # 1) 排队的窗口真的开始播了：换锚点、腾出槽位
        if self._queued is not None:
            due = self._anchor_time + (
                (self._queued[1] - self._anchor[1]) / 1000.0 / max(1e-6, self.rate)
            )
            if playing is self._queued[0]:
                self._anchor = self._queued
                self._anchor_time = due
                self._queued = None
            elif not busy and now > due + 0.25:
                # 通道彻底空了、排队段始终没播出来：从它的位置继续，别停在这里
                self._anchor = self._queued
                self._anchor_time = now
                self._queued = None
        # 2) 断流检测：通道空了且没有排队段 -> 立刻补上
        if not busy and self._queued is None:
            nxt = self._make_window(self._handed_end_ms)
            if nxt is not None:
                self._channel.play(nxt[0])
                self._anchor = nxt
                self._anchor_time = now
                self._queued = None
                self._handed_end_ms = nxt[2]
            return
        # 3) 槽位空着就补一个排队窗口（只有上一段已经在播时才会走到这里）
        if self._queued is None:
            nxt = self._make_window(self._handed_end_ms)
            if nxt is not None:
                self._channel.queue(nxt[0])
                self._queued = nxt
                self._handed_end_ms = nxt[2]

    def stop(self) -> None:
        if self._channel is not None:
            try:
                self._channel.stop()
            except Exception:
                pass
        self._channel = None
        self._queued = None
        self._anchor = None
        self._playing = False
        self._paused_ms = 0.0

    def pause(self) -> None:
        self._paused_ms = self.position_ms()
        if self._channel is not None:
            try:
                self._channel.stop()
            except Exception:
                pass
        self._channel = None
        self._queued = None
        self._anchor = None
        self._playing = False

    def position_ms(self) -> float:
        if not self._playing or self._anchor is None:
            return self._paused_ms
        elapsed = (time.perf_counter() - self._anchor_time) * 1000.0 * self.rate
        position = self._anchor[1] + elapsed
        # 不超过当前窗口末端，也不超过已交给通道的音频末端
        return min(position, self._anchor[2], self._length_ms)

    def set_volume(self, volume: float) -> None:
        self.set_mix(volume, self._effect_gains)

    @property
    def is_playing(self) -> bool:
        if not self._playing:
            return False
        if self._channel is None:
            return False
        try:
            return bool(self._channel.get_busy())
        except Exception:
            return self._playing

    @property
    def length_ms(self) -> float:
        return self._length_ms
