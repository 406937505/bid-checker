"""标书查重软件 PySide6 中文桌面主窗口。

核心原则：
- 严格与核心引擎解耦，仅通过 BidCheckEngine / CheckConfig / filter_report_with_whitelist / reporter 交互；
- 按导入投标文件份数自动切换「双份左右核对」(2 份) 与「两两相似度矩阵 + 三方共同重复」(≥3 份)，不让用户手动选模式；
- 独立招标基准导入位（视觉上与投标文件明确区分，可多份，不计入投标方、不入矩阵）；
- 查重全部在后台 QThread 运行，带实时进度提示，扫描版 PDF 与损坏文件给出明确中文提示；
- 支持将重复段落/图片加入白名单并毫秒级即时重算，支持导出离线 HTML（含缩略图）与 Markdown 报告。
"""

from __future__ import annotations

import html as html_lib
import os
from pathlib import Path
import sys
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from bid_checker._version import __version__
from bid_checker.config import CheckConfig, IgnoreRules
from bid_checker.engine import filter_report_with_whitelist
from bid_checker.gui.styles import APP_STYLESHEET, apply_app_font, apply_soft_shadow
from bid_checker.gui.widgets import (
    ClickableThumbnailLabel,
    CollapsibleSection,
    FileDropZone,
    ImageLightboxDialog,
    WhitelistManagerDialog,
    pixmap_from_bytes,
)
from bid_checker.gui.worker import CheckWorker
from bid_checker.models import (
    CheckReport,
    ImageDuplicateGroup,
    ImageItem,
    TextBlock,
    TextDuplicateGroup,
    TextMatchPair,
)
from bid_checker.ocr import DisabledOCRBackend, OCRBackend, detect_default_ocr_backend
from bid_checker.reporter import render_html_report, render_markdown_report
from bid_checker.text_matcher import highlight_common_spans
from bid_checker.whitelist import WhitelistStore, text_fingerprint


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/A（扫描件）"
    return f"{val * 100:.1f}%"


def _fmt_full_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/A（扫描件/空文本）"
    return f"{val * 100:.1f}%"


def _esc(text: str) -> str:
    return html_lib.escape(text or "")


def _snippet(text: str, max_len: int = 64) -> str:
    s = " ".join((text or "").split())
    return s if len(s) <= max_len else s[:max_len] + "…"


def _render_highlighted_spans(segs: List[Tuple[str, bool]]) -> str:
    out: List[str] = []
    for txt, is_hl in segs:
        e = _esc(txt)
        if is_hl:
            out.append(
                f"<span style='background-color:#FFF3BF;color:#1F2937;"
                f"border-radius:3px;padding:1px 2px;'>{e}</span>"
            )
        else:
            out.append(e)
    return "".join(out)


def _create_kpi_card(
    title: str,
    value: str,
    subtitle: str,
    style_name: str = "KpiCardPrimary",
    value_color: str = "#111827",
    badge_text: str = "",
    badge_tone: str = "neutral",
) -> QFrame:
    card = QFrame()
    card.setObjectName(style_name)
    apply_soft_shadow(card, blur_radius=12, y_offset=2, alpha=12)

    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(4)

    top = QHBoxLayout()
    top.setContentsMargins(0, 0, 0, 0)
    top.setSpacing(6)
    lbl_t = QLabel(title)
    lbl_t.setStyleSheet("color:#6B7280;font-size:11px;font-weight:500;background:transparent;")
    top.addWidget(lbl_t)
    top.addStretch(1)

    if badge_text:
        tone_css = {
            "danger": "background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;",
            "warn": "background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;",
            "ok": "background:#ECFDF5;color:#166534;border:1px solid #BBF7D0;",
            "primary": "background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;",
        }.get(badge_tone, "background:#F3F4F6;color:#4B5563;border:1px solid #E5E7EB;")
        b_lbl = QLabel(badge_text)
        b_lbl.setStyleSheet(f"{tone_css}border-radius:9px;padding:1px 7px;font-size:10px;font-weight:600;")
        top.addWidget(b_lbl)

    lay.addLayout(top)

    lbl_v = QLabel(value)
    lbl_v.setStyleSheet(f"color:{value_color};font-size:22px;font-weight:700;background:transparent;")
    lay.addWidget(lbl_v)

    lbl_s = QLabel(subtitle)
    lbl_s.setWordWrap(True)
    lbl_s.setStyleSheet("color:#6B7280;font-size:11px;background:transparent;")
    lay.addWidget(lbl_s)
    return card


class MainWindow(QMainWindow):
    """标书本地离线查重桌面端主窗口。"""

    check_completed = Signal(object)  # CheckReport
    check_failed = Signal(str)

    def __init__(
        self,
        ocr_backend: Optional[OCRBackend] = None,
        suppress_dialogs: bool = False,
        whitelist_path: Optional[Union[str, Path]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("宁波联通标书本地离线查重系统")
        self.resize(1380, 880)
        self.setMinimumSize(1120, 720)

        self._suppress_dialogs = suppress_dialogs
        self._custom_ocr_backend = ocr_backend
        self._detected_ocr: OCRBackend = (
            ocr_backend if ocr_backend is not None else detect_default_ocr_backend()
        )
        self._worker: Optional[CheckWorker] = None

        self.base_report: Optional[CheckReport] = None
        self.current_report: Optional[CheckReport] = None

        # 持久化用户白名单（自动从 ~/.bid-checker/whitelist.json 加载，损坏时安全降级）
        self.whitelist_store: WhitelistStore = WhitelistStore.load(whitelist_path)

        # 当前文字对照区缓存条目（用于点击切换与白名单忽略）
        self._displayed_text_entries: List[dict] = []
        self.warning_banner_text: str = ""
        self.last_error_message: str = ""

        self._build_ui()
        self._update_ocr_pill(self._detected_ocr.is_available(), self._detected_ocr.status_message)
        if self.whitelist_store.load_warning:
            self._show_warning_banner(self.whitelist_store.load_warning)
            self.status_lbl.setText(self.whitelist_store.load_warning)
        elif self.whitelist_store.total_count > 0:
            self.status_lbl.setText(
                f"已自动加载持久化白名单 {self.whitelist_store.total_count} 项"
                f"（{self.whitelist_store.path}），导入标书后点击「开始离线查重」。"
            )
        self._update_controls_state()

    # ------------------------------------------------------------------
    # UI 搭建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 1. 顶部浅色克制页眉栏
        outer.addWidget(self._build_header_bar())

        # 2. 主体左右分栏（左侧导入与控制区 + 右侧结果呈现区）
        splitter = QSplitter(Qt.Horizontal)
        splitter.setObjectName("MainSplitter")
        splitter.setHandleWidth(4)
        splitter.addWidget(self._build_left_sidebar())
        splitter.addWidget(self._build_right_area())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([350, 1090])
        outer.addWidget(splitter, 1)

    def _build_header_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("HeaderBar")
        bar.setFixedHeight(54)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 6, 20, 6)
        lay.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        t_lbl = QLabel("宁波联通标书本地离线查重系统")
        t_lbl.setObjectName("AppTitle")
        ver_lbl = QLabel(f"v{__version__}")
        ver_lbl.setObjectName("VersionPill")
        ver_lbl.setToolTip(f"LT-BidChecker v{__version__}")
        title_row.addWidget(t_lbl)
        title_row.addWidget(ver_lbl)
        title_row.addStretch(1)

        s_lbl = QLabel("纯本地离线 · Word/PDF 跨格式查重 · 证书 OCR 编号比对 · 招标基准片段级排除")
        s_lbl.setObjectName("AppSubtitle")
        title_col.addLayout(title_row)
        title_col.addWidget(s_lbl)
        lay.addLayout(title_col)

        lay.addStretch(1)

        self.mode_pill = QLabel("待导入文件")
        self.mode_pill.setObjectName("ModePill")
        self.mode_pill.setFixedHeight(26)
        self.mode_pill.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.mode_pill)

        self.ocr_pill = QLabel("检测 OCR…")
        self.ocr_pill.setObjectName("OcrPillOn")
        self.ocr_pill.setFixedHeight(26)
        self.ocr_pill.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.ocr_pill)

        divider = QFrame()
        divider.setFixedSize(1, 18)
        divider.setStyleSheet("QFrame { background-color:#E5E7EB; }")
        lay.addWidget(divider)

        self.whitelist_btn = QPushButton("白名单 (0)")
        self.whitelist_btn.setObjectName("HeaderBtn")
        self.whitelist_btn.setFixedHeight(26)
        self.whitelist_btn.clicked.connect(self._open_whitelist_dialog)
        lay.addWidget(self.whitelist_btn)

        self.export_html_btn = QPushButton("导出 HTML")
        self.export_html_btn.setObjectName("HeaderBtn")
        self.export_html_btn.setFixedHeight(26)
        self.export_html_btn.clicked.connect(self._on_export_html_clicked)
        lay.addWidget(self.export_html_btn)

        self.export_md_btn = QPushButton("导出 Markdown")
        self.export_md_btn.setObjectName("HeaderBtn")
        self.export_md_btn.setFixedHeight(26)
        self.export_md_btn.clicked.connect(self._on_export_markdown_clicked)
        lay.addWidget(self.export_md_btn)

        return bar

    def _build_left_sidebar(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(320)
        scroll.setMaximumWidth(400)

        panel = QWidget()
        panel.setObjectName("LeftSidebarPanel")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 14, 10, 16)
        lay.setSpacing(12)

        # (1) 投标文件导入位（白卡细边框 + 主色点与必选小标签）
        self.bid_drop_zone = FileDropZone(
            role="bid",
            title="参检投标文件",
            subtitle="至少 2 份，支持 .docx 与文字版 .pdf 跨格式查重，份数不设上限。",
            hint_text="拖拽多份投标文件到此处，或点击选择",
        )
        self.bid_drop_zone.files_changed.connect(self._on_files_changed)
        self.bid_drop_zone.invalid_files_dropped.connect(self._on_invalid_files_dropped)
        lay.addWidget(self.bid_drop_zone)

        # (2) 招标文件 / 基准文件独立导入位（白卡细边框 + 琥珀色点与排除基准标签）
        self.tender_drop_zone = FileDropZone(
            role="tender",
            title="招标基准文件",
            subtitle="可选多份（主招标文件、答疑补遗）；仅作排除基准，不入两两矩阵。",
            hint_text="拖拽招标文件 / 答疑补遗到此处（按片段与单图排除）",
        )
        self.tender_drop_zone.files_changed.connect(self._on_files_changed)
        self.tender_drop_zone.invalid_files_dropped.connect(self._on_invalid_files_dropped)
        lay.addWidget(self.tender_drop_zone)

        # (3) 高级忽略与参数配置（默认折叠）
        self.settings_collapse = CollapsibleSection("查重参数与忽略选项（可选）", expanded=False)
        form = QFormLayout()
        form.setSpacing(8)

        self.ignore_company_input = QLineEdit()
        self.ignore_company_input.setPlaceholderText("多个公司名用逗号分隔，如：华科建设,启航工程")
        form.addRow("忽略公司名：", self.ignore_company_input)

        self.min_para_spin = QSpinBox()
        self.min_para_spin.setRange(10, 200)
        self.min_para_spin.setValue(25)
        self.min_para_spin.setSuffix(" 字")
        form.addRow("最小段落字数：", self.min_para_spin)

        self.near_thresh_spin = QDoubleSpinBox()
        self.near_thresh_spin.setRange(0.20, 0.90)
        self.near_thresh_spin.setSingleStep(0.05)
        self.near_thresh_spin.setValue(0.35)
        form.addRow("近似重复阈值：", self.near_thresh_spin)

        self.enable_ocr_checkbox = QCheckBox("启用离线证书 OCR（提取证书编号）")
        self.enable_ocr_checkbox.setChecked(self._detected_ocr.is_available())
        self.enable_ocr_checkbox.setEnabled(self._detected_ocr.is_available())
        form.addRow(self.enable_ocr_checkbox)

        self.settings_collapse.content_layout.addLayout(form)
        lay.addWidget(self.settings_collapse)

        # (4) 主操作按钮与进度提示
        self.start_btn = QPushButton("开始离线查重")
        self.start_btn.setObjectName("PrimaryBtn")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self.start_check)
        lay.addWidget(self.start_btn)

        sample_btn = QPushButton("载入内置测试样本（3 份标书 + 1 份招标基准）")
        sample_btn.setMinimumHeight(34)
        sample_btn.clicked.connect(self._on_load_builtin_samples)
        lay.addWidget(sample_btn)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        lay.addWidget(self.progress_bar)

        self.status_lbl = QLabel("就绪：请导入至少 2 份投标文件后点击「开始离线查重」。")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color:#6B7280;font-size:11px;padding:2px 2px;background:transparent;")
        lay.addWidget(self.status_lbl)

        lay.addStretch(1)
        scroll.setWidget(panel)
        return scroll

    def _build_right_area(self) -> QWidget:
        right = QWidget()
        right.setObjectName("RightAreaPanel")
        lay = QVBoxLayout(right)
        lay.setContentsMargins(8, 12, 18, 14)
        lay.setSpacing(10)

        # 告警/错误横幅（默认隐藏）
        self.alert_frame = QFrame()
        self.alert_frame.setObjectName("WarningBanner")
        self.alert_frame.setVisible(False)
        alert_lay = QVBoxLayout(self.alert_frame)
        alert_lay.setContentsMargins(14, 10, 14, 10)
        self.alert_lbl = QLabel()
        self.alert_lbl.setWordWrap(True)
        self.alert_lbl.setStyleSheet("color:#92400E;font-size:12px;background:transparent;")
        alert_lay.addWidget(self.alert_lbl)
        lay.addWidget(self.alert_frame)

        # 堆叠区：0=空态欢迎页，1=结果多标签页
        self.result_stack = QStackedWidget()
        self.result_stack.addWidget(self._build_empty_state_page())
        self.result_stack.addWidget(self._build_result_tabs())
        lay.addWidget(self.result_stack, 1)
        return right

    def _build_empty_state_page(self) -> QWidget:
        page = QFrame()
        page.setStyleSheet("QFrame { background:#FFFFFF; border:1px solid #E5E7EB; border-radius:10px; }")
        apply_soft_shadow(page, blur_radius=14, y_offset=2, alpha=12)
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignCenter)
        lay.setContentsMargins(40, 40, 40, 40)
        lay.setSpacing(14)

        badge = QLabel(f"纯本地离线 · v{__version__}")
        badge.setStyleSheet(
            "background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;border-radius:11px;"
            "padding:3px 12px;font-size:11px;font-weight:600;"
        )
        badge.setAlignment(Qt.AlignCenter)
        badge_wrap = QHBoxLayout()
        badge_wrap.addStretch(1)
        badge_wrap.addWidget(badge)
        badge_wrap.addStretch(1)
        lay.addLayout(badge_wrap)

        t = QLabel("欢迎使用宁波联通标书本地离线查重系统")
        t.setStyleSheet("font-size:19px;font-weight:700;color:#111827;border:none;background:transparent;")
        t.setAlignment(Qt.AlignCenter)
        desc = QLabel(
            "1. 在左侧「参检投标文件」区拖入 2 份或以上标书（支持 .docx 与文字版 .pdf 跨格式比对）。\n"
            "2. 可选在「招标基准文件」区导入主招标文件与答疑补遗，系统将按片段级与单图排除招标原文。\n"
            "3. 导入 2 份自动进入双份左右对照；导入 3 份及以上自动生成两两相似度矩阵与三方共同重复清单。\n"
            "4. 内置离线证书 OCR 自动提取证书编号并跨文件比对，发现相同编号立即标为高风险。"
        )
        desc.setStyleSheet("font-size:13px;color:#4B5563;line-height:1.9;border:none;background:transparent;")
        desc.setAlignment(Qt.AlignLeft)
        lay.addWidget(t)
        lay.addWidget(desc)
        return page

    def _build_result_tabs(self) -> QTabWidget:
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_overview_tab(), "分项概览与矩阵")
        self.tabs.addTab(self._build_text_tab(), "文字重复对照")
        self.tabs.addTab(self._build_images_tab(), "图片重复组")
        self.tabs.addTab(self._build_metadata_tab(), "文档痕迹")
        self.tabs.addTab(self._build_tender_audit_tab(), "招标已排除审计")
        return self.tabs

    def _build_overview_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        body.setObjectName("TabBodyWhite")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 14, 16, 18)
        lay.setSpacing(12)

        # KPI 两行均衡布局容器（上行 4 卡 + 下行 3 卡等宽铺满，无留白缺口）
        self.kpi_container = QWidget()
        self.kpi_layout = QVBoxLayout(self.kpi_container)
        self.kpi_layout.setContentsMargins(0, 0, 0, 0)
        self.kpi_layout.setSpacing(10)
        lay.addWidget(self.kpi_container)

        # 全文一致性 >=95% 高度雷同内联警告条（默认隐藏，融入浅色红条风格）
        self.identical_callout = QFrame()
        self.identical_callout.setObjectName("ErrorBanner")
        self.identical_callout.setVisible(False)
        ic_lay = QHBoxLayout(self.identical_callout)
        ic_lay.setContentsMargins(14, 10, 14, 10)
        self.identical_callout_lbl = QLabel()
        self.identical_callout_lbl.setWordWrap(True)
        self.identical_callout_lbl.setStyleSheet(
            "color:#991B1B;font-size:12px;font-weight:600;background:transparent;"
        )
        ic_lay.addWidget(self.identical_callout_lbl)
        lay.addWidget(self.identical_callout)

        # 双份核对快速提示卡 / 多份两两矩阵区
        self.matrix_section_title = QLabel("两两相似度矩阵（点击非对角线单元格可跳转该两份对照）")
        self.matrix_section_title.setStyleSheet(
            "font-size:14px;font-weight:600;color:#111827;background:transparent;"
        )
        lay.addWidget(self.matrix_section_title)

        matrix_row = QHBoxLayout()
        matrix_row.setSpacing(14)

        left_m = QVBoxLayout()
        left_m.setSpacing(6)
        left_m_lbl = QLabel(
            "<b style='color:#111827;'>两两文字重复率矩阵（剔除招标原文后）</b>"
            " <span style='color:#6B7280;font-size:11px;'>仅计有效正文，已排目录/页眉/招标原文</span>"
        )
        left_m_lbl.setStyleSheet("background:transparent;")
        left_m.addWidget(left_m_lbl)
        self.text_matrix_table = QTableWidget()
        self.text_matrix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.text_matrix_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text_matrix_table.setMinimumHeight(145)
        self.text_matrix_table.cellClicked.connect(self._on_matrix_cell_clicked)
        left_m.addWidget(self.text_matrix_table)

        right_m = QVBoxLayout()
        right_m.setSpacing(6)
        right_m_lbl = QLabel(
            "<b style='color:#111827;'>两两图片重复组数矩阵</b>"
            " <span style='color:#6B7280;font-size:11px;'>按重复图片组计数</span>"
        )
        right_m_lbl.setStyleSheet("background:transparent;")
        right_m.addWidget(right_m_lbl)
        self.image_matrix_table = QTableWidget()
        self.image_matrix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.image_matrix_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.image_matrix_table.setMinimumHeight(145)
        self.image_matrix_table.cellClicked.connect(self._on_image_matrix_cell_clicked)
        right_m.addWidget(self.image_matrix_table)

        matrix_row.addLayout(left_m, 1)
        matrix_row.addLayout(right_m, 1)
        lay.addLayout(matrix_row)

        # 独立全文一致性矩阵（含招标原文，与剔除招标原文后的文字重复率严格区分）
        full_mat_box = QVBoxLayout()
        full_mat_box.setSpacing(6)
        self.full_text_matrix_lbl = QLabel(
            "<b style='color:#111827;'>两两全文一致性矩阵（含招标原文）</b>"
            " <span style='color:#6B7280;font-size:11px;'>不受招标排除与用户白名单影响 · ≥95% 高危警示</span>"
        )
        self.full_text_matrix_lbl.setStyleSheet("background:transparent;")
        full_mat_box.addWidget(self.full_text_matrix_lbl)
        self.full_text_matrix_table = QTableWidget()
        self.full_text_matrix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.full_text_matrix_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.full_text_matrix_table.setMinimumHeight(120)
        full_mat_box.addWidget(self.full_text_matrix_table)
        lay.addLayout(full_mat_box)

        # 参检文件清单表（含全文段落数 / 参与查重段落数 / 招标已排除段落数）
        docs_box = QVBoxLayout()
        docs_box.setSpacing(6)
        docs_hdr = QLabel(
            "<b style='color:#111827;'>参检投标文件概况</b>"
            " <span style='color:#6B7280;font-size:11px;'>含重复率分母段落计数</span>"
        )
        docs_hdr.setStyleSheet("background:transparent;")
        docs_box.addWidget(docs_hdr)
        self.docs_table = QTableWidget()
        self.docs_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.docs_table.setMinimumHeight(120)
        docs_box.addWidget(self.docs_table)

        self.docs_count_note_lbl = QLabel(
            "口径说明：全文段落数 = 抽取的正文段落总数（不含章节标题与页眉页脚，含目录/短文本/招标排除等被忽略段）；"
            "参与查重段落数 = 实际进入两两文字查重及重复率分母的有效段落数；"
            "招标已排除段落数 = 因与招标基准一致被整段排除的段落数（混合段落保留查重及覆盖率不足 70% 整段保留查重不计入）。"
        )
        self.docs_count_note_lbl.setWordWrap(True)
        self.docs_count_note_lbl.setStyleSheet("color:#6B7280;font-size:11px;background:transparent;")
        docs_box.addWidget(self.docs_count_note_lbl)
        lay.addLayout(docs_box)

        # 概览页内嵌默认折叠的「与招标文件一致，已排除」快速审计面板
        self.tender_collapse_overview = CollapsibleSection(
            "与招标文件一致，已排除（未导入招标基准文件）", expanded=False
        )
        self.tender_overview_table = QTableWidget()
        self.tender_overview_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tender_overview_table.setMinimumHeight(130)
        self.tender_collapse_overview.content_layout.addWidget(self.tender_overview_table)
        lay.addWidget(self.tender_collapse_overview)

        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _build_text_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TabBodyWhite")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(10)

        # 筛选条
        bar = QHBoxLayout()
        bar.setSpacing(8)
        scope_lbl = QLabel("查看范围：")
        scope_lbl.setStyleSheet("color:#4B5563;font-size:12px;font-weight:500;background:transparent;")
        bar.addWidget(scope_lbl)
        self.text_pair_filter = QComboBox()
        self.text_pair_filter.setMinimumWidth(260)
        self.text_pair_filter.currentIndexChanged.connect(self._refresh_text_match_list)
        bar.addWidget(self.text_pair_filter)

        type_lbl = QLabel("类型：")
        type_lbl.setStyleSheet("color:#4B5563;font-size:12px;font-weight:500;background:transparent;")
        bar.addWidget(type_lbl)
        self.text_type_filter = QComboBox()
        self.text_type_filter.addItems(["全部重复", "完全重复", "近似重复"])
        self.text_type_filter.currentIndexChanged.connect(self._refresh_text_match_list)
        bar.addWidget(self.text_type_filter)

        bar.addStretch(1)
        self.ignore_text_btn = QPushButton("忽略当前段落（加入白名单并重算）")
        self.ignore_text_btn.setObjectName("DangerGhostBtn")
        self.ignore_text_btn.setEnabled(False)
        self.ignore_text_btn.clicked.connect(self._on_ignore_selected_text)
        bar.addWidget(self.ignore_text_btn)
        lay.addLayout(bar)

        # 左右分割：左列表 + 右对照高亮详情
        split = QSplitter(Qt.Horizontal)
        self.text_match_list = QListWidget()
        self.text_match_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.text_match_list.setWordWrap(True)
        self.text_match_list.setMinimumWidth(280)
        self.text_match_list.currentRowChanged.connect(self._on_text_entry_selected)
        split.addWidget(self.text_match_list)

        self.text_compare_browser = QTextBrowser()
        self.text_compare_browser.setOpenExternalLinks(False)
        self.text_compare_browser.setStyleSheet(
            "QTextBrowser { background:#F9FAFB; border:1px solid #E5E7EB; border-radius:8px; padding:10px; }"
        )
        split.addWidget(self.text_compare_browser)
        split.setSizes([320, 680])
        lay.addWidget(split, 1)
        return page

    def _build_images_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        self.image_groups_container = QWidget()
        self.image_groups_container.setObjectName("TabBodyWhite")
        self.image_groups_layout = QVBoxLayout(self.image_groups_container)
        self.image_groups_layout.setContentsMargins(18, 16, 18, 20)
        self.image_groups_layout.setSpacing(14)
        self.image_groups_layout.addStretch(1)

        scroll.setWidget(self.image_groups_container)
        return scroll

    def _build_metadata_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TabBodyWhite")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 18)
        lay.setSpacing(12)

        f_hdr = QLabel("检出的文档痕迹雷同线索")
        f_hdr.setStyleSheet("font-size:13px;font-weight:600;color:#111827;background:transparent;")
        lay.addWidget(f_hdr)
        self.metadata_findings_list = QListWidget()
        self.metadata_findings_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.metadata_findings_list.setWordWrap(True)
        self.metadata_findings_list.setMaximumHeight(160)
        lay.addWidget(self.metadata_findings_list)

        m_hdr = QLabel("参检文件元数据明细表")
        m_hdr.setStyleSheet("font-size:13px;font-weight:600;color:#111827;background:transparent;")
        lay.addWidget(m_hdr)
        self.metadata_table = QTableWidget()
        self.metadata_table.setEditTriggers(QTableWidget.NoEditTriggers)
        lay.addWidget(self.metadata_table, 1)
        return page

    def _build_tender_audit_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        page = QWidget()
        page.setObjectName("TabBodyWhite")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 20)
        lay.setSpacing(14)

        self.tender_audit_summary_lbl = QLabel(
            "未导入招标基准文件。若需排除投标文件中引用的招标原文与招标附图，请在左侧「招标基准文件」区导入。"
        )
        self.tender_audit_summary_lbl.setWordWrap(True)
        self.tender_audit_summary_lbl.setStyleSheet(
            "background:#FFFBEB;border:1px solid #FDE68A;border-left:3px solid #D97706;"
            "border-radius:8px;padding:12px 14px;color:#92400E;font-size:12px;"
        )
        lay.addWidget(self.tender_audit_summary_lbl)

        # 默认折叠：已排除文字片段清单
        self.tender_text_collapse = CollapsibleSection(
            "与招标文件一致，已排除文字片段（默认折叠，点击展开审计）", expanded=False
        )
        self.tender_text_table = QTableWidget()
        self.tender_text_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tender_text_table.setMinimumHeight(210)
        self.tender_text_collapse.content_layout.addWidget(self.tender_text_table)
        lay.addWidget(self.tender_text_collapse)

        # 默认折叠：已排除图片清单
        self.tender_img_collapse = CollapsibleSection(
            "与招标文件一致，已排除图片（默认折叠，点击展开审计）", expanded=False
        )
        self.tender_img_table = QTableWidget()
        self.tender_img_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tender_img_table.setMinimumHeight(210)
        self.tender_img_collapse.content_layout.addWidget(self.tender_img_table)
        lay.addWidget(self.tender_img_collapse)

        lay.addStretch(1)
        scroll.setWidget(page)
        return scroll

    # ------------------------------------------------------------------
    # 公共接口与交互事件
    # ------------------------------------------------------------------

    def set_bid_files(self, paths: Sequence[str]) -> None:
        self.bid_drop_zone.set_files(paths)

    def set_tender_files(self, paths: Sequence[str]) -> None:
        self.tender_drop_zone.set_files(paths)

    def _on_files_changed(self) -> None:
        cnt = len(self.bid_drop_zone.files())
        if cnt < 2:
            self.mode_pill.setText("待导入 ≥2 份投标文件")
        elif cnt == 2:
            self.mode_pill.setText("双份左右核对模式（2 份）")
        else:
            self.mode_pill.setText(f"多份矩阵 + 三方共同重复（{cnt} 份）")
        self._update_controls_state()

    def _on_invalid_files_dropped(self, rejected: List[str]) -> None:
        msg = f"已忽略不支持的文件格式：{', '.join(rejected)}（仅支持 .docx 与文字版 .pdf）"
        self.status_lbl.setText(msg)
        if not self._suppress_dialogs:
            QMessageBox.warning(self, "不支持的文件格式", msg)

    def _on_load_builtin_samples(self) -> None:
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        samples_dir = os.path.join(root_dir, "samples")
        bids = [
            os.path.join(samples_dir, "bid_A_华科建设.docx"),
            os.path.join(samples_dir, "bid_B_启航工程.pdf"),
            os.path.join(samples_dir, "bid_C_智联科技.docx"),
        ]
        tenders = [os.path.join(samples_dir, "tender_招标文件.docx")]
        existing_bids = [p for p in bids if os.path.isfile(p)]
        existing_tenders = [p for p in tenders if os.path.isfile(p)]
        if len(existing_bids) < 2:
            msg = "未在项目 samples/ 目录找到内置测试样本，请先运行 scripts/generate_samples.py。"
            self.status_lbl.setText(msg)
            if not self._suppress_dialogs:
                QMessageBox.information(self, "提示", msg)
            return
        self.set_bid_files(existing_bids)
        self.set_tender_files(existing_tenders)
        self.status_lbl.setText(
            f"已载入内置样本：{len(existing_bids)} 份投标文件 + {len(existing_tenders)} 份招标基准文件，可点击「开始离线查重」。"
        )

    def _update_ocr_pill(self, enabled: bool, status_msg: str) -> None:
        if enabled:
            self.ocr_pill.setObjectName("OcrPillOn")
            self.ocr_pill.setText("证书 OCR：已启用")
        else:
            self.ocr_pill.setObjectName("OcrPillOff")
            self.ocr_pill.setText("证书 OCR：未启用（降级）")
        self.ocr_pill.setToolTip(status_msg)
        self.ocr_pill.style().unpolish(self.ocr_pill)
        self.ocr_pill.style().polish(self.ocr_pill)

    def _update_controls_state(self) -> None:
        running = self._worker is not None and self._worker.isRunning()
        has_enough_bids = len(self.bid_drop_zone.files()) >= 2
        has_report = self.current_report is not None

        self.start_btn.setEnabled(has_enough_bids and not running)
        self.export_html_btn.setEnabled(has_report and not running)
        self.export_md_btn.setEnabled(has_report and not running)
        wl_total = self.whitelist_store.total_count
        self.whitelist_btn.setText(f"白名单 ({wl_total})")
        self.whitelist_btn.setToolTip(
            f"持久化白名单配置文件：{self.whitelist_store.path}\n仅保存哈希指纹与短标识，不保存标书正文。"
        )
        self.whitelist_btn.setEnabled((has_report or wl_total > 0) and not running)

    def _build_check_config(self) -> CheckConfig:
        raw_comps = self.ignore_company_input.text().replace("，", ",").replace("\n", ",")
        companies = [c.strip() for c in raw_comps.split(",") if c.strip()]
        ignore = IgnoreRules(ignore_company_names=companies)
        return CheckConfig(
            min_paragraph_chars=self.min_para_spin.value(),
            near_min_score=float(self.near_thresh_spin.value()),
            ignore=ignore,
        )

    def _select_ocr_backend(self) -> OCRBackend:
        if self._custom_ocr_backend is not None:
            if not self.enable_ocr_checkbox.isChecked():
                return DisabledOCRBackend("用户已在选项中关闭证书 OCR")
            return self._custom_ocr_backend
        if not self.enable_ocr_checkbox.isChecked():
            return DisabledOCRBackend("用户已在选项中关闭证书 OCR")
        return self._detected_ocr

    def start_check(self) -> None:
        """在后台线程启动离线查重，不阻塞界面。"""
        bid_files = self.bid_drop_zone.files()
        if len(bid_files) < 2:
            msg = "请先导入至少 2 份投标文件（.docx 或文字版 .pdf）。"
            self.last_error_message = msg
            self._show_error_banner(msg)
            if not self._suppress_dialogs:
                QMessageBox.warning(self, "文件数量不足", msg)
            return

        if self._worker is not None and self._worker.isRunning():
            return

        tender_files = self.tender_drop_zone.files()
        config = self._build_check_config()
        ocr_backend = self._select_ocr_backend()

        self.last_error_message = ""
        self.alert_frame.setVisible(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_lbl.setText("正在后台执行查重，界面可正常操作…")

        self._worker = CheckWorker(
            bid_files=bid_files,
            tender_files=tender_files,
            config=config,
            ocr_backend=ocr_backend,
            parent=self,
        )
        self._worker.progress.connect(self._on_worker_progress)
        self._worker.finished_report.connect(self._on_worker_finished)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.finished.connect(self._on_worker_thread_done)
        self._update_controls_state()
        self._worker.start()

    def _on_worker_progress(self, pct: int, message: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(f"[{pct}%] {message}")

    def _on_worker_finished(self, report: CheckReport) -> None:
        self.base_report = report
        # 每次新跑全量查重时保留已有白名单过滤并立即应用
        self._recompute_and_render()
        self.progress_bar.setValue(100)
        self.status_lbl.setText(
            f"查重完成（{report.generated_at}）："
            f"文本重复 {len(self.current_report.all_text_groups)} 组，"
            f"图片重复 {len(self.current_report.all_image_groups)} 组。"
        )
        self.result_stack.setCurrentIndex(1)
        self.check_completed.emit(self.current_report)

    def _on_worker_failed(self, err_msg: str) -> None:
        friendly = f"查重失败：{err_msg}"
        self.last_error_message = friendly
        self.status_lbl.setText(friendly)
        self._show_error_banner(friendly)
        self.check_failed.emit(friendly)
        if not self._suppress_dialogs:
            QMessageBox.critical(self, "查重出错", friendly)

    def _on_worker_thread_done(self) -> None:
        self.progress_bar.setVisible(False)
        self._update_controls_state()

    def _show_error_banner(self, text: str) -> None:
        self.warning_banner_text = text
        self.alert_frame.setObjectName("ErrorBanner")
        self.alert_lbl.setStyleSheet("color:#991B1B;font-size:12px;font-weight:600;background:transparent;")
        self.alert_lbl.setText(text)
        self.alert_frame.style().unpolish(self.alert_frame)
        self.alert_frame.style().polish(self.alert_frame)
        self.alert_frame.setVisible(True)

    def _show_warning_banner(self, text: str) -> None:
        self.warning_banner_text = text
        self.alert_frame.setObjectName("WarningBanner")
        self.alert_lbl.setStyleSheet("color:#92400E;font-size:12px;background:transparent;")
        self.alert_lbl.setText(text)
        self.alert_frame.style().unpolish(self.alert_frame)
        self.alert_frame.style().polish(self.alert_frame)
        self.alert_frame.setVisible(True)

    # ------------------------------------------------------------------
    # 白名单即时过滤、持久化落盘与重算
    # ------------------------------------------------------------------

    def _persist_whitelist(self) -> None:
        try:
            self.whitelist_store.save()
        except Exception as exc:
            msg = f"白名单配置保存失败（本次会话仍有效）：{exc}"
            self.status_lbl.setText(msg)
            self._show_warning_banner(msg)

    def ignore_text_norm(self, norm_text: str, preview_label: str = "") -> None:
        if not norm_text:
            return
        fp = text_fingerprint(norm_text)
        short_lbl = preview_label.strip() if preview_label else f"[段落] 指纹 #{fp[:8]}（{len(norm_text)} 字）"
        self.whitelist_store.add_text(norm_text, short_label=short_lbl, char_len=len(norm_text))
        self._persist_whitelist()
        self._recompute_and_render()

    def ignore_image_item(self, img: ImageItem) -> None:
        rule_id = f"IMG:{img.sha256[:16]}" if img.sha256 else f"IMG:{img.phash[:16]}"
        shas = [img.sha256] if img.sha256 else []
        phashes = [img.phash] if img.phash else []
        label = f"[图片] {img.doc_name} · {img.location} ({img.width}×{img.height}, pHash={img.phash})"
        self.whitelist_store.add_image(rule_id, shas, phashes, short_label=label)
        self._persist_whitelist()
        self._recompute_and_render()

    def ignore_image_group(self, group: ImageDuplicateGroup) -> None:
        shas = sorted({im.sha256 for im in group.images if im.sha256})
        phashes = sorted({im.phash for im in group.images if im.phash})
        rule_id = f"GRP:{group.group_id}:{shas[0][:10] if shas else group.group_id}"
        label = (
            f"[图片组 {group.group_id}] 涉及 {len(group.doc_ids)} 份 · "
            f"{' / '.join(group.match_types)}（{len(group.images)} 张图）"
        )
        self.whitelist_store.add_image(rule_id, shas, phashes, short_label=label)
        self._persist_whitelist()
        self._recompute_and_render()

    def restore_whitelist_text(self, fingerprint_key: str) -> None:
        if self.whitelist_store.remove_text(fingerprint_key):
            self._persist_whitelist()
            self._recompute_and_render()

    def restore_whitelist_image(self, rule_id: str) -> None:
        if self.whitelist_store.remove_image(rule_id):
            self._persist_whitelist()
            self._recompute_and_render()

    def clear_whitelist(self) -> None:
        had_items = self.whitelist_store.total_count > 0
        try:
            self.whitelist_store.clear(persist=True)
        except Exception as exc:
            msg = f"清除持久化白名单失败：{exc}"
            self.status_lbl.setText(msg)
            self._show_warning_banner(msg)
        if had_items or self.base_report is not None:
            self._recompute_and_render()
        else:
            self._update_controls_state()

    def _open_whitelist_dialog(self) -> None:
        dlg = WhitelistManagerDialog(
            get_ignored_texts=self.whitelist_store.text_labels,
            get_ignored_images=self.whitelist_store.image_labels,
            on_restore_text=self.restore_whitelist_text,
            on_restore_image=self.restore_whitelist_image,
            on_clear_all=self.clear_whitelist,
            config_path=str(self.whitelist_store.path),
            parent=self,
        )
        dlg.exec()

    def _recompute_and_render(self) -> None:
        if self.base_report is None:
            self._update_controls_state()
            return
        self.current_report = filter_report_with_whitelist(
            self.base_report,
            whitelist_store=self.whitelist_store,
        )
        self._render_report(self.current_report)
        self._update_controls_state()

    # ------------------------------------------------------------------
    # 查重结果渲染（各标签页）
    # ------------------------------------------------------------------

    def _render_report(self, report: CheckReport) -> None:
        # 顶部模式与 OCR 徽标
        if report.mode == "pair":
            self.mode_pill.setText("双份左右核对模式（2 份）")
        else:
            self.mode_pill.setText(f"多份矩阵 + 三方共同重复（{len(report.documents)} 份）")
        self._update_ocr_pill(report.ocr_enabled, report.ocr_status_message)

        # 告警条（扫描版 PDF / 高度雷同 >=95% / OCR 降级等）
        if report.warnings:
            self.warning_banner_text = "\n".join(report.warnings)
            has_critical = any(("扫描版" in w or "几乎完全相同" in w) for w in report.warnings)
            self.alert_frame.setObjectName("ErrorBanner" if has_critical else "WarningBanner")
            self.alert_lbl.setStyleSheet(
                "color:#991B1B;font-size:12px;font-weight:600;background:transparent;"
                if has_critical
                else "color:#92400E;font-size:12px;background:transparent;"
            )
            self.alert_lbl.setText(self.warning_banner_text)
            self.alert_frame.style().unpolish(self.alert_frame)
            self.alert_frame.style().polish(self.alert_frame)
            self.alert_frame.setVisible(True)
        else:
            self.warning_banner_text = ""
            self.alert_frame.setVisible(False)

        self._render_overview_tab(report)
        self._render_text_tab(report)
        self._render_images_tab(report)
        self._render_metadata_tab(report)
        self._render_tender_audit_tab(report)

        # 更新各 Tab 标题计数
        self.tabs.setTabText(1, f"文字重复对照 ({len(report.all_text_groups)})")
        self.tabs.setTabText(2, f"图片重复组 ({len(report.all_image_groups)})")
        self.tabs.setTabText(3, f"文档痕迹 ({len(report.metadata_findings)})")
        te = report.tender_exclusion
        if te.enabled:
            self.tabs.setTabText(
                4, f"招标已排除审计 ({te.excluded_text_segment_count}段/{te.excluded_image_count}图)"
            )
        else:
            self.tabs.setTabText(4, "招标已排除审计")

    def _render_overview_tab(self, report: CheckReport) -> None:
        # 清空旧 KPI 行容器
        while self.kpi_layout.count():
            item = self.kpi_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                sub_lay = item.layout()
                while sub_lay.count():
                    sub_item = sub_lay.takeAt(0)
                    if sub_item.widget() is not None:
                        sub_item.widget().deleteLater()

        valid_rates = [ps.text_dup_rate for ps in report.pairwise_summaries if ps.text_dup_rate is not None]
        max_rate = max(valid_rates) if valid_rates else None
        full_pairs = [
            (ps.full_text_similarity, f"{ps.doc_a_id}↔{ps.doc_b_id}")
            for ps in report.pairwise_summaries
            if ps.full_text_similarity is not None
        ]
        max_full_sim: Optional[float] = None
        max_full_pair_label = ""
        if full_pairs:
            max_full_sim, max_full_pair_label = max(full_pairs, key=lambda x: x[0])
        matched_certs = sorted({c for g in report.all_image_groups for c in g.matched_cert_numbers})
        te = report.tender_exclusion

        is_nearly_identical = max_full_sim is not None and max_full_sim >= 0.95
        full_kpi_title = (
            "全文一致性（含招标原文）"
            if report.mode == "pair"
            else "最高全文一致性（含招标原文）"
        )
        if is_nearly_identical:
            full_kpi_sub = f"高危雷同（{max_full_pair_label}），与剔除招标后重复率严格分开"
        elif report.mode == "pair":
            full_kpi_sub = "含招标原文，不受招标排除与白名单影响"
        else:
            full_kpi_sub = (
                f"最高对：{max_full_pair_label}（含招标原文，详见下方矩阵）"
                if max_full_pair_label
                else "含招标原文，不受招标排除与白名单影响"
            )

        # 内联 >=95% 高度雷同警告条（融入新浅色警告条风格）
        identical_warnings = [w for w in report.warnings if "几乎完全相同" in w]
        if identical_warnings:
            self.identical_callout_lbl.setText("\n".join(identical_warnings))
            self.identical_callout.setVisible(True)
        else:
            self.identical_callout.setVisible(False)

        row1_cards: List[QFrame] = [
            _create_kpi_card(
                "参检投标文件",
                f"{len(report.documents)} 份",
                "双份核对模式" if report.mode == "pair" else "多份矩阵 + 三方共同重复",
                "KpiCardPrimary",
                value_color="#111827",
                badge_text="双份" if report.mode == "pair" else "多份联查",
                badge_tone="primary",
            ),
            _create_kpi_card(
                full_kpi_title,
                f"⚠ {_fmt_full_pct(max_full_sim)}" if is_nearly_identical else _fmt_full_pct(max_full_sim),
                full_kpi_sub,
                "KpiCardDanger" if is_nearly_identical else "KpiCard",
                value_color="#B91C1C" if is_nearly_identical else "#111827",
                badge_text="≥95% 雷同" if is_nearly_identical else ("偏高" if (max_full_sim or 0.0) >= 0.70 else ""),
                badge_tone="danger" if is_nearly_identical else "warn",
            ),
            _create_kpi_card(
                "最高文字重复率（剔除招标后）",
                _fmt_pct(max_rate),
                "仅计有效正文，与全文一致性严格分开",
                "KpiCardDanger" if (max_rate or 0) >= 0.40 else "KpiCard",
                value_color="#B91C1C" if (max_rate or 0) >= 0.40 else ("#92400E" if (max_rate or 0) >= 0.25 else "#111827"),
                badge_text="高风险" if (max_rate or 0) >= 0.40 else ("关注" if (max_rate or 0) >= 0.25 else ""),
                badge_tone="danger" if (max_rate or 0) >= 0.40 else "warn",
            ),
            _create_kpi_card(
                "招标一致已排除",
                f"{te.excluded_text_segment_count} 处 / {te.excluded_image_count} 图" if te.enabled else "未导入",
                (
                    f"整段排除 {te.full_excluded_paragraph_count} 段 · 混合段保留 {te.partial_paragraph_count} 段"
                    if te.enabled
                    else "可在左侧导入招标基准文件"
                ),
                "KpiCardOk" if te.enabled else "KpiCard",
                value_color="#111827",
                badge_text="已启用" if te.enabled else "未启用",
                badge_tone="ok" if te.enabled else "neutral",
            ),
        ]

        row2_cards: List[QFrame] = [
            _create_kpi_card(
                "文字重复组（跨 ≥2 份）",
                f"{len(report.all_text_groups)} 组",
                f"三方共同重复 {len(report.common_text_groups)} 组" if len(report.documents) >= 3 else "含完全重复与近似重复",
                "KpiCard",
                value_color="#111827",
                badge_text=f"三方 {len(report.common_text_groups)}" if len(report.common_text_groups) > 0 else "",
                badge_tone="warn",
            ),
            _create_kpi_card(
                "图片重复组（跨 ≥2 份）",
                f"{len(report.all_image_groups)} 组",
                (f"命中证书号：{', '.join(matched_certs[:2])}" if matched_certs else "含原图/缩放压缩/裁剪复用"),
                "KpiCardDanger" if matched_certs else "KpiCard",
                value_color="#B91C1C" if matched_certs else "#111827",
                badge_text="证书命中" if matched_certs else ("有重复" if report.all_image_groups else "无重复"),
                badge_tone="danger" if matched_certs else ("warn" if report.all_image_groups else "ok"),
            ),
            _create_kpi_card(
                "文档痕迹雷同线索",
                f"{len(report.metadata_findings)} 项",
                "作者、修改人、模板、创建时间",
                "KpiCard",
                value_color="#111827",
                badge_text="待核查" if report.metadata_findings else "正常",
                badge_tone="warn" if report.metadata_findings else "ok",
            ),
        ]

        r1_wrap = QWidget()
        r1_lay = QHBoxLayout(r1_wrap)
        r1_lay.setContentsMargins(0, 0, 0, 0)
        r1_lay.setSpacing(12)
        for card in row1_cards:
            r1_lay.addWidget(card, 1)
        self.kpi_layout.addWidget(r1_wrap)

        r2_wrap = QWidget()
        r2_lay = QHBoxLayout(r2_wrap)
        r2_lay.setContentsMargins(0, 0, 0, 0)
        r2_lay.setSpacing(12)
        for card in row2_cards:
            r2_lay.addWidget(card, 1)
        self.kpi_layout.addWidget(r2_wrap)

        # 矩阵标题按份数自动切换文案
        if report.mode == "pair":
            self.matrix_section_title.setText("双份核对结果矩阵（2 份自动切换为双份对照，点击单元格跳转左右对照）")
        else:
            self.matrix_section_title.setText(
                f"两两相似度矩阵（{len(report.documents)} 份自动联查 · 点击任意交叉单元格跳转该两份对照）"
            )

        # 填充三张独立矩阵表（仅投标文件，绝不包含招标基准）
        docs = report.documents
        n = len(docs)

        def _short_doc_label(doc_id: str, file_name: str, max_stem: int = 10) -> str:
            stem = os.path.splitext(file_name)[0]
            if len(stem) > max_stem:
                stem = stem[:max_stem] + "…"
            return f"{doc_id}\n{stem}"

        def _short_row_label(doc_id: str, file_name: str, max_stem: int = 14) -> str:
            stem = os.path.splitext(file_name)[0]
            if len(stem) > max_stem:
                stem = stem[:max_stem] + "…"
            return f"{doc_id} {stem}"

        col_headers = [_short_doc_label(d.doc_id, d.file_name) for d in docs]
        row_headers = [_short_row_label(d.doc_id, d.file_name) for d in docs]
        row_h = 34
        hdr_h = 44
        mat_h = hdr_h + n * row_h + 4

        for tbl in (self.text_matrix_table, self.image_matrix_table, self.full_text_matrix_table):
            tbl.clear()
            tbl.setRowCount(n)
            tbl.setColumnCount(n)
            tbl.setHorizontalHeaderLabels(col_headers)
            tbl.setVerticalHeaderLabels(row_headers)
            for idx_d, d in enumerate(docs):
                tbl.horizontalHeaderItem(idx_d).setToolTip(f"{d.doc_id} {d.file_name}")
                tbl.verticalHeaderItem(idx_d).setToolTip(f"{d.doc_id} {d.file_name}")
            tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            tbl.horizontalHeader().setFixedHeight(hdr_h)
            tbl.verticalHeader().setDefaultSectionSize(row_h)
            tbl.setFixedHeight(min(300, mat_h))

        for r, da in enumerate(docs):
            for c, db in enumerate(docs):
                if r == c:
                    for tbl in (self.text_matrix_table, self.image_matrix_table, self.full_text_matrix_table):
                        diag = QTableWidgetItem("—")
                        diag.setTextAlignment(Qt.AlignCenter)
                        diag.setBackground(QBrush(QColor("#F9FAFB")))
                        diag.setForeground(QBrush(QColor("#9CA3AF")))
                        tbl.setItem(r, c, diag)
                else:
                    rate = report.text_matrix.get((da.doc_id, db.doc_id))
                    t_item = QTableWidgetItem(_fmt_pct(rate))
                    t_item.setTextAlignment(Qt.AlignCenter)
                    t_item.setData(Qt.UserRole, (da.doc_id, db.doc_id))
                    if rate is None:
                        t_item.setBackground(QBrush(QColor("#F3F4F6")))
                        t_item.setForeground(QBrush(QColor("#6B7280")))
                    elif rate >= 0.40:
                        t_item.setBackground(QBrush(QColor("#FDECEC")))
                        t_item.setForeground(QBrush(QColor("#B42318")))
                    elif rate >= 0.20:
                        t_item.setBackground(QBrush(QColor("#FEF6E7")))
                        t_item.setForeground(QBrush(QColor("#9A5B13")))
                    elif rate > 0:
                        t_item.setBackground(QBrush(QColor("#F3F6FA")))
                        t_item.setForeground(QBrush(QColor("#2F4B7C")))
                    self.text_matrix_table.setItem(r, c, t_item)

                    cnt = report.image_pair_matrix.get((da.doc_id, db.doc_id), 0)
                    i_item = QTableWidgetItem(f"{cnt} 组")
                    i_item.setTextAlignment(Qt.AlignCenter)
                    i_item.setData(Qt.UserRole, (da.doc_id, db.doc_id))
                    if cnt >= 2:
                        i_item.setBackground(QBrush(QColor("#FDECEC")))
                        i_item.setForeground(QBrush(QColor("#B42318")))
                    elif cnt == 1:
                        i_item.setBackground(QBrush(QColor("#FEF6E7")))
                        i_item.setForeground(QBrush(QColor("#9A5B13")))
                    else:
                        i_item.setForeground(QBrush(QColor("#6B7280")))
                    self.image_matrix_table.setItem(r, c, i_item)

                    f_sim = report.full_text_matrix.get((da.doc_id, db.doc_id))
                    f_txt = (
                        f"⚠ {_fmt_full_pct(f_sim)}（几乎完全相同）"
                        if f_sim is not None and f_sim >= 0.95
                        else _fmt_full_pct(f_sim)
                    )
                    f_item = QTableWidgetItem(f_txt)
                    f_item.setTextAlignment(Qt.AlignCenter)
                    f_item.setToolTip(
                        "全文一致性（含招标原文，字符 5-gram 多重集 Dice），与剔除招标原文后的文字重复率严格分开"
                    )
                    if f_sim is None:
                        f_item.setBackground(QBrush(QColor("#F3F4F6")))
                        f_item.setForeground(QBrush(QColor("#6B7280")))
                    elif f_sim >= 0.95:
                        f_item.setBackground(QBrush(QColor("#FADAD8")))
                        f_item.setForeground(QBrush(QColor("#991B1B")))
                        font = f_item.font()
                        font.setBold(True)
                        f_item.setFont(font)
                    elif f_sim >= 0.70:
                        f_item.setBackground(QBrush(QColor("#FEF6E7")))
                        f_item.setForeground(QBrush(QColor("#9A5B13")))
                    elif f_sim > 0:
                        f_item.setBackground(QBrush(QColor("#F3F6FA")))
                        f_item.setForeground(QBrush(QColor("#2F4B7C")))
                    self.full_text_matrix_table.setItem(r, c, f_item)

        # 参检文件概况表（直接读取 DocumentData 明确属性，展示全文/参与查重/招标已排除三项段落计数）
        self.docs_table.clear()
        self.docs_table.setRowCount(len(docs))
        self.docs_table.setColumnCount(9)
        self.docs_table.setHorizontalHeaderLabels(
            [
                "编号",
                "文件名",
                "格式",
                "页数",
                "全文段落数",
                "参与查重段落数",
                "招标已排除段落数",
                "有效字数 / 图片",
                "文字层状态",
            ]
        )
        for idx, d in enumerate(docs):
            pages_str = str(d.page_count) if d.page_count is not None else "Word(流式)"
            status_str = "扫描版 PDF（文字无法查）" if d.is_scanned_pdf else "正常"
            row_vals = [
                d.doc_id,
                d.file_name,
                f".{d.file_type}",
                pages_str,
                f"{d.total_paragraph_count} 段",
                f"{d.active_paragraph_count} 段",
                f"{d.tender_excluded_paragraph_count} 段",
                f"{d.active_char_count} 字 / {len(d.active_images)} 图",
                status_str,
            ]
            for col, val in enumerate(row_vals):
                cell = QTableWidgetItem(val)
                if col in (0, 2, 3, 4, 5, 6, 8):
                    cell.setTextAlignment(Qt.AlignCenter)
                if col == 6 and d.tender_excluded_paragraph_count > 0:
                    cell.setForeground(QBrush(QColor("#92400E")))
                if col == 8:
                    cell.setForeground(QBrush(QColor("#B91C1C" if d.is_scanned_pdf else "#166534")))
                self.docs_table.setItem(idx, col, cell)
        hdr = self.docs_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Stretch)
        for compact_col in (0, 2, 3, 4, 5, 6):
            hdr.setSectionResizeMode(compact_col, QHeaderView.ResizeToContents)
        self.docs_table.verticalHeader().setVisible(False)
        self.docs_table.verticalHeader().setDefaultSectionSize(31)
        self.docs_table.setFixedHeight(min(260, 36 + len(docs) * 31 + 4))

        # 概览页内嵌默认折叠的「与招标文件一致，已排除」区块
        if te.enabled:
            self.tender_collapse_overview.set_title(
                f"与招标文件一致，已排除（默认折叠，点击展开审计）—— "
                f"文字 {te.excluded_text_segment_count} 处/{te.excluded_text_char_count} 字"
                f"（混合段保留 {te.partial_paragraph_count} 段），图片 {te.excluded_image_count} 张"
            )
            self.tender_collapse_overview.setVisible(True)
            rows_data: List[List[str]] = []
            for tx in te.excluded_text_items:
                if tx.retained_full_paragraph:
                    ex_note = (
                        f"命中 {tx.excluded_char_len} 字（覆盖率不足 {tx.coverage_ratio * 100:.1f}%，整段保留查重）"
                    )
                elif tx.is_partial_paragraph:
                    ex_note = f"排除 {tx.excluded_char_len} 字（剩余 {tx.remaining_char_len} 字保留查重）"
                else:
                    ex_note = f"排除 {tx.excluded_char_len} 字（整段排除）"
                rows_data.append(
                    [
                        "文字片段",
                        f"{tx.bid_doc_id} ({tx.bid_doc_name})",
                        tx.bid_location,
                        f"{tx.tender_doc_id} · {tx.tender_location}",
                        ex_note,
                    ]
                )
            for imx in te.excluded_image_items:
                rows_data.append(
                    [
                        "单张图片",
                        f"{imx.bid_doc_id} ({imx.bid_doc_name})",
                        imx.bid_location,
                        f"{imx.tender_doc_id} · {imx.tender_location}",
                        f"{imx.match_type} ({imx.similarity * 100:.1f}%)",
                    ]
                )
            self.tender_overview_table.clear()
            self.tender_overview_table.setRowCount(len(rows_data))
            self.tender_overview_table.setColumnCount(5)
            self.tender_overview_table.setHorizontalHeaderLabels(
                ["类别", "投标文件", "投标定位", "对应招标基准", "排除说明"]
            )
            for r_idx, r_vals in enumerate(rows_data):
                for c_idx, val in enumerate(r_vals):
                    self.tender_overview_table.setItem(r_idx, c_idx, QTableWidgetItem(val))
            self.tender_overview_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        else:
            self.tender_collapse_overview.set_title("与招标文件一致，已排除（未导入招标基准文件）")
            self.tender_collapse_overview.set_expanded(False)
            self.tender_collapse_overview.setVisible(False)

    def _on_matrix_cell_clicked(self, row: int, col: int) -> None:
        if row == col or self.current_report is None:
            return
        item = self.text_matrix_table.item(row, col)
        if item is None:
            return
        pair_key = item.data(Qt.UserRole)
        if not pair_key:
            return
        da_id, db_id = sorted(pair_key)
        target_key = f"PAIR:{da_id}:{db_id}"
        for idx in range(self.text_pair_filter.count()):
            if self.text_pair_filter.itemData(idx) == target_key:
                self.text_pair_filter.setCurrentIndex(idx)
                break
        self.tabs.setCurrentIndex(1)

    def _on_image_matrix_cell_clicked(self, row: int, col: int) -> None:
        if row == col or self.current_report is None:
            return
        self.tabs.setCurrentIndex(2)

    # ------------------------------------------------------------------
    # Tab 2：文字重复对照
    # ------------------------------------------------------------------

    def _render_text_tab(self, report: CheckReport) -> None:
        prev_data = self.text_pair_filter.currentData()
        self.text_pair_filter.blockSignals(True)
        self.text_pair_filter.clear()

        if len(report.documents) >= 3:
            self.text_pair_filter.addItem(
                f"三方及以上共同重复段落 ({len(report.common_text_groups)} 组)", "COMMON"
            )
            self.text_pair_filter.addItem("全部两两重复明细", "ALL_PAIRS")
        for ps in report.pairwise_summaries:
            da_id, db_id = sorted((ps.doc_a_id, ps.doc_b_id))
            label = (
                f"{ps.doc_a_id}({ps.doc_a_name}) ↔ {ps.doc_b_id}({ps.doc_b_name})"
                f"  [{_fmt_pct(ps.text_dup_rate)} · {len(ps.text_matches)}条]"
            )
            self.text_pair_filter.addItem(label, f"PAIR:{da_id}:{db_id}")

        # 尽量保留当前筛选；多份模式下若有三方共同重复则默认展示“全部两两”或“三方共同”
        restored = False
        if prev_data:
            for i in range(self.text_pair_filter.count()):
                if self.text_pair_filter.itemData(i) == prev_data:
                    self.text_pair_filter.setCurrentIndex(i)
                    restored = True
                    break
        if not restored:
            if len(report.documents) >= 3 and not report.common_text_groups:
                self.text_pair_filter.setCurrentIndex(1)
            else:
                self.text_pair_filter.setCurrentIndex(0)

        self.text_pair_filter.blockSignals(False)
        self._refresh_text_match_list()

    def _refresh_text_match_list(self) -> None:
        self.text_match_list.clear()
        self._displayed_text_entries = []
        self.ignore_text_btn.setEnabled(False)

        report = self.current_report
        if report is None:
            self.text_compare_browser.setHtml("<p style='color:#64748b;'>暂无查重结果。</p>")
            return

        scope = self.text_pair_filter.currentData()
        type_filter = self.text_type_filter.currentText()

        if scope == "COMMON":
            for g in report.common_text_groups:
                if type_filter == "完全重复" and g.match_type != "完全重复":
                    continue
                if type_filter == "近似重复" and g.match_type == "完全重复":
                    continue
                self._displayed_text_entries.append({"kind": "group", "group": g})
                item = QListWidgetItem(
                    f"[{g.group_id}] {g.match_type} · {len(g.doc_ids)}方共同 · {g.avg_similarity * 100:.1f}%\n"
                    f"{_snippet(g.blocks[0].check_raw_text, 44)}"
                )
                self.text_match_list.addItem(item)
        else:
            for ps in report.pairwise_summaries:
                da_id, db_id = sorted((ps.doc_a_id, ps.doc_b_id))
                if scope != "ALL_PAIRS" and scope != f"PAIR:{da_id}:{db_id}":
                    continue
                for tm in ps.text_matches:
                    if type_filter == "完全重复" and tm.match_type != "exact":
                        continue
                    if type_filter == "近似重复" and tm.match_type != "near":
                        continue
                    t_lbl = "完全重复" if tm.match_type == "exact" else "近似重复"
                    self._displayed_text_entries.append({"kind": "pair", "pair": tm, "ps": ps})
                    item = QListWidgetItem(
                        f"[{t_lbl} {tm.similarity * 100:.1f}%] {ps.doc_a_id}↔{ps.doc_b_id}\n"
                        f"{tm.block_a.location} | {_snippet(tm.block_a.check_raw_text, 34)}"
                    )
                    self.text_match_list.addItem(item)

        if self._displayed_text_entries:
            self.text_match_list.setCurrentRow(0)
        else:
            self.text_compare_browser.setHtml(
                "<div style='padding:20px;color:#64748b;'>当前筛选条件下无重复正文段落（若为扫描版 PDF，请查看顶部扫描件告警）。</div>"
            )

    def _on_text_entry_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._displayed_text_entries):
            self.ignore_text_btn.setEnabled(False)
            return

        self.ignore_text_btn.setEnabled(True)
        entry = self._displayed_text_entries[row]
        if entry["kind"] == "group":
            g: TextDuplicateGroup = entry["group"]
            ref_text = g.blocks[0].check_raw_text
            rows_html: List[str] = []
            for blk in g.blocks:
                _, segs_cur = highlight_common_spans(ref_text, blk.check_raw_text)
                note = (
                    f" <span style='background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
                    f"padding:1px 7px;border-radius:9px;font-size:11px;font-weight:500;'>"
                    f"混合段已剔除招标 {blk.tender_excluded_chars} 字</span>"
                    if blk.tender_excluded_chars > 0
                    else ""
                )
                rows_html.append(
                    f"<div style='border:1px solid #E5E7EB;border-radius:10px;padding:14px 16px;"
                    f"margin-bottom:12px;background:#FFFFFF;'>"
                    f"<div style='font-weight:600;color:#2F4B7C;font-size:12px;margin-bottom:8px;'>"
                    f"{_esc(blk.doc_id)} ({_esc(blk.doc_name)}) · <span style='color:#6B7280;font-weight:400;'>"
                    f"{_esc(blk.location)}</span>{note}</div>"
                    f"<div style='line-height:1.85;font-size:13px;color:#1F2937;'>{_render_highlighted_spans(segs_cur)}</div>"
                    f"</div>"
                )
            type_css = (
                "background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;"
                if g.match_type == "完全重复"
                else "background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;"
            )
            html_doc = (
                f"<div style='padding:4px;'>"
                f"<div style='margin-bottom:12px;'>"
                f"<span style='{type_css}padding:2px 9px;border-radius:10px;font-size:11px;font-weight:600;'>"
                f"{_esc(g.match_type)}</span> "
                f"<span style='background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
                f"padding:2px 9px;border-radius:10px;font-size:11px;font-weight:600;'>"
                f"涉及 {len(g.doc_ids)} 份 · 平均相似度 {g.avg_similarity * 100:.1f}%</span> "
                f"<span style='color:#6B7280;font-size:12px;margin-left:4px;'>[{_esc(g.group_id)}]</span>"
                f"</div>"
                f"{''.join(rows_html)}</div>"
            )
            self.text_compare_browser.setHtml(html_doc)
        else:
            tm: TextMatchPair = entry["pair"]
            ba: TextBlock = tm.block_a
            bb: TextBlock = tm.block_b
            segs_a, segs_b = highlight_common_spans(ba.check_raw_text, bb.check_raw_text)
            t_lbl = "完全重复" if tm.match_type == "exact" else "近似重复"
            badge_css = (
                "background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;"
                if tm.match_type == "exact"
                else "background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;"
            )
            note_a = (
                f" <span style='background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
                f"padding:1px 6px;border-radius:9px;font-size:11px;'>混合段已剔除招标{ba.tender_excluded_chars}字</span>"
                if ba.tender_excluded_chars > 0
                else ""
            )
            note_b = (
                f" <span style='background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
                f"padding:1px 6px;border-radius:9px;font-size:11px;'>混合段已剔除招标{bb.tender_excluded_chars}字</span>"
                if bb.tender_excluded_chars > 0
                else ""
            )
            html_doc = (
                f"<div style='padding:4px;'>"
                f"<div style='margin-bottom:12px;'>"
                f"<span style='{badge_css}padding:2px 9px;border-radius:10px;font-size:11px;font-weight:600;'>{t_lbl}</span> "
                f"<span style='background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
                f"padding:2px 9px;border-radius:10px;font-size:11px;font-weight:600;'>相似度 {tm.similarity * 100:.1f}%</span> "
                f"<span style='color:#6B7280;font-size:12px;margin-left:6px;'>{_esc(tm.detail)}</span></div>"
                f"<table width='100%' cellspacing='8' cellpadding='14' style='border-collapse:separate;'>"
                f"<tr>"
                f"<td width='50%' valign='top' style='border:1px solid #E5E7EB;border-radius:10px;background:#FFFFFF;'>"
                f"<div style='color:#2F4B7C;font-weight:600;font-size:12px;margin-bottom:8px;'>"
                f"{_esc(ba.doc_id)} ({_esc(ba.doc_name)})<br>"
                f"<span style='color:#6B7280;font-weight:400;'>{_esc(ba.location)}</span>{note_a}</div>"
                f"<div style='line-height:1.85;font-size:13px;color:#1F2937;'>{_render_highlighted_spans(segs_a)}</div>"
                f"</td>"
                f"<td width='50%' valign='top' style='border:1px solid #E5E7EB;border-radius:10px;background:#FFFFFF;'>"
                f"<div style='color:#2F4B7C;font-weight:600;font-size:12px;margin-bottom:8px;'>"
                f"{_esc(bb.doc_id)} ({_esc(bb.doc_name)})<br>"
                f"<span style='color:#6B7280;font-weight:400;'>{_esc(bb.location)}</span>{note_b}</div>"
                f"<div style='line-height:1.85;font-size:13px;color:#1F2937;'>{_render_highlighted_spans(segs_b)}</div>"
                f"</td>"
                f"</tr></table></div>"
            )
            self.text_compare_browser.setHtml(html_doc)

    def _on_ignore_selected_text(self) -> None:
        row = self.text_match_list.currentRow()
        if row < 0 or row >= len(self._displayed_text_entries):
            return
        entry = self._displayed_text_entries[row]
        changed = False
        if entry["kind"] == "group":
            g: TextDuplicateGroup = entry["group"]
            for blk in g.blocks:
                if blk.normalized_text:
                    fp = text_fingerprint(blk.normalized_text)
                    short_label = f"[段落] {blk.doc_name} · {blk.location} ({blk.char_len}字, #{fp[:8]})"
                    self.whitelist_store.add_text(
                        blk.normalized_text,
                        short_label=short_label,
                        char_len=blk.char_len,
                    )
                    changed = True
        else:
            tm: TextMatchPair = entry["pair"]
            for blk in (tm.block_a, tm.block_b):
                if blk.normalized_text:
                    fp = text_fingerprint(blk.normalized_text)
                    short_label = f"[段落] {blk.doc_name} · {blk.location} ({blk.char_len}字, #{fp[:8]})"
                    self.whitelist_store.add_text(
                        blk.normalized_text,
                        short_label=short_label,
                        char_len=blk.char_len,
                    )
                    changed = True
        if changed:
            self._persist_whitelist()
            self._recompute_and_render()

    # ------------------------------------------------------------------
    # Tab 3：图片重复组（缩略图并排 + OCR 证书编号 + 大图预览 + 忽略白名单）
    # ------------------------------------------------------------------

    def _render_images_tab(self, report: CheckReport) -> None:
        # 清理旧卡片
        while self.image_groups_layout.count():
            item = self.image_groups_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not report.all_image_groups:
            empty = QLabel("未检出重复图片组（小图标/Logo、模板图及与招标文件一致的图片已自动排除）。")
            empty.setStyleSheet("color:#64748b;padding:24px;font-size:13px;")
            self.image_groups_layout.addWidget(empty)
            self.image_groups_layout.addStretch(1)
            return

        for g in report.all_image_groups:
            card = self._build_image_group_card(g, report.ocr_enabled)
            self.image_groups_layout.addWidget(card)
        self.image_groups_layout.addStretch(1)

    def _build_image_group_card(self, group: ImageDuplicateGroup, ocr_enabled: bool) -> QFrame:
        card = QFrame()
        card.setObjectName("GroupCard")
        apply_soft_shadow(card, blur_radius=12, y_offset=2, alpha=12)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 组标题行
        head = QHBoxLayout()
        head.setSpacing(8)
        risk_color = (
            "background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;"
            if "高风险" in group.risk_level
            else (
                "background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;"
                if "中风险" in group.risk_level
                else "background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;"
            )
        )
        risk_lbl = QLabel(group.risk_level)
        risk_lbl.setStyleSheet(
            f"{risk_color}border-radius:10px;padding:2px 9px;font-weight:600;font-size:11px;"
        )
        head.addWidget(risk_lbl)

        title_lbl = QLabel(
            f"<b style='color:#111827;'>[{group.group_id}] {' / '.join(group.match_types)}</b>"
            f" <span style='color:#6B7280;'>· 涉及 {len(group.doc_ids)} 份 · "
            f"相似度 {group.min_similarity * 100:.1f}% ~ {group.max_similarity * 100:.1f}%</span>"
        )
        title_lbl.setStyleSheet("font-size:13px;background:transparent;")
        head.addWidget(title_lbl)

        if len(group.doc_ids) >= 3:
            c_lbl = QLabel(f"{len(group.doc_ids)}方共同重复")
            c_lbl.setStyleSheet(
                "background:#FEF2F2;color:#B91C1C;border:1px solid #FECACA;"
                "border-radius:10px;padding:2px 8px;font-size:11px;font-weight:600;"
            )
            head.addWidget(c_lbl)

        head.addStretch(1)

        ignore_grp_btn = QPushButton("忽略整组图片（加入白名单）")
        ignore_grp_btn.setObjectName("DangerGhostBtn")
        ignore_grp_btn.clicked.connect(lambda _=False, grp=group: self.ignore_image_group(grp))
        head.addWidget(ignore_grp_btn)
        lay.addLayout(head)

        # 风险说明 + OCR 证书编号醒目标注
        reason_lbl = QLabel(f"风险判定：{group.risk_reason}")
        reason_lbl.setWordWrap(True)
        reason_lbl.setStyleSheet("color:#4B5563;font-size:12px;background:transparent;")
        lay.addWidget(reason_lbl)

        if group.matched_cert_numbers:
            cert_bar = QLabel(
                f"OCR 证书编号高风险匹配：{', '.join(group.matched_cert_numbers)}"
            )
            cert_bar.setStyleSheet(
                "background:#FEF2F2;color:#991B1B;border:1px solid #FECACA;border-left:3px solid #DC2626;"
                "border-radius:7px;padding:7px 12px;font-size:12px;font-weight:600;"
            )
            lay.addWidget(cert_bar)
        elif not ocr_enabled:
            degrade_bar = QLabel("证书 OCR 未启用（当前仅通过视觉特征完成比对，未抽取证书编号）")
            degrade_bar.setStyleSheet(
                "background:#FFFBEB;color:#92400E;border:1px solid #FDE68A;border-left:3px solid #D97706;"
                "border-radius:7px;padding:6px 10px;font-size:11px;"
            )
            lay.addWidget(degrade_bar)

        # 并排缩略图行
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(12)
        for im in group.images:
            tile = QFrame()
            tile.setObjectName("ImgTileCard")
            t_lay = QVBoxLayout(tile)
            t_lay.setContentsMargins(10, 10, 10, 10)
            t_lay.setSpacing(6)

            thumb = ClickableThumbnailLabel()
            thumb.setFixedHeight(165)
            thumb.setMinimumWidth(210)
            thumb.setStyleSheet("background:#F8F9FB;border:1px solid #ECEEF2;border-radius:6px;")
            thumb.setToolTip("点击查看大图与 OCR 识别原文")
            pm = pixmap_from_bytes(im.raw_bytes)
            if not pm.isNull():
                thumb.setPixmap(pm.scaled(240, 155, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                thumb.setText("无法解码缩略图")
            thumb.clicked.connect(
                lambda image_obj=im, ocr_on=ocr_enabled: self._open_image_lightbox(image_obj, ocr_on)
            )
            t_lay.addWidget(thumb)

            meta_lines = [
                f"<b style='color:#111827;'>{im.doc_id} {im.doc_name}</b>",
                f"<span style='color:#4B5563;'>{im.location}</span>",
                f"<span style='color:#6B7280;'>{im.image_id} · {im.width}×{im.height} {im.img_format}</span>",
            ]
            if im.cert_numbers:
                meta_lines.append(
                    f"<span style='color:#B91C1C;font-weight:600;'>编号：{', '.join(im.cert_numbers)}</span>"
                )
                if im.cert_company:
                    meta_lines.append(f"<span style='color:#374151;'>单位：{im.cert_company}</span>")
                if im.cert_expiry:
                    meta_lines.append(f"<span style='color:#374151;'>有效期至：{im.cert_expiry}</span>")
            meta_lbl = QLabel("<br>".join(meta_lines))
            meta_lbl.setWordWrap(True)
            meta_lbl.setStyleSheet("font-size:11px;background:transparent;")
            t_lay.addWidget(meta_lbl)

            tile_btns = QHBoxLayout()
            tile_btns.setSpacing(6)
            view_btn = QPushButton("查看大图")
            view_btn.setObjectName("SubtleSmallBtn")
            view_btn.clicked.connect(
                lambda _=False, image_obj=im, ocr_on=ocr_enabled: self._open_image_lightbox(image_obj, ocr_on)
            )
            ig_btn = QPushButton("忽略此图")
            ig_btn.setObjectName("DangerGhostBtn")
            ig_btn.clicked.connect(lambda _=False, image_obj=im: self.ignore_image_item(image_obj))
            tile_btns.addWidget(view_btn)
            tile_btns.addWidget(ig_btn)
            t_lay.addLayout(tile_btns)

            tiles_row.addWidget(tile, 1)

        tiles_row.addStretch(0)
        lay.addLayout(tiles_row)
        return card

    def _open_image_lightbox(self, image_item: ImageItem, ocr_enabled: bool) -> None:
        dlg = ImageLightboxDialog(image_item, ocr_enabled=ocr_enabled, parent=self)
        dlg.exec()

    # ------------------------------------------------------------------
    # Tab 4：文档痕迹
    # ------------------------------------------------------------------

    def _render_metadata_tab(self, report: CheckReport) -> None:
        self.metadata_findings_list.clear()
        if report.metadata_findings:
            for f in report.metadata_findings:
                it = QListWidgetItem(
                    f"【{f.risk_level}】{f.field_name}：{f.value} — 涉及 {', '.join(f.doc_names)}（{f.detail}）"
                )
                if "高风险" in f.risk_level:
                    it.setForeground(QBrush(QColor("#b91c1c")))
                self.metadata_findings_list.addItem(it)
        else:
            self.metadata_findings_list.addItem("未检出明显的文档元数据雷同线索。")

        self.metadata_table.clear()
        self.metadata_table.setRowCount(len(report.documents))
        self.metadata_table.setColumnCount(7)
        self.metadata_table.setHorizontalHeaderLabels(
            ["文件", "作者", "最后修改人", "创建时间", "修改时间", "模板", "生成软件"]
        )
        for r, d in enumerate(report.documents):
            m = d.metadata
            app_str = " / ".join(x for x in (m.application, m.producer) if x)
            vals = [
                f"{d.doc_id} ({d.file_name})",
                m.author or "—",
                m.last_modified_by or "—",
                m.created or "—",
                m.modified or "—",
                m.template or "—",
                app_str or "—",
            ]
            for c, val in enumerate(vals):
                self.metadata_table.setItem(r, c, QTableWidgetItem(val))
        self.metadata_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.metadata_table.verticalHeader().setDefaultSectionSize(34)

    # ------------------------------------------------------------------
    # Tab 5：与招标文件一致，已排除（折叠审计清单）
    # ------------------------------------------------------------------

    def _render_tender_audit_tab(self, report: CheckReport) -> None:
        te = report.tender_exclusion
        if not te.enabled:
            self.tender_audit_summary_lbl.setText(
                "未导入招标基准文件。若需排除投标文件中引用的招标原文与招标附图，请在左侧「招标文件/基准文件」区导入。"
            )
            self.tender_text_collapse.set_title("与招标文件一致，已排除文字片段（0 处）")
            self.tender_img_collapse.set_title("与招标文件一致，已排除图片（0 张）")
            self.tender_text_table.setRowCount(0)
            self.tender_img_table.setRowCount(0)
            return

        t_names = "、".join(td.file_name for td in te.tender_documents)
        self.tender_audit_summary_lbl.setText(
            f"已导入 {len(te.tender_documents)} 份招标基准文件（{t_names}），不计入投标方、不进入两两矩阵。\n"
            f"按片段级与单张图片共排除：文字 {te.excluded_text_segment_count} 处（{te.excluded_text_char_count} 字，"
            f"其中混合段落剔除招标片段后保留非招标部分继续查重 {te.partial_paragraph_count} 段）；"
            f"图片 {te.excluded_image_count} 张。下方明细默认折叠，可点击展开逐条审计核对。"
        )

        self.tender_text_collapse.set_title(
            f"与招标文件一致，已排除文字片段（共 {te.excluded_text_segment_count} 处 / {te.excluded_text_char_count} 字，点击展开审计）"
        )
        self.tender_text_table.clear()
        self.tender_text_table.setRowCount(len(te.excluded_text_items))
        self.tender_text_table.setColumnCount(7)
        self.tender_text_table.setHorizontalHeaderLabels(
            ["投标文件", "投标定位", "排除类型", "对应招标定位", "排除字数", "剩余查重字数", "排除片段摘录"]
        )
        for r, item in enumerate(te.excluded_text_items):
            if item.retained_full_paragraph:
                rem_str = (
                    f"{item.remaining_char_len} 字（覆盖率不足 {item.coverage_ratio * 100:.1f}%，整段保留查重）"
                )
            elif item.is_partial_paragraph:
                rem_str = f"{item.remaining_char_len} 字（保留查重）"
            else:
                rem_str = f"{item.remaining_char_len} 字（整段排除）"
            vals = [
                f"{item.bid_doc_id} ({item.bid_doc_name})",
                item.bid_location,
                item.match_type,
                f"{item.tender_doc_id}({item.tender_doc_name}) · {item.tender_location}",
                str(item.excluded_char_len),
                rem_str,
                _snippet(item.excluded_text, 60),
            ]
            for c, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                if c == 5 and (item.is_partial_paragraph or item.retained_full_paragraph):
                    cell.setForeground(QBrush(QColor("#2F4B7C")))
                self.tender_text_table.setItem(r, c, cell)
        self.tender_text_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tender_text_table.verticalHeader().setDefaultSectionSize(32)

        self.tender_img_collapse.set_title(
            f"与招标文件一致，已排除图片（共 {te.excluded_image_count} 张，点击展开审计）"
        )
        self.tender_img_table.clear()
        self.tender_img_table.setRowCount(len(te.excluded_image_items))
        self.tender_img_table.setColumnCount(6)
        self.tender_img_table.setHorizontalHeaderLabels(
            ["投标文件", "投标定位", "尺寸/格式", "对应招标定位", "匹配方式与相似度", "判定说明"]
        )
        for r, item in enumerate(te.excluded_image_items):
            vals = [
                f"{item.bid_doc_id} ({item.bid_doc_name})",
                item.bid_location,
                f"{item.bid_size} {item.bid_format}",
                f"{item.tender_doc_id}({item.tender_doc_name}) · {item.tender_location}",
                f"{item.match_type} ({item.similarity * 100:.1f}%)",
                item.detail,
            ]
            for c, val in enumerate(vals):
                self.tender_img_table.setItem(r, c, QTableWidgetItem(val))
        self.tender_img_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tender_img_table.verticalHeader().setDefaultSectionSize(32)

    # ------------------------------------------------------------------
    # 报告导出（HTML 含缩略图 + Markdown）
    # ------------------------------------------------------------------

    def export_html_to(self, out_path: str) -> str:
        if self.current_report is None:
            raise RuntimeError("尚未完成查重，无法导出 HTML 报告。")
        html_text = render_html_report(self.current_report)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        return os.path.abspath(out_path)

    def export_markdown_to(self, out_path: str) -> str:
        if self.current_report is None:
            raise RuntimeError("尚未完成查重，无法导出 Markdown 报告。")
        md_text = render_markdown_report(self.current_report)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(md_text)
        return os.path.abspath(out_path)

    def _on_export_html_clicked(self) -> None:
        if self.current_report is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出离线 HTML 查重报告（含图片缩略图）",
            "bid_check_report.html",
            "HTML 报告 (*.html)",
        )
        if not path:
            return
        try:
            saved = self.export_html_to(path)
            self.status_lbl.setText(f"HTML 报告已导出：{saved}")
            if not self._suppress_dialogs:
                QMessageBox.information(self, "导出成功", f"离线 HTML 报告已保存至：\n{saved}")
        except Exception as exc:
            self._show_error_banner(f"导出 HTML 报告失败：{exc}")

    def _on_export_markdown_clicked(self) -> None:
        if self.current_report is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出 Markdown 查重报告",
            "bid_check_report.md",
            "Markdown 报告 (*.md)",
        )
        if not path:
            return
        try:
            saved = self.export_markdown_to(path)
            self.status_lbl.setText(f"Markdown 报告已导出：{saved}")
            if not self._suppress_dialogs:
                QMessageBox.information(self, "导出成功", f"Markdown 报告已保存至：\n{saved}")
        except Exception as exc:
            self._show_error_banner(f"导出 Markdown 报告失败：{exc}")


def launch_gui(argv: Optional[Sequence[str]] = None) -> int:
    """启动 PySide6 中文桌面端主窗口。"""
    app = QApplication.instance()
    created_app = app is None
    if app is None:
        app = QApplication(list(argv) if argv is not None else sys.argv)
    apply_app_font(app)  # type: ignore[arg-type]
    app.setStyleSheet(APP_STYLESHEET)  # type: ignore[union-attr]

    window = MainWindow()
    window.show()
    if created_app:
        return int(app.exec())
    return 0
