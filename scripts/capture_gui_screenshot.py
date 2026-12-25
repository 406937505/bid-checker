#!/usr/bin/env python3
"""在 QT_QPA_PLATFORM=offscreen 下构造主窗口、载入样本完成查重并截取预览图 gui_screenshot.png。

运行方式：
    QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/capture_gui_screenshot.py
"""

from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from bid_checker.gui.main_window import MainWindow
from bid_checker.gui.styles import APP_STYLESHEET, apply_app_font
from bid_checker.ocr import RapidOCRBackend


def capture(out_path: str = os.path.join(ROOT_DIR, "gui_screenshot.png")) -> str:
    app = QApplication.instance() or QApplication(sys.argv)
    apply_app_font(app)  # type: ignore[arg-type]
    app.setStyleSheet(APP_STYLESHEET)  # type: ignore[union-attr]

    samples_dir = os.path.join(ROOT_DIR, "samples")
    bids = [
        os.path.join(samples_dir, "bid_A_华科建设.docx"),
        os.path.join(samples_dir, "bid_B_启航工程.pdf"),
        os.path.join(samples_dir, "bid_C_智联科技.docx"),
    ]
    tenders = [os.path.join(samples_dir, "tender_招标文件.docx")]

    with tempfile.TemporaryDirectory() as tmpdir:
        win = MainWindow(
            ocr_backend=RapidOCRBackend(),
            suppress_dialogs=True,
            whitelist_path=os.path.join(tmpdir, "screenshot_wl.json"),
        )
        win.resize(1440, 1020)
        win.show()
        win.set_bid_files(bids)
        win.set_tender_files(tenders)

        loop = QEventLoop()
        outcome = {"ok": False, "err": ""}

        def _on_ok(_rep) -> None:
            outcome["ok"] = True
            loop.quit()

        def _on_fail(msg: str) -> None:
            outcome["err"] = msg
            loop.quit()

        win.check_completed.connect(_on_ok)
        win.check_failed.connect(_on_fail)

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(60000)

        win.start_check()
        loop.exec()
        timer.stop()

        if not outcome["ok"]:
            raise RuntimeError(f"无头查重未完成：{outcome['err'] or '超时'}")

        # 确保所有布局与绘图事件刷新完毕后再截图
        app.processEvents()
        win.repaint()
        app.processEvents()

        pixmap = win.grab()
        if pixmap.isNull() or not pixmap.save(out_path, "PNG"):
            raise RuntimeError(f"保存截图失败：{out_path}")

        win.close()
        print(f"[gui-screenshot] 已保存至 {out_path} ({pixmap.width()}x{pixmap.height()}, {os.path.getsize(out_path):,} bytes)")
        return out_path


if __name__ == "__main__":
    capture()
