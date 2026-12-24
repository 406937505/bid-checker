"""桌面端统一样式表与跨平台中文字体配置（兼容 Windows 与 macOS）。"""

from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

_PREFERRED_CJK_FONTS = [
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Hiragino Sans GB",
    "Heiti SC",
    "SimHei",
    "Noto Sans CJK SC",
    "Arial Unicode MS",
]


def apply_app_font(app: QApplication) -> str:
    """选择本机可用的中文字体，避免 Windows/macOS 或 offscreen 下出现缺字方块。"""
    available = set(QFontDatabase.families())
    chosen = ""
    for fam in _PREFERRED_CJK_FONTS:
        if fam in available:
            chosen = fam
            break
    if chosen:
        font = QFont(chosen, 10)
    else:
        font = QFont()
        font.setPointSize(10)
    app.setFont(font)
    return chosen


APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #f4f6fa;
    color: #1e293b;
}

/* 顶部页眉栏 */
QFrame#HeaderBar {
    background-color: #0f172a;
    border-bottom: 1px solid #1e293b;
}
QLabel#AppTitle {
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
    background: transparent;
}
QLabel#AppSubtitle {
    color: #94a3b8;
    font-size: 12px;
    background: transparent;
}
QLabel#ModePill {
    background-color: #1e3a8a;
    color: #e0e7ff;
    border: 1px solid #3b82f6;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#OcrPillOn {
    background-color: #14532d;
    color: #dcfce7;
    border: 1px solid #22c55e;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}
QLabel#OcrPillOff {
    background-color: #78350f;
    color: #fef3c7;
    border: 1px solid #f59e0b;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

/* 按钮 */
QPushButton {
    background-color: #ffffff;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #f1f5f9;
    border-color: #94a3b8;
}
QPushButton:disabled {
    background-color: #e2e8f0;
    color: #94a3b8;
    border-color: #cbd5e1;
}
QPushButton#PrimaryBtn {
    background-color: #1d4ed8;
    color: #ffffff;
    border: 1px solid #1e40af;
    font-size: 14px;
    font-weight: 700;
    padding: 10px 16px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1e40af;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #93c5fd;
    border-color: #93c5fd;
    color: #ffffff;
}
QPushButton#HeaderBtn {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #334155;
    padding: 5px 12px;
}
QPushButton#HeaderBtn:hover {
    background-color: #334155;
    color: #ffffff;
}
QPushButton#HeaderBtn:disabled {
    background-color: #0f172a;
    color: #475569;
    border-color: #1e293b;
}
QPushButton#DangerGhostBtn {
    background-color: #fef2f2;
    color: #b91c1c;
    border: 1px solid #fca5a5;
    padding: 4px 10px;
    font-size: 11px;
}
QPushButton#DangerGhostBtn:hover {
    background-color: #fee2e2;
}
QPushButton#TenderBtn {
    background-color: #fffbeb;
    color: #92400e;
    border: 1px solid #f59e0b;
}
QPushButton#TenderBtn:hover {
    background-color: #fef3c7;
}

/* 导入区卡片（投标蓝 vs 招标琥珀视觉明确区分） */
QFrame#BidDropCard {
    background-color: #ffffff;
    border: 2px solid #2563eb;
    border-radius: 10px;
}
QFrame#TenderDropCard {
    background-color: #fffdf5;
    border: 2px dashed #d97706;
    border-radius: 10px;
}
QLabel#BidZoneTitle {
    color: #1e40af;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}
QLabel#TenderZoneTitle {
    color: #b45309;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
}
QLabel#DropHintBid {
    background-color: #eff6ff;
    color: #1d4ed8;
    border: 1px dashed #93c5fd;
    border-radius: 6px;
    padding: 8px;
    font-size: 11px;
}
QLabel#DropHintTender {
    background-color: #fef3c7;
    color: #92400e;
    border: 1px dashed #f59e0b;
    border-radius: 6px;
    padding: 8px;
    font-size: 11px;
}
QLabel#AutoModeNotice {
    background-color: #eef2ff;
    color: #3730a3;
    border-radius: 6px;
    padding: 6px 8px;
    font-size: 11px;
    font-weight: 600;
}

/* 列表与表格 */
QListWidget {
    background-color: #ffffff;
    border: 1px solid #dbe2ec;
    border-radius: 6px;
    padding: 3px;
    font-size: 12px;
}
QListWidget::item {
    padding: 5px 6px;
    border-radius: 4px;
}
QListWidget::item:selected {
    background-color: #dbeafe;
    color: #1e3a8a;
}
QTableWidget {
    background-color: #ffffff;
    border: 1px solid #dbe2ec;
    border-radius: 6px;
    gridline-color: #e2e8f0;
    font-size: 12px;
}
QHeaderView::section {
    background-color: #f1f5f9;
    color: #334155;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #e2e8f0;
    border-bottom: 1px solid #cbd5e1;
}

/* 标签页 */
QTabWidget::pane {
    border: 1px solid #dbe2ec;
    border-radius: 8px;
    background-color: #ffffff;
    top: -1px;
}
QTabBar::tab {
    background-color: #e2e8f0;
    color: #475569;
    border: 1px solid #cbd5e1;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 8px 16px;
    margin-right: 4px;
    font-size: 13px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #ffffff;
    color: #1d4ed8;
    border-color: #dbe2ec;
}

/* KPI 卡片与分组卡片 */
QFrame#KpiCard {
    background-color: #ffffff;
    border: 1px solid #dbe2ec;
    border-radius: 8px;
}
QFrame#KpiCardDanger {
    background-color: #fffafa;
    border: 1px solid #fecaca;
    border-top: 3px solid #dc2626;
    border-radius: 8px;
}
QFrame#KpiCardWarn {
    background-color: #fffdf5;
    border: 1px solid #fde68a;
    border-top: 3px solid #d97706;
    border-radius: 8px;
}
QFrame#KpiCardPrimary {
    background-color: #f8fbff;
    border: 1px solid #bfdbfe;
    border-top: 3px solid #2563eb;
    border-radius: 8px;
}
QFrame#KpiCardOk {
    background-color: #f7fef9;
    border: 1px solid #bbf7d0;
    border-top: 3px solid #16a34a;
    border-radius: 8px;
}
QFrame#GroupCard {
    background-color: #fafcff;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
}
QFrame#ImgTileCard {
    background-color: #ffffff;
    border: 1px solid #dbe2ec;
    border-radius: 8px;
}
QFrame#WarningBanner {
    background-color: #fffbeb;
    border: 1px solid #fcd34d;
    border-left: 4px solid #d97706;
    border-radius: 6px;
}
QFrame#ErrorBanner {
    background-color: #fef2f2;
    border: 1px solid #fca5a5;
    border-left: 4px solid #dc2626;
    border-radius: 6px;
}

/* 折叠面板 */
QToolButton#CollapseToggle {
    background-color: #f8fafc;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 8px 12px;
    font-size: 13px;
    font-weight: 600;
    text-align: left;
}
QToolButton#CollapseToggle:hover {
    background-color: #f1f5f9;
}

QProgressBar {
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    background-color: #e2e8f0;
    text-align: center;
    height: 18px;
    font-size: 11px;
}
QProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 4px;
}
"""
