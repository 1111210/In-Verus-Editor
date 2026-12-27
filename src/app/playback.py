"""播放控制：音频门面、倍速、音效时刻表与自动停止判据。"""

from __future__ import annotations
import os
from typing import Optional
import config
from audio import (
    AudioPlayer,
    audio_backend_name,
    audio_silent_reason,
)
from chart_io import chart_audio_path
from metronome import HIT_KINDS
from metronome import LABELS as METRONOME_LABELS
from metronome import (
    MODE_BAR,
    MODE_OFF,
    effect_events,
    effect_samples,
    hit_event_streams,
    select_hit_events,
)


def should_stop_playback(
    now_seconds: float,
    chart_end_seconds: float,
    music_end_seconds: Optional[float],
    margin: float = config.PLAY_END_MARGIN_SECONDS,
) -> bool:
    """自动停止判据：音乐与谱面都播完 margin 秒后才停。

    music_end_seconds 是音乐播完时的播放位置（秒）；None 表示音乐永远不会结束，
    例如没有载入歌曲时的静音时钟，这时不会自动停止。
    """
    if music_end_seconds is None:
        return False
    return (
        now_seconds > music_end_seconds + margin
        and now_seconds > chart_end_seconds + margin
    )


class PlaybackController:
    """音频播放、倍速、音效时刻表与自动停止控制器。"""

    def __init__(
        self, document, view, editor_settings, status, sync_toolbar
    ) -> None:
        self.document = document
        self.view = view
        self.editor_settings = editor_settings
        self.status = status
        self._sync_toolbar = sync_toolbar
        self.audio = AudioPlayer()
        self.audio.enable_effects(effect_samples)

        # 节拍音 / 打击音的时刻表缓存（按页面版本增量更新）。
        self._effects_clicks: list = []
        self._effects_hits: list = []
        self._effects_merged: list = []
        self._effects_hit_streams: dict = {}
        self._effects_clicks_key = None
        self._effects_hits_key = None
        self._effects_hit_streams_key = None
        self._effects_scope_key = None
        self._effects_bucket = 0
        self._music_end_seconds = None



    def advance(self) -> None:
        if not self.audio.is_playing:
            return
        timing = self.document.chart.timing
        song_ms = self.audio.heard_position_ms()
        beat = timing.song_ms_to_beat(song_ms)
        self.view.current_beat = beat
        self.view.sync_lane_count_mode()
        backend = getattr(self.audio, "backend", None)
        if backend is not None and not getattr(backend, "is_playing", True):
            if self._music_end_seconds is None:
                self._music_end_seconds = song_ms / 1000.0
        _, chart_end_beat = self.document.chart.beat_bounds()
        chart_end_seconds = timing.beat_to_song_ms(chart_end_beat) / 1000.0
        if should_stop_playback(
            song_ms / 1000.0, chart_end_seconds, self._music_end_seconds
        ):
            self.pause()
            self.status("播放结束")


    def refresh_effects(
        self, refilter: bool = False, from_ms: Optional[float] = None
    ) -> None:
        """把节拍音 / 打击音的时刻表交给音频层；无变化时只比较缓存键。"""
        chart = self.document.chart
        settings = self.editor_settings
        timing = chart.timing
        length_ms = self.audio.length_ms
        scope_key = (self.document.content_version, int(length_ms // 30000.0))
        if scope_key != self._effects_scope_key:
            _, end_beat = chart.beat_bounds()
            end_ms = max(length_ms, timing.beat_to_song_ms(end_beat) + 4000.0)
            self._effects_bucket = int(end_ms // 30000.0)
            self._effects_scope_key = scope_key
        bucket = self._effects_bucket
        until_ms = (bucket + 1) * 30000.0
        base_key = (
            timing.offset_ms,
            tuple((seg.start_beat, seg.bpm, seg.beats_per_bar) for seg in timing.segments),
            bucket,
        )
        clicks_key = (settings.metronome, base_key)
        streams_key = (self.document.content_version, base_key)
        enabled_key = tuple(
            bool(settings.hit_sounds.get(kind, False)) for kind in HIT_KINDS
        )
        hits_key = (streams_key, enabled_key)
        changed = False
        if clicks_key != self._effects_clicks_key:
            self._effects_clicks = effect_events(chart, settings.metronome, False, until_ms)
            self._effects_clicks_key = clicks_key
            changed = True
        if streams_key != self._effects_hit_streams_key:
            self._effects_hit_streams = hit_event_streams(chart, until_ms)
            self._effects_hit_streams_key = streams_key
        if hits_key != self._effects_hits_key:
            self._effects_hits = select_hit_events(
                self._effects_hit_streams, settings.hit_sounds
            )
            self._effects_hits_key = hits_key
            changed = True
        if changed:
            self._effects_merged = sorted(self._effects_clicks + self._effects_hits)
        if not changed and not refilter:
            return
        start_ms = self.audio.position_ms() if from_ms is None else float(from_ms)
        self.audio.set_effects(
            [item for item in self._effects_merged if item[0] > start_ms + 1e-6]
        )


    def set_metronome(self, mode: str) -> None:
        if mode not in METRONOME_LABELS:
            return
        self.editor_settings.metronome = mode
        self.refresh_effects()
        if mode == MODE_OFF:
            self.status("节拍音已关闭")
            return
        detail = "每小节响一声" if mode == MODE_BAR else "每拍响一声"
        if not self.audio.usable_audio:
            self.status(f"节拍音已开启：{detail}，但当前音频设备不可用")
        else:
            self.status(f"节拍音已开启：{detail}")
        self._sync_toolbar()


    def load_audio(self) -> None:
        path = chart_audio_path(self.document.path, self.document.chart)
        ok = self.audio.load(path)
        self.audio.latency_ms = self.editor_settings.audio_latency_ms
        if path is None and self.document.chart.metadata.audio_file:
            self.status(f"未找到音频文件：{self.document.chart.metadata.audio_file}")
        elif path and not ok:
            self.status(
                f"音频载入失败（后端 {audio_backend_name()}）：{os.path.basename(path)}"
            )


    def play(self) -> None:
        if self.audio.path is None:
            self.load_audio()
        self._music_end_seconds = None
        timing = self.document.chart.timing
        self.audio.latency_ms = self.editor_settings.audio_latency_ms
        song_ms = timing.beat_to_song_ms(self.view.current_beat)
        self.refresh_effects(refilter=True, from_ms=song_ms)
        self.audio.play(song_ms)
        reason = audio_silent_reason()
        notes = []
        if self.audio.path is None:
            notes.append("未载入歌曲")
        if reason:
            notes.append(f"静音：{reason}")
        note = f"（{'；'.join(notes)}）" if notes else ""
        self.status(f"从第 {self.view.current_beat:.3f} 拍开始播放{note}")


    def pause(self) -> None:
        timing = self.document.chart.timing
        heard = self.audio.heard_position_ms()
        beat = self.view.snap_beat(timing.song_ms_to_beat(heard))
        self.audio.pause()
        self.view.set_beat(beat)
        self.audio.seek_ms(timing.beat_to_song_ms(self.view.current_beat))
        self.status(f"已暂停：判定线吸附到第 {self.view.current_beat:.3f} 拍")


    def stop_playback(self) -> None:
        if self.audio.is_playing:
            self.pause()


    def toggle_play(self) -> None:
        if self.audio.is_playing:
            self.pause()
        else:
            self.play()


    def set_rate(self, rate: float, announce: bool = True) -> None:
        rate = config.clamp_rate(rate)
        if abs(rate - self.audio.rate) < 1e-9:
            self._sync_toolbar()
            return
        self.audio.set_rate(rate)
        paused = self.audio.paused_by_rate_change
        if announce:
            tone = "（变调）" if self.audio.stretch_active else ""
            extra = "" if self.audio.usable_audio else "（静音）"
            note = "，已自动暂停" if paused else ""
            self.status(f"播放倍速：{config.format_rate(rate)}{tone}{extra}{note}")
        self._sync_toolbar()


    def increase_rate(self) -> None:
        self.set_rate(config.step_rate(self.audio.rate, 1))


    def decrease_rate(self) -> None:
        self.set_rate(config.step_rate(self.audio.rate, -1))


    def apply_volumes(self) -> None:
        settings = self.editor_settings
        self.audio.set_mix(
            settings.music_volume,
            {
                "bar": settings.metronome_volume,
                "beat": settings.metronome_volume,
                "hit": settings.hit_volume,
            },
        )
        self.refresh_effects()
