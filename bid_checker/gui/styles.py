"""桌面端统一样式表与跨平台中文字体配置（Linear / Notion 克制浅色风格，兼容 Windows 与 macOS）。"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QWidget

_PREFERRED_CJK_FONTS = [
    "PingFang SC",
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "Hiragino Sans GB",
    "Noto Sans CJK SC",
    "Heiti SC",
    "SimHei",
    "Arial Unicode MS",
]

# 统一设计令牌（供主窗口/组件内联富文本与表格热力色复用）
THEME = {
    "bg_canvas": "#F7F8FA",
    "bg_surface": "#FFFFFF",
    "bg_subtle": "#F3F4F6",
    "bg_table_head": "#F8F9FB",
    "border": "#E5E7EB",
    "border_strong": "#D1D5DB",
    "gridline": "#ECEEF2",
    # 单一克制主色（深靛蓝）
    "primary": "#2F4B7C",
    "primary_hover": "#243B63",
    "primary_pressed": "#1C2F50",
    "primary_soft_bg": "#EEF2F7",
    "primary_soft_border": "#C7D4E8",
    # 字体层级
    "text_primary": "#111827",
    "text_body": "#374151",
    "text_secondary": "#6B7280",
    "text_muted": "#9CA3AF",
    # 克制语义色（浅底深字）
    "ok_bg": "#ECFDF5",
    "ok_text": "#166534",
    "ok_border": "#BBF7D0",
    "warn_bg": "#FFFBEB",
    "warn_text": "#92400E",
    "warn_border": "#FDE68A",
    "warn_accent": "#D97706",
    "danger_bg": "#FEF2F2",
    "danger_text": "#B91C1C",
    "danger_border": "#FECACA",
    "danger_accent": "#DC2626",
    # 对照高亮（柔和暖黄底 + 深色字）
    "highlight_bg": "#FFF3BF",
    "highlight_text": "#1F2937",
}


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
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    return chosen


def apply_soft_shadow(
    widget: QWidget,
    blur_radius: int = 14,
    y_offset: int = 2,
    alpha: int = 14,
) -> QGraphicsDropShadowEffect:
    """为卡片容器施加极轻柔的弥散阴影，增强浅灰底面上的层次感。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur_radius)
    effect.setXOffset(0)
    effect.setYOffset(y_offset)
    effect.setColor(QColor(15, 23, 42, alpha))
    widget.setGraphicsEffect(effect)
    return effect


APP_STYLESHEET = """
/* ===== 全局画布与基础文字 ===== */
QMainWindow, QDialog {
    background-color: #F7F8FA;
    color: #1F2937;
}
QWidget {
    color: #1F2937;
}
QScrollArea {
    background-color: transparent;
    border: none;
}
QSplitter#MainSplitter {
    background-color: #F7F8FA;
}
QWidget#LeftSidebarPanel, QWidget#RightAreaPanel {
    background-color: #F7F8FA;
}
QWidget#TabBodyWhite {
    background-color: #FFFFFF;
}
QSplitter::handle {
    background-color: transparent;
}
QSplitter::handle:hover {
    background-color: #E5E7EB;
}

/* ===== 顶部浅色克制页眉栏 ===== */
QFrame#HeaderBar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E5E7EB;
}
QLabel#AppTitle {
    color: #111827;
    font-size: 15px;
    font-weight: 700;
    background: transparent;
}
QLabel#VersionPill {
    background-color: #F3F4F6;
    color: #4B5563;
    border: 1px solid #E5E7EB;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}
QLabel#AppSubtitle {
    color: #6B7280;
    font-size: 11px;
    font-weight: 400;
    background: transparent;
}

/* 顶部低调状态胶囊 */
QLabel#ModePill {
    background-color: #EEF2F7;
    color: #2F4B7C;
    border: 1px solid #D3DEEC;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#OcrPillOn {
    background-color: #ECFDF5;
    color: #166534;
    border: 1px solid #BBF7D0;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#OcrPillOff {
    background-color: #FFFBEB;
    color: #92400E;
    border: 1px solid #FDE68A;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11px;
    font-weight: 600;
}

/* ===== 按钮体系（全状态：default / hover / pressed / disabled） ===== */
QPushButton {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #F3F4F6;
    border-color: #9CA3AF;
    color: #111827;
}
QPushButton:pressed {
    background-color: #E5E7EB;
    border-color: #9CA3AF;
}
QPushButton:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #E5E7EB;
}

/* 顶栏低调胶囊操作按钮 */
QPushButton#HeaderBtn {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #E5E7EB;
    border-radius: 13px;
    padding: 0px 12px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#HeaderBtn:hover {
    background-color: #F3F4F6;
    border-color: #D1D5DB;
    color: #111827;
}
QPushButton#HeaderBtn:pressed {
    background-color: #E5E7EB;
    border-color: #9CA3AF;
}
QPushButton#HeaderBtn:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #ECEEF2;
}

/* 主操作按钮：单一深靛蓝，柔和圆角，高度适中 */
QPushButton#PrimaryBtn {
    background-color: #2F4B7C;
    color: #FFFFFF;
    border: 1px solid #2F4B7C;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    padding: 10px 16px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #243B63;
    border-color: #243B63;
}
QPushButton#PrimaryBtn:pressed {
    background-color: #1C2F50;
    border-color: #1C2F50;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #CBD5E1;
    border-color: #CBD5E1;
    color: #FFFFFF;
}

/* 次级主色描边按钮（用于“选择投标文件”等） */
QPushButton#SecondaryAccentBtn {
    background-color: #F8FAFC;
    color: #2F4B7C;
    border: 1px solid #CBD5E1;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#SecondaryAccentBtn:hover {
    background-color: #EEF2F7;
    border-color: #2F4B7C;
}
QPushButton#SecondaryAccentBtn:pressed {
    background-color: #E2E8F0;
}
QPushButton#SecondaryAccentBtn:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #E5E7EB;
}

/* 招标选择次级按钮（不再使用高饱和橙色） */
QPushButton#TenderBtn {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton#TenderBtn:hover {
    background-color: #F3F4F6;
    border-color: #9CA3AF;
    color: #111827;
}
QPushButton#TenderBtn:pressed {
    background-color: #E5E7EB;
}
QPushButton#TenderBtn:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #E5E7EB;
}

/* 小号次级按钮（移除选中 / 清空） */
QPushButton#SubtleSmallBtn {
    background-color: #FFFFFF;
    color: #4B5563;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#SubtleSmallBtn:hover {
    background-color: #F3F4F6;
    border-color: #D1D5DB;
    color: #111827;
}
QPushButton#SubtleSmallBtn:pressed {
    background-color: #E5E7EB;
}
QPushButton#SubtleSmallBtn:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #ECEEF2;
}

/* 危险/忽略轻量按钮 */
QPushButton#DangerGhostBtn {
    background-color: #FEF2F2;
    color: #B91C1C;
    border: 1px solid #FECACA;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#DangerGhostBtn:hover {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
}
QPushButton#DangerGhostBtn:pressed {
    background-color: #FECACA;
}
QPushButton#DangerGhostBtn:disabled {
    background-color: #F9FAFB;
    color: #9CA3AF;
    border-color: #E5E7EB;
}

/* ===== 左侧导入区卡片（白底细边框 + 色点标签区分，摒弃粗重彩框） ===== */
QFrame#BidDropCard, QFrame#TenderDropCard {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QLabel#BidZoneTitle, QLabel#TenderZoneTitle {
    color: #111827;
    font-size: 13px;
    font-weight: 600;
    background: transparent;
}
QLabel#BidDot {
    background-color: #2F4B7C;
    border-radius: 4px;
    min-width: 8px;
    max-width: 8px;
    min-height: 8px;
    max-height: 8px;
}
QLabel#TenderDot {
    background-color: #D97706;
    border-radius: 4px;
    min-width: 8px;
    max-width: 8px;
    min-height: 8px;
    max-height: 8px;
}
QLabel#ZoneRoleTagBid {
    background-color: #EEF2F7;
    color: #2F4B7C;
    border: 1px solid #D3DEEC;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}
QLabel#ZoneRoleTagTender {
    background-color: #FFFBEB;
    color: #92400E;
    border: 1px solid #FDE68A;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}

/* 虚线拖放区：浅灰虚线 + hover/拖入时主色描边 */
QLabel#DropHintBid, QLabel#DropHintTender {
    background-color: #F8FAFC;
    color: #6B7280;
    border: 1.5px dashed #C7D0DC;
    border-radius: 8px;
    padding: 9px 10px;
    font-size: 11px;
}
QLabel#DropHintBid:hover, QLabel#DropHintTender:hover {
    background-color: #F1F5FA;
    border: 1.5px dashed #2F4B7C;
    color: #2F4B7C;
}
QLabel#DropHintBid[dragActive="true"], QLabel#DropHintTender[dragActive="true"] {
    background-color: #EEF2F7;
    border: 1.5px dashed #2F4B7C;
    color: #2F4B7C;
    font-weight: 600;
}
QLabel#AutoModeNotice {
    background-color: #F8F9FB;
    color: #4B5563;
    border: 1px solid #ECEEF2;
    border-radius: 7px;
    padding: 6px 9px;
    font-size: 11px;
    font-weight: 500;
}

/* ===== 输入控件（统一圆角细边框 + focus 主色描边） ===== */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit {
    background-color: #FFFFFF;
    color: #1F2937;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 5px 8px;
    font-size: 12px;
    selection-background-color: #EEF2F7;
    selection-color: #2F4B7C;
}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTextEdit:hover {
    border-color: #9CA3AF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTextEdit:focus {
    border: 1.5px solid #2F4B7C;
    background-color: #FFFFFF;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    background-color: #F3F4F6;
    color: #9CA3AF;
    border-color: #E5E7EB;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border-left: 1px solid #ECEEF2;
    border-top-right-radius: 7px;
    border-bottom-right-radius: 7px;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 3px;
    selection-background-color: #EEF2F7;
    selection-color: #2F4B7C;
    outline: 0;
}
QCheckBox {
    spacing: 6px;
    font-size: 12px;
    color: #374151;
    background: transparent;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #CBD5E1;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #2F4B7C;
}
QCheckBox::indicator:checked {
    background-color: #2F4B7C;
    border-color: #2F4B7C;
}
QCheckBox::indicator:disabled {
    background-color: #F3F4F6;
    border-color: #E5E7EB;
}

/* ===== 列表与表格 ===== */
QListWidget {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    padding: 4px;
    font-size: 12px;
    outline: 0;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
    color: #1F2937;
}
QListWidget::item:hover {
    background-color: #F3F4F6;
}
QListWidget::item:selected {
    background-color: #EEF2F7;
    color: #2F4B7C;
}

QListWidget#FileCardList {
    background-color: #F9FAFB;
    border: 1px solid #ECEEF2;
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}
QListWidget#FileCardList::item {
    background-color: transparent;
    padding: 0px;
    border: none;
}

QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    gridline-color: #ECEEF2;
    font-size: 12px;
    color: #1F2937;
    selection-background-color: #EEF2F7;
    selection-color: #2F4B7C;
    outline: 0;
}
QTableWidget::item {
    padding: 4px 8px;
}
QTableCornerButton::section {
    background-color: #F8F9FB;
    border: none;
    border-right: 1px solid #ECEEF2;
    border-bottom: 1px solid #E5E7EB;
}
QHeaderView::section {
    background-color: #F8F9FB;
    color: #4B5563;
    font-size: 11px;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #ECEEF2;
    border-bottom: 1px solid #E5E7EB;
}

/* ===== 下划线式页签（Linear / Notion 风格） ===== */
QTabWidget::pane {
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    background-color: #FFFFFF;
    margin-top: 8px;
}
QTabWidget::tab-bar {
    left: 2px;
}
QTabBar {
    background: transparent;
    qproperty-drawBase: 0;
}
QTabBar::tab {
    background-color: transparent;
    color: #6B7280;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px 9px 14px;
    margin-right: 6px;
    font-size: 13px;
    font-weight: 500;
}
QTabBar::tab:hover {
    color: #111827;
    border-bottom: 2px solid #D1D5DB;
}
QTabBar::tab:selected {
    color: #2F4B7C;
    font-weight: 600;
    border-bottom: 2px solid #2F4B7C;
}

/* ===== 统一风格 KPI 卡片与分组卡片 ===== */
QFrame#KpiCard,
QFrame#KpiCardDanger,
QFrame#KpiCardWarn,
QFrame#KpiCardPrimary,
QFrame#KpiCardOk {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QFrame#KpiCardDanger {
    border-color: #FECACA;
}
QFrame#GroupCard {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QFrame#ImgTileCard {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
}

/* ===== 警告与高危横幅（浅底 + 左侧色条） ===== */
QFrame#WarningBanner {
    background-color: #FFFBEB;
    border: 1px solid #FDE68A;
    border-left: 3px solid #D97706;
    border-radius: 8px;
}
QFrame#ErrorBanner {
    background-color: #FEF2F2;
    border: 1px solid #FECACA;
    border-left: 3px solid #DC2626;
    border-radius: 8px;
}

/* ===== 折叠面板 ===== */
QToolButton#CollapseToggle {
    background-color: #FFFFFF;
    color: #1F2937;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    padding: 9px 12px;
    font-size: 12px;
    font-weight: 600;
    text-align: left;
}
QToolButton#CollapseToggle:hover {
    background-color: #F8F9FB;
    border-color: #D1D5DB;
}
QToolButton#CollapseToggle:pressed {
    background-color: #F3F4F6;
}

/* ===== 进度条 ===== */
QProgressBar {
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    background-color: #F3F4F6;
    color: #374151;
    text-align: center;
    height: 16px;
    font-size: 10px;
    font-weight: 600;
}
QProgressBar::chunk {
    background-color: #2F4B7C;
    border-radius: 5px;
}

/* ===== 细化圆角滚动条（窄、浅灰、无箭头） ===== */
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 1px 2px 1px;
}
QScrollBar::handle:vertical {
    background: #D1D5DB;
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #9CA3AF;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 7px;
    margin: 1px 2px 1px 2px;
}
QScrollBar::handle:horizontal {
    background: #D1D5DB;
    border-radius: 3px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background: #9CA3AF;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
    width: 0px;
}
"""
