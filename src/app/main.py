"""命令行入口与 QApplication 启动流程。"""

from __future__ import annotations
import sys
from typing import Optional
from PySide6.QtWidgets import QApplication
import config
from ui.theme import (
    DARK,
    apply_theme,
)
from .editor import EditorApp


def main(argv: Optional[list] = None) -> int:  # pragma: no cover - GUI 入口
    import argparse

    parser = argparse.ArgumentParser(description=f"{config.APP_TITLE} {config.VERSION}")
    parser.add_argument("chart", nargs="?", help="要打开的谱面文件（JSON，.json）")
    parser.add_argument("--make-demo", action="store_true", help="生成示例谱面后退出")
    parser.add_argument("--windowed", action="store_true", help="以普通窗口启动（默认最大化）")
    parser.add_argument("--fullscreen", action="store_true", help="以无边框全屏启动（F11 同样可切）")
    args = parser.parse_args(argv)

    if args.make_demo:
        from demo import write_demo_chart

        path = write_demo_chart()
        print(f"示例谱面已生成：{path}")
        return 0

    qt_app = QApplication.instance() or QApplication(sys.argv[:1])
    qt_app.setApplicationName("InVerusEditor")
    apply_theme(qt_app, DARK)
    EditorApp(
        args.chart,
        maximized=not (args.windowed or args.fullscreen),
        fullscreen=args.fullscreen,
        qt_app=qt_app,
    )
    return qt_app.exec()
