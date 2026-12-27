#!/usr/bin/env python
"""便捷启动脚本：不需要安装包，直接把 ``src`` 加入搜索路径后启动编辑器。

用法::

    python run_editor.py                  # 空白谱面（默认最大化，F10 还原 / F11 全屏）
    python run_editor.py charts/demo/demo.json
    python run_editor.py charts/demo/demo.json --windowed  # 普通窗口
    python run_editor.py charts/demo/demo.json --fullscreen # 无边框全屏
    python run_editor.py --make-demo      # 只生成示例谱面

脚本本身不检查、也不切换解释器：用哪个 Python 启动就用哪个（想要音频后端就装好
``pygame-ce``，或先激活虚拟环境再运行）。
"""

from __future__ import annotations

import os
import sys


def _bootstrap() -> None:
    root = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(root, "src")

    if src not in sys.path:
        sys.path.insert(0, src)


def main() -> int:
    _bootstrap()
    if len(sys.argv) > 1 and sys.argv[1] == "--plugin-worker":
        from plugin_system.worker import main as worker_main

        return worker_main(sys.argv[2:])
    from app import main as app_main

    return app_main()


if __name__ == "__main__":
    raise SystemExit(main())
