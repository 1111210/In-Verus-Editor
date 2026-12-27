"""AudioPlayer：面向编辑器的音频门面、倍速、延迟与静音回退。"""

from __future__ import annotations

import os
from typing import List, Optional, Tuple

import config
from .backends import PygameBackend, SilentBackend, StretchedSoundBackend
from .deps import (
    STRETCH_AVAILABLE,
    _PYGAME,
    _ensure_mixer,
    _init_mixer,
    set_mixer_error,
)
from .formats import audio_file_sample_rate

class AudioPlayer:
    """对上层暴露的音频接口：以“歌曲原始毫秒位置”为单位。"""

    def __init__(self) -> None:
        self.rate = config.DEFAULT_RATE
        self.path: Optional[str] = None
        self.latency_ms = 0.0
        self._playing = False
        self._paused_at_ms = 0.0
        # 歌曲音量（重采样后端重建后要重新套用）
        self._volume = 1.0
        # 出问题时的说明（界面会显示）
        self.last_error = ""
        # 上次改倍速时是否因为正在播放而自动暂停
        self.paused_by_rate_change = False
        # 没有音频文件时用静音时钟推进（pygame.music 没有载入文件时不会走时间）
        self._silent_clock = SilentBackend()
        self._plain_backend = self._create_plain_backend()
        self._stretch_backend = None
        self.backend = self._plain_backend
        # 预计算的音效轨道（编辑器用）：[(歌曲毫秒, 种类)] + 各自音量 + 波形工厂
        self._effects: List[Tuple[float, str]] = []
        self._effect_gains: dict = {}
        self._effect_factory = None

    # ------------------------------------------------------------------ 后端
    @staticmethod
    def _create_plain_backend():
        if _PYGAME is not None:
            try:
                backend = PygameBackend()
            except Exception as exc:  # pragma: no cover - 依赖音频设备
                set_mixer_error(f"{type(exc).__name__}: {exc}".strip())
            else:
                set_mixer_error(None)
                return backend
        return SilentBackend()

    def _rebuild_backends(self) -> None:
        """按当前 mixer 格式重建后端。

        采样率切换后旧的 Sound 缓存全部失效，必须丢弃重来。
        """
        self._plain_backend = self._create_plain_backend()
        self._stretch_backend = None
        self.backend = self._plain_backend

    def _configure_mixer_for(self, path: str) -> bool:
        """按音频文件的原始采样率初始化 mixer，避免 SDL 重采样改变播放速度。

        SDL 的 48k↔44.1k 重采样实测会把歌曲时长改变约 0.05%～0.09%，
        对长歌来说就是逐渐累积的音画偏移。能按文件原生采样率播放时就
        不要让 mixer 重采样。
        """
        if _PYGAME is None:
            return False
        native = audio_file_sample_rate(path)
        if not native:
            return False
        info = _PYGAME.mixer.get_init()
        current = int(info[0]) if info else None
        if current == native:
            return False
        try:
            actual = _init_mixer(native)
        except Exception as exc:  # pragma: no cover - 依赖音频设备
            # 原生采样率打不开时退回原采样率，宁可重采样也不要丢播放设备
            try:
                if current:
                    _init_mixer(current)
                else:
                    _ensure_mixer()
            except Exception:
                pass
            set_mixer_error(f"{type(exc).__name__}: {exc}".strip())
            self.last_error = (
                f"无法按 {native} Hz 打开音频设备，已回退；"
                "音频可能被重采样并产生轻微时序漂移"
            )
            self._rebuild_backends()
            return False
        if actual[0] != native:
            self.last_error = (
                f"音频设备实际采样率 {actual[0]} Hz（文件为 {native} Hz），"
                "音频可能被重采样并产生轻微时序漂移"
            )
        else:
            self.last_error = ""
            set_mixer_error(None)
        self._rebuild_backends()
        return True

    def _select_backend(self, path: Optional[str] = None):
        # path 传入“即将载入的歌曲”：load() 会先把 self.path 清空，
        # 只按 self.path 判断会把刚载入的歌曲误判成“没有歌曲”而退回静音时钟
        # （表现就是打开谱面后第一次播放没有声音）。
        target = self.path if path is None else path
        if not target:
            return self._silent_clock
        # 只要不是 1.0x 就必须用重采样后端（< 1 慢放，> 1 加速）；
        # 启用音效混音时也必须用它（普通流式后端无法把音效混进输出）
        want_stretch = abs(self.rate - 1.0) > 1e-9 or self._effect_factory is not None
        if want_stretch and STRETCH_AVAILABLE:
            if self._stretch_backend is None:
                try:
                    self._stretch_backend = StretchedSoundBackend()
                except Exception:  # pragma: no cover - 无音频设备
                    self._stretch_backend = None
            if self._stretch_backend is not None:
                return self._stretch_backend
        return self._plain_backend

    @property
    def stretch_active(self) -> bool:
        return isinstance(self.backend, StretchedSoundBackend)

    # ------------------------------------------------------------------ 音效
    def enable_effects(self, factory) -> None:
        """启用“音效混音”路径：后端优先选择可混音的重采样后端。

        factory(kind, sample_rate, channels) 按种类合成波形。
        """
        self._effect_factory = factory
        backend = self._select_backend()
        if backend is self.backend:
            self._sync_effects()
            self._apply_volume()
            return
        position = self.position_ms()
        was_playing = self._playing
        self._stop_all_backends()
        self._reload_backend(backend)
        self._paused_at_ms = position
        self._playing = False
        if was_playing and self.path:
            self.play(position)

    def set_effects(self, events) -> None:
        """设置预先算好、已排序的音效轨道：events = [(歌曲毫秒, 种类)]。"""
        self._effects = list(events)
        self._sync_effects()

    def set_effect_gains(self, gains) -> None:
        """音效各自的音量（0..1）：与歌曲音量互相独立。"""
        self._effect_gains = {str(k): float(v) for k, v in gains.items()}
        if isinstance(self.backend, StretchedSoundBackend):
            self.backend.set_effect_gains(self._effect_gains)

    def set_mix(self, volume: float, gains) -> None:
        """一次设置歌曲音量 + 音效音量：混音模式下只重合成一次窗口。"""
        self._volume = float(volume)
        self._effect_gains = {str(k): float(v) for k, v in gains.items()}
        if isinstance(self.backend, StretchedSoundBackend):
            try:
                self.backend.set_mix(float(volume), self._effect_gains)
            except Exception:                        # pragma: no cover
                pass
            return
        self.set_volume(volume)

    def _sync_effects(self) -> None:
        if isinstance(self.backend, StretchedSoundBackend):
            self.backend.set_effects(self._effects, self._effect_factory)
            self.backend.set_effect_gains(self._effect_gains)

    def _reload_backend(self, backend) -> None:
        """换后端：载入当前歌曲、套用倍速，并把音效轨道同步过去。"""
        self.backend = backend
        if self.path:
            try:
                if not backend.load(self.path):      # pragma: no cover - 载入失败
                    self.backend = self._plain_backend
            except Exception:                        # pragma: no cover
                self.backend = self._plain_backend
        try:
            self.backend.set_rate(self.rate)
        except Exception:                            # pragma: no cover
            pass
        self._sync_effects()
        self._apply_volume()

    def _apply_volume(self) -> None:
        """把当前歌曲 / 音效音量套用到当前后端。"""
        try:
            self.backend.set_volume(float(self._volume))
        except Exception:                            # pragma: no cover
            pass
        if isinstance(self.backend, StretchedSoundBackend):
            try:
                self.backend.set_mix(float(self._volume), self._effect_gains)
            except Exception:                        # pragma: no cover
                pass

    @property
    def length_ms(self) -> float:
        """当前后端知道的歌曲长度（毫秒；未知时为 0）。"""
        try:
            return float(self.backend.length_ms)
        except Exception:                            # pragma: no cover
            return 0.0

    # ------------------------------------------------------------------ 属性
    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def usable_audio(self) -> bool:
        return self.backend.name != "silent"

    # ------------------------------------------------------------------ 载入
    def load(self, path: Optional[str]) -> bool:
        self.stop()
        self.path = None
        self.last_error = ""
        if path and os.path.isfile(path):
            self._configure_mixer_for(path)
        self.backend = self._select_backend(path)
        if not path or not os.path.isfile(path):
            # 未载入歌曲：用静音时钟，播放时判定线照常前进（不会一点播放就立刻“结束”）
            self.backend = self._silent_clock
            self.backend.set_rate(self.rate)
            return False
        try:
            ok = self.backend.load(path)
        except Exception:
            ok = False
        if not ok and self.backend is not self._plain_backend:
            # 拉伸后端失败时退回普通后端
            self.backend = self._plain_backend
            try:
                ok = self.backend.load(path)
            except Exception:
                ok = False
        if ok:
            self.path = path
            self.backend.set_rate(self.rate)
            self._sync_effects()
            self._apply_volume()
        return ok

    def unload(self) -> None:
        """停止并释放当前音频文件（Windows 下会解除文件占用）。"""
        self.stop()
        for backend in (self._plain_backend, self._stretch_backend):
            if backend is None:
                continue
            try:
                backend.unload()
            except Exception:
                pass
        self.path = None

    # ------------------------------------------------------------------ 倍速
    def set_rate(self, rate: float) -> None:
        """设置播放倍速（下限 config.RATE_MIN）：慢放通过重采样实现，音调随之变低。"""
        rate = round(max(config.RATE_MIN, min(config.RATE_LIMIT_MAX, float(rate))), 2)
        if abs(rate - self.rate) < 1e-9:
            return
        was_playing = self._playing
        position = self.position_ms()
        self.rate = rate
        # 切换后端前先停掉当前后端，避免两路声音同时输出
        self._stop_all_backends()
        backend = self._select_backend()
        if backend is not self.backend:
            self._reload_backend(backend)
        else:
            try:
                self.backend.set_rate(self.rate)
            except Exception:  # pragma: no cover
                pass
            self._sync_effects()
        self._paused_at_ms = position
        self._playing = False
        # 播放中切倍速会切换后端（普通 ↔ 重采样），两段音频很难无缝接力：
        # 这里一律自动暂停在当前位置，按空格即可用新倍速继续（界面会提示）。
        self.paused_by_rate_change = bool(was_playing)

    # ------------------------------------------------------------------ 控制
    def play(self, song_ms: float) -> None:
        start = max(0.0, float(song_ms))
        try:
            self.backend.play(start)
        except Exception as exc:  # pragma: no cover - 后端异常
            # 拉伸合成失败时退回普通播放（听得见，只是不慢放），
            # 不静默切成静音时钟（那样音乐就“没了”）
            self._fallback_plain(f"慢放合成失败（{exc}），已回到 1.0x 播放")
            try:
                self.backend.play(start)
            except Exception:
                self.backend = SilentBackend()
                self.backend.set_rate(self.rate)
                self.backend.play(start)
        self._playing = True
        self._paused_at_ms = start

    def pause(self) -> float:
        """暂停并返回当前歌曲位置（毫秒）。"""
        position = self.position_ms()
        self._stop_all_backends()
        self._playing = False
        self._paused_at_ms = position
        return position

    def stop(self) -> None:
        self._stop_all_backends()
        self._playing = False
        self._paused_at_ms = 0.0

    def _stop_all_backends(self) -> None:
        """把所有后端都停掉。

        切换倍速（拉伸后端 ↔ 普通后端）时，被换下的后端也要停：只停当前后端的话
        它还会继续出声（听感是“按了暂停 / 停止以后声音还响一会儿”）。这里连同
        队列里的窗口一起清掉，并停掉混音器里所有通道，确保立刻静音。
        """
        for backend in (self.backend, self._plain_backend, self._stretch_backend):
            if backend is None:
                continue
            try:
                backend.stop()
            except Exception:
                pass
        if _PYGAME is not None:
            try:
                _PYGAME.mixer.stop()      # 连排队等待播放的窗口一起清空
            except Exception:  # pragma: no cover
                pass

    def poll(self) -> None:
        """每帧调用：拉伸后端用它提前准备后续窗口。"""
        try:
            self.backend.poll()
        except Exception as exc:  # pragma: no cover
            self._fallback_plain(f"慢放合成失败（{exc}），已回到 1.0x 播放")

    def _fallback_plain(self, reason: str) -> None:
        """拉伸后端出问题时退回普通后端（保持可听，并把原因告诉界面）。"""
        if self.backend is self._plain_backend:
            return
        was_playing = self._playing
        position = self.position_ms()
        self.rate = config.RATE_MAX
        self.backend = self._plain_backend
        if self.path:
            try:
                self._plain_backend.load(self.path)
                self._plain_backend.set_rate(1.0)
            except Exception:
                pass
        self.last_error = reason
        self._playing = False
        self._apply_volume()
        if was_playing and self.path:
            try:
                self.play(position)
            except Exception:
                pass

    def set_volume(self, volume: float) -> None:
        self._volume = float(volume)
        try:
            self.backend.set_volume(volume)
        except Exception:
            pass

    def seek_ms(self, song_ms: float) -> None:
        """把播放位置移动到指定毫秒处（暂停状态下也生效）。"""
        position = max(0.0, float(song_ms))
        was_playing = self._playing
        self._paused_at_ms = position
        if was_playing:
            self.play(position)

    # ------------------------------------------------------------------ 位置
    def position_ms(self) -> float:
        if not self._playing:
            return self._paused_at_ms
        try:
            raw = float(self.backend.position_ms())
        except Exception:
            raw = self._paused_at_ms
        return max(0.0, raw)

    def heard_position_ms(self) -> float:
        """耳朵实际听到的位置（考虑系统音频延迟）。"""
        position = self.position_ms()
        if self.usable_audio:
            # 延迟是真实时间：慢放时真实 1ms 只推进 rate ms 的歌曲时间，
            # 所以要按倍速缩放，否则延迟补偿会被倍速放大/缩小。
            position -= self.latency_ms * self.rate
        return max(0.0, position)
