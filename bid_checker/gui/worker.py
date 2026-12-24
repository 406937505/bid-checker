"""查重后台工作线程（防止界面假死，提供实时进度与中文错误反馈）。"""

from __future__ import annotations

from typing import List, Optional, Sequence

from PySide6.QtCore import QThread, Signal

from bid_checker.config import CheckConfig
from bid_checker.engine import BidCheckEngine
from bid_checker.models import CheckReport
from bid_checker.ocr import OCRBackend


class CheckWorker(QThread):
    """在独立线程中调用 BidCheckEngine 执行查重。"""

    progress = Signal(int, str)
    finished_report = Signal(object)  # CheckReport
    failed = Signal(str)

    def __init__(
        self,
        bid_files: Sequence[str],
        tender_files: Optional[Sequence[str]] = None,
        config: Optional[CheckConfig] = None,
        ocr_backend: Optional[OCRBackend] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._bid_files: List[str] = list(bid_files)
        self._tender_files: List[str] = list(tender_files or [])
        self._config = config or CheckConfig()
        self._ocr_backend = ocr_backend

    def run(self) -> None:
        try:
            engine = BidCheckEngine(config=self._config, ocr_backend=self._ocr_backend)
            report: CheckReport = engine.check_files(
                self._bid_files,
                tender_files=self._tender_files or None,
                progress_callback=lambda pct, msg: self.progress.emit(pct, msg),
            )
            self.finished_report.emit(report)
        except Exception as exc:
            self.failed.emit(str(exc) or exc.__class__.__name__)
