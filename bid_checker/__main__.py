"""允许通过 `python -m bid_checker` 运行命令行入口。"""

from __future__ import annotations

import sys

from bid_checker.cli import main

if __name__ == "__main__":
    sys.exit(main())
