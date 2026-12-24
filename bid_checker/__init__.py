"""标书查重引擎原型（本地离线，核心逻辑与界面解耦）。"""

from __future__ import annotations

from bid_checker._version import __version__
from bid_checker.config import CheckConfig, IgnoreRules
from bid_checker.engine import BidCheckEngine, filter_report_with_whitelist
from bid_checker.ocr import (
    CertificateInfo,
    DisabledOCRBackend,
    OCRBackend,
    OCRResult,
    RapidOCRBackend,
    TesseractCLIOCRBackend,
    detect_default_ocr_backend,
)
from bid_checker.reporter import render_html_report, render_markdown_report
from bid_checker.whitelist import WhitelistStore, default_whitelist_path, text_fingerprint

__all__ = [
    "__version__",
    "BidCheckEngine",
    "CertificateInfo",
    "CheckConfig",
    "DisabledOCRBackend",
    "IgnoreRules",
    "OCRBackend",
    "OCRResult",
    "RapidOCRBackend",
    "TesseractCLIOCRBackend",
    "WhitelistStore",
    "default_whitelist_path",
    "detect_default_ocr_backend",
    "filter_report_with_whitelist",
    "render_html_report",
    "render_markdown_report",
    "text_fingerprint",
]
