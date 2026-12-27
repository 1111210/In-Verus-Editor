"""In Verus Editor 的 Qt 主程序包。"""

from __future__ import annotations

from .editor import EditorApp
from .main import main
from .playback import should_stop_playback

__all__ = ["EditorApp", "main", "should_stop_playback"]
