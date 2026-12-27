"""自动测定 BPM 向导（Qt）：确认 -> 分析 -> 选择候选。"""

from __future__ import annotations

import dataclasses
import threading
import time
from typing import Any, List, Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import config
from ..theme import Theme


class BpmWizardDialog(QDialog):
    """三步向导；返回选中的 BpmCandidate，放弃时返回 None。"""

    def __init__(self, parent, theme: Theme, audio_path: str) -> None:
        super().__init__(parent)
        self.theme = theme
        self.audio_path = audio_path
        self.result: Optional[Any] = None
        self._candidates: List[Any] = []
        self._worker_result = None
        self._worker: Optional[threading.Thread] = None
        self._closed = False
        self._started_at = 0.0
        self.setWindowTitle("自动测定 BPM")
        self.setModal(True)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(120)
        self._poll_timer.timeout.connect(self._poll)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        self.pages = QStackedWidget(self)
        root.addWidget(self.pages)
        self._build_pages()
        self.pages.setCurrentIndex(0)
        self.adjustSize()

    def _build_pages(self) -> None:
        intro = QWidget()
        intro_layout = QVBoxLayout(intro)
        intro_label = QLabel(
            "自动测定 BPM 会清空当前 BPM 列表，改为从第 0 拍开始、"
            "每小节 4 拍的单一 BPM，只适用于全曲速度不变的音频。是否继续？"
        )
        intro_label.setWordWrap(True)
        intro_layout.addWidget(intro_label)
        intro_row = QHBoxLayout()
        intro_row.addStretch(1)
        abandon = QPushButton("放弃")
        abandon.clicked.connect(self._abandon)
        proceed = QPushButton("继续")
        proceed.setDefault(True)
        proceed.clicked.connect(self._begin)
        intro_row.addWidget(abandon)
        intro_row.addWidget(proceed)
        intro_layout.addLayout(intro_row)
        self.pages.addWidget(intro)

        progress = QWidget()
        progress_layout = QVBoxLayout(progress)
        progress_layout.addWidget(QLabel("正在分析音频并测定 BPM…"))
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMinimumWidth(420)
        progress_layout.addWidget(self.progress)
        self.elapsed = QLabel("")
        self.elapsed.setProperty("dim", True)
        progress_layout.addWidget(self.elapsed)
        progress_layout.addStretch(1)
        self.pages.addWidget(progress)

        choose = QWidget()
        choose_layout = QVBoxLayout(choose)
        self.choose_title = QLabel("选择 BPM（周期强度优先）")
        choose_layout.addWidget(self.choose_title)
        self.listbox = QListWidget()
        self.listbox.setMinimumSize(480, 210)
        self.listbox.itemDoubleClicked.connect(lambda _item: self._use_selected())
        choose_layout.addWidget(self.listbox, 1)
        self.choose_note = QLabel("")
        self.choose_note.setWordWrap(True)
        self.choose_note.setProperty("dim", True)
        choose_layout.addWidget(self.choose_note)
        row = QHBoxLayout()
        self.scale_buttons: List[QPushButton] = []
        for label, factor in (("÷2", 0.5), ("×2", 2.0)):
            button = QPushButton(label)
            button.clicked.connect(lambda _c=False, f=factor: self._scale_selected(f))
            button.setFixedWidth(48)
            row.addWidget(button)
            self.scale_buttons.append(button)
        row.addStretch(1)
        abandon = QPushButton("放弃")
        abandon.clicked.connect(self._abandon)
        self.use_button = QPushButton("使用所选 BPM")
        self.use_button.setDefault(True)
        self.use_button.clicked.connect(self._use_selected)
        row.addWidget(abandon)
        row.addWidget(self.use_button)
        choose_layout.addLayout(row)
        self.pages.addWidget(choose)

    # ---------------------------------------------------------------- 流程
    def _begin(self) -> None:
        self.pages.setCurrentIndex(1)
        self._started_at = time.perf_counter()
        self.elapsed.setText("已用 0.0 秒")
        QTimer.singleShot(50, self._load_and_run)

    def _load_and_run(self) -> None:
        if self._closed:
            return
        try:
            loaded = audio_load(self.audio_path)
        except Exception as exc:  # noqa: BLE001
            self._finish([], str(exc))
            return
        if loaded is None:
            self._finish([], "无法读取音频；请确认当前谱面已载入可用的音频文件。")
            return
        samples, sample_rate = loaded
        self._worker = threading.Thread(
            target=self._worker_run, args=(samples, sample_rate), daemon=True
        )
        self._worker.start()
        self._poll_timer.start()
        self._poll()

    def _worker_run(self, samples, sample_rate: int) -> None:
        try:
            import bpm_detect
        except Exception as exc:  # noqa: BLE001
            self._worker_result = ([], f"分析失败：{exc}")
            return
        try:
            candidates = bpm_detect.detect_bpm(samples, sample_rate)
        except bpm_detect.BpmDetectionError as exc:
            self._worker_result = ([], str(exc))
        except Exception as exc:  # noqa: BLE001
            self._worker_result = ([], f"分析失败：{exc}")
        else:
            self._worker_result = (candidates, None)

    def _poll(self) -> None:
        if self._closed:
            return
        if self._worker_result is None:
            elapsed = time.perf_counter() - self._started_at
            self.elapsed.setText(f"已用 {elapsed:.1f} 秒")
            return
        self._poll_timer.stop()
        candidates, error = self._worker_result
        self._finish(candidates, error)

    def _finish(self, candidates: List[Any], error: Optional[str]) -> None:
        if self._closed:
            return
        self._candidates = list(candidates)
        self.listbox.clear()
        if error or not self._candidates:
            self.choose_title.setText("测定失败")
            self.choose_note.setText(error or "没有找到可靠的 BPM 候选。")
            self._set_actions_enabled(False)
        else:
            self.choose_title.setText("选择 BPM（周期强度优先）")
            for candidate in self._candidates:
                self.listbox.addItem(
                    f"{candidate.bpm:8.3f} BPM    周期强度 {candidate.score:.4f}"
                )
            self.listbox.setCurrentRow(0)
            self.choose_note.setText(
                "周期强度是最终梳状模板与起音包络的最小二乘相关系数（0～1），"
                "越接近 1 表示拍点越贴近包络的周期性，不代表 BPM 一定正确；"
                "与第一名相差不超过 0.01 时按较低 BPM 优先，同一拍的不同速度级会分别列出，"
                "也可用 ÷2 / ×2 调整。"
            )
            self._set_actions_enabled(True)
        self.pages.setCurrentIndex(2)
        self.adjustSize()

    # ---------------------------------------------------------------- 选择
    def _set_actions_enabled(self, enabled: bool) -> None:
        self.use_button.setEnabled(enabled)
        for button in self.scale_buttons:
            button.setEnabled(enabled)

    def _scale_selected(self, factor: float) -> None:
        index = self.listbox.currentRow()
        if index < 0 or index >= len(self._candidates):
            return
        current = self._candidates[index]
        try:
            candidate = dataclasses.replace(
                current,
                bpm=round(
                    min(
                        config.BPM_MAX,
                        max(1.0, float(current.bpm) * float(factor)),
                    ),
                    3,
                ),
            )
        except (TypeError, ValueError):  # pragma: no cover
            return
        self._candidates[index] = candidate
        self.listbox.item(index).setText(
            f"{candidate.bpm:8.3f} BPM    周期强度 {candidate.score:.4f}"
        )
        self.listbox.setCurrentRow(index)

    def _use_selected(self) -> None:
        index = self.listbox.currentRow()
        if index < 0 or index >= len(self._candidates):
            return
        self.result = self._candidates[index]
        self._destroy()
        self.accept()

    def _abandon(self) -> None:
        self.result = None
        self._destroy()
        QDialog.reject(self)

    def _destroy(self) -> None:
        self._closed = True
        self._poll_timer.stop()

    def reject(self) -> None:  # noqa: N802
        self._abandon()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._destroy()
        event.accept()


def audio_load(path: str):
    """延迟导入 audio，避免没有 pygame 的环境在导入 UI 时失败。"""
    import audio

    return audio.load_analysis_samples(path)
