"""允许通过 `python -m bid_checker.gui` 启动中文桌面端界面。"""

from __future__ import annotations

import sys

from bid_checker.gui.main_window import launch_gui

if __name__ == "__main__":
    sys.exit(launch_gui())
