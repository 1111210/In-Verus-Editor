"""物件贴图皮肤。

贴图由离线生成脚本按 6K / 9K 显示模式与显示轨道跨度预先裁成一份，保存在
assets/notes/。这样多轨物件拉伸时白色中线不会变粗。
贴图只负责外观；命中范围仍由 ui.geometry 的几何函数决定。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtGui import QPixmap


def resource_dir() -> Path:
    """返回运行时资源根目录：源码是仓库根，PyInstaller 是 _MEIPASS。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable))))
    return Path(__file__).resolve().parents[3]


class NoteSkin:
    def __init__(self, assets_dir: str | os.PathLike[str] | None = None) -> None:
        self.assets_dir = (
            Path(assets_dir) if assets_dir is not None else resource_dir() / "assets" / "notes"
        )
        self.tap: Dict[str, Dict[int, QPixmap]] = {"6k": {}, "9k": {}}
        self.hold_mid: Dict[str, Dict[int, QPixmap]] = {"6k": {}, "9k": {}}
        for mode, maximum in (("6k", 6), ("9k", 9)):
            for span in range(1, maximum + 1):
                tap = self._load(f"tap_{mode}_{span}.png")
                mid = self._load(f"hold_mid_{mode}_{span}.png")
                if tap is not None:
                    self.tap[mode][span] = tap
                if mid is not None:
                    self.hold_mid[mode][span] = mid

    def _load(self, filename: str) -> Optional[QPixmap]:
        path = self.assets_dir / filename
        if not path.is_file():
            return None
        pixmap = QPixmap(str(path))
        return None if pixmap.isNull() else pixmap

    def _mode(self, nine_key: bool) -> str:
        return "9k" if nine_key else "6k"

    def tap_for(self, nine_key: bool, span: int) -> Optional[QPixmap]:
        return self.tap[self._mode(nine_key)].get(max(1, min(9, int(span))))

    def hold_mid_for(self, nine_key: bool, span: int) -> Optional[QPixmap]:
        return self.hold_mid[self._mode(nine_key)].get(max(1, min(9, int(span))))

    @property
    def available(self) -> bool:
        return bool(self.tap["6k"]) and bool(self.hold_mid["6k"])
