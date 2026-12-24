#!/usr/bin/env python3
"""标书本地离线查重软件 — GUI 桌面端独立启动入口（供 PyInstaller 打包与直接运行）。"""

from __future__ import annotations

import multiprocessing
import sys


def main() -> int:
    multiprocessing.freeze_support()
    from bid_checker.gui.main_window import launch_gui

    return launch_gui(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
