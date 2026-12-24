"""PySide6 桌面端可复用组件：文件拖拽导入区、折叠审计面板、大图查看器、白名单管理对话框。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bid_checker.models import ImageItem

SUPPORTED_EXTENSIONS = {".docx", ".pdf"}


def pixmap_from_bytes(raw_bytes: bytes) -> QPixmap:
    """将图片原始字节转为 QPixmap（支持 PNG/JPEG 等格式）。"""
    pm = QPixmap()
    if raw_bytes:
        pm.loadFromData(raw_bytes)
    return pm


class ClickableThumbnailLabel(QLabel):
    """可点击放大查看原图的缩略图控件。"""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setAlignment(Qt.AlignCenter)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class FileDropZone(QFrame):
    """支持拖拽与选择按钮的文件导入区（投标文件蓝色主题 / 招标基准暖琥珀主题）。"""

    files_changed = Signal()
    invalid_files_dropped = Signal(list)

    def __init__(
        self,
        role: str,  # "bid" | "tender"
        title: str,
        subtitle: str,
        hint_text: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._role = role
        self._paths: List[str] = []
        self.setAcceptDrops(True)
        self.setObjectName("BidDropCard" if role == "bid" else "TenderDropCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        # 标题行 + 计数徽标
        top_row = QHBoxLayout()
        title_lbl = QLabel(title)
        title_lbl.setObjectName("BidZoneTitle" if role == "bid" else "TenderZoneTitle")
        self._count_lbl = QLabel("0 份")
        self._count_lbl.setStyleSheet(
            "background:#dbeafe;color:#1e40af;border-radius:10px;padding:1px 8px;font-size:11px;font-weight:700;"
            if role == "bid"
            else "background:#fef3c7;color:#92400e;border-radius:10px;padding:1px 8px;font-size:11px;font-weight:700;"
        )
        top_row.addWidget(title_lbl)
        top_row.addStretch(1)
        top_row.addWidget(self._count_lbl)
        layout.addLayout(top_row)

        sub_lbl = QLabel(subtitle)
        sub_lbl.setWordWrap(True)
        sub_lbl.setStyleSheet("color:#64748b;font-size:11px;background:transparent;")
        layout.addWidget(sub_lbl)

        # 拖拽提示框
        hint_lbl = QLabel(hint_text)
        hint_lbl.setAlignment(Qt.AlignCenter)
        hint_lbl.setWordWrap(True)
        hint_lbl.setObjectName("DropHintBid" if role == "bid" else "DropHintTender")
        layout.addWidget(hint_lbl)

        # 文件列表
        self._list_widget = QListWidget()
        self._list_widget.setMinimumHeight(76 if role == "bid" else 48)
        self._list_widget.setMaximumHeight(112 if role == "bid" else 74)
        self._list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        layout.addWidget(self._list_widget)

        # 操作按钮栏
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._add_btn = QPushButton("选择投标文件" if role == "bid" else "选择招标基准")
        if role == "tender":
            self._add_btn.setObjectName("TenderBtn")
        self._add_btn.clicked.connect(self._on_browse_files)

        self._remove_btn = QPushButton("移除选中")
        self._remove_btn.clicked.connect(self._on_remove_selected)

        self._clear_btn = QPushButton("清空")
        self._clear_btn.clicked.connect(self.clear_files)

        btn_row.addWidget(self._add_btn, 2)
        btn_row.addWidget(self._remove_btn, 1)
        btn_row.addWidget(self._clear_btn, 1)
        layout.addLayout(btn_row)

        # 自动模式提示条（仅投标文件导入位显示）
        self._mode_notice: Optional[QLabel] = None
        if role == "bid":
            self._mode_notice = QLabel("请导入 ≥2 份投标文件（系统按份数自动切换对照模式）")
            self._mode_notice.setObjectName("AutoModeNotice")
            self._mode_notice.setWordWrap(True)
            layout.addWidget(self._mode_notice)

    def files(self) -> List[str]:
        return list(self._paths)

    def set_files(self, paths: Sequence[str]) -> None:
        self._paths = []
        self._list_widget.clear()
        self.add_files(paths)

    def add_files(self, paths: Sequence[str]) -> Tuple[int, List[str]]:
        added = 0
        rejected: List[str] = []
        existing = {os.path.abspath(p) for p in self._paths}
        for raw in paths:
            if not raw:
                continue
            ap = os.path.abspath(raw)
            ext = os.path.splitext(ap)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                rejected.append(os.path.basename(ap) or ap)
                continue
            if ap in existing:
                continue
            existing.add(ap)
            self._paths.append(ap)
            added += 1
        self._refresh_list()
        if rejected:
            self.invalid_files_dropped.emit(rejected)
        if added > 0:
            self.files_changed.emit()
        return added, rejected

    def clear_files(self) -> None:
        if not self._paths:
            return
        self._paths.clear()
        self._refresh_list()
        self.files_changed.emit()

    def _on_browse_files(self) -> None:
        caption = (
            "选择参检投标文件（可多选，支持 .docx / .pdf）"
            if self._role == "bid"
            else "选择招标基准文件 / 答疑补遗（可多选，支持 .docx / .pdf）"
        )
        selected, _ = QFileDialog.getOpenFileNames(
            self,
            caption,
            "",
            "标书文档 (*.docx *.pdf);;Word 文档 (*.docx);;PDF 文档 (*.pdf)",
        )
        if selected:
            self.add_files(selected)

    def _on_remove_selected(self) -> None:
        rows = sorted({idx.row() for idx in self._list_widget.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for r in rows:
            if 0 <= r < len(self._paths):
                self._paths.pop(r)
        self._refresh_list()
        self.files_changed.emit()

    def _refresh_list(self) -> None:
        self._list_widget.clear()
        prefix = "D" if self._role == "bid" else "T"
        for idx, p in enumerate(self._paths, start=1):
            fname = os.path.basename(p)
            ext = os.path.splitext(fname)[1].lower().lstrip(".").upper()
            item = QListWidgetItem(f"[{prefix}{idx}] {fname}  ({ext})")
            item.setToolTip(p)
            self._list_widget.addItem(item)
        cnt = len(self._paths)
        self._count_lbl.setText(f"{cnt} 份")
        if self._mode_notice is not None:
            if cnt < 2:
                self._mode_notice.setText("请导入 ≥2 份投标文件（系统按份数自动切换对照模式）")
            elif cnt == 2:
                self._mode_notice.setText("已导入 2 份 → 自动进入「双份左右核对模式」")
            else:
                self._mode_notice.setText(
                    f"已导入 {cnt} 份 → 自动进入「两两相似度矩阵 + 三方共同重复模式」"
                )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        urls = event.mimeData().urls()
        local_paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if local_paths:
            self.add_files(local_paths)
            event.acceptProposedAction()
        else:
            event.ignore()


class CollapsibleSection(QWidget):
    """默认可折叠、点击展开/收起的审计或配置面板。"""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        expanded: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._expanded = expanded

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        self._toggle_btn = QToolButton()
        self._toggle_btn.setObjectName("CollapseToggle")
        self._toggle_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._toggle_btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self._toggle_btn.setText(f"  {title}")
        self._toggle_btn.setCheckable(True)
        self._toggle_btn.setChecked(expanded)
        self._toggle_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._toggle_btn.clicked.connect(self._on_clicked)
        root.addWidget(self._toggle_btn)

        self._content_frame = QFrame()
        self._content_frame.setStyleSheet(
            "QFrame { background:#ffffff; border:1px solid #e2e8f0; border-radius:6px; }"
        )
        self._content_layout = QVBoxLayout(self._content_frame)
        self._content_layout.setContentsMargins(10, 10, 10, 10)
        self._content_layout.setSpacing(8)
        self._content_frame.setVisible(expanded)
        root.addWidget(self._content_frame)

    @property
    def content_layout(self) -> QVBoxLayout:
        return self._content_layout

    def is_expanded(self) -> bool:
        return self._expanded

    def set_title(self, title: str) -> None:
        self._title = title
        self._toggle_btn.setText(f"  {title}")

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self._toggle_btn.setChecked(expanded)
        self._toggle_btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self._content_frame.setVisible(expanded)
        self.toggled.emit(expanded)

    def _on_clicked(self, checked: bool) -> None:
        self.set_expanded(checked)

    def clear_content(self) -> None:
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()


class ImageLightboxDialog(QDialog):
    """点击图片缩略图后弹出的大图查看与 OCR 证书信息详情对话框。"""

    def __init__(
        self,
        image_item: ImageItem,
        ocr_enabled: bool,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"图片大图预览 — {image_item.doc_name} ({image_item.image_id})")
        self.resize(920, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # 元信息头
        info_lbl = QLabel(
            f"<b>来源文件：</b>{image_item.doc_id} ({image_item.doc_name}) ｜ "
            f"<b>定位：</b>{image_item.location} ｜ "
            f"<b>分辨率/格式：</b>{image_item.width}×{image_item.height} {image_item.img_format} ｜ "
            f"<b>pHash：</b>{image_item.phash or '—'}"
        )
        info_lbl.setWordWrap(True)
        info_lbl.setStyleSheet("background:#f8fafc;border:1px solid #dbe2ec;border-radius:6px;padding:8px;")
        root.addWidget(info_lbl)

        # 证书 OCR 关键字段条
        if image_item.cert_numbers:
            cert_parts = [f"<b>证书编号：</b><span style='color:#dc2626;'>{', '.join(image_item.cert_numbers)}</span>"]
            if image_item.cert_company:
                cert_parts.append(f"<b>获证单位：</b>{image_item.cert_company}")
            if image_item.cert_expiry:
                cert_parts.append(f"<b>有效期至：</b>{image_item.cert_expiry}")
            cert_lbl = QLabel(" ｜ ".join(cert_parts))
            cert_lbl.setWordWrap(True)
            cert_lbl.setStyleSheet(
                "background:#fef2f2;border:1px solid #fca5a5;border-radius:6px;padding:8px;color:#7f1d1d;"
            )
            root.addWidget(cert_lbl)
        elif not ocr_enabled:
            no_ocr = QLabel("证书 OCR 状态：OCR 未启用（当前仅完成图像视觉比对）")
            no_ocr.setStyleSheet("background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;padding:6px 8px;color:#92400e;")
            root.addWidget(no_ocr)

        # 大图滚动区
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignCenter)
        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignCenter)
        img_lbl.setStyleSheet("background:#1e293b;padding:12px;")
        pm = pixmap_from_bytes(image_item.raw_bytes)
        if not pm.isNull():
            if pm.width() > 860 or pm.height() > 500:
                pm = pm.scaled(860, 500, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            img_lbl.setPixmap(pm)
        else:
            img_lbl.setText("无法解码图片预览")
            img_lbl.setStyleSheet("color:#ffffff;background:#1e293b;padding:24px;")
        scroll.setWidget(img_lbl)
        root.addWidget(scroll, 4)

        # 完整 OCR 识别文本区（若存在）
        if image_item.ocr_text:
            ocr_title = QLabel(f"OCR 离线识别全文（状态：{image_item.ocr_status or '已识别'}）：")
            ocr_title.setStyleSheet("font-weight:600;font-size:12px;")
            root.addWidget(ocr_title)
            txt_box = QTextEdit()
            txt_box.setReadOnly(True)
            txt_box.setPlainText(image_item.ocr_text)
            txt_box.setMaximumHeight(120)
            root.addWidget(txt_box, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭预览")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)


class WhitelistManagerDialog(QDialog):
    """用户白名单（已忽略段落/图片）查看、恢复与持久化清除对话框。"""

    def __init__(
        self,
        get_ignored_texts,
        get_ignored_images,
        on_restore_text,
        on_restore_image,
        on_clear_all,
        config_path: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("白名单管理（已持久化忽略的段落与图片）")
        self.resize(700, 510)
        self._get_ignored_texts = (
            get_ignored_texts if callable(get_ignored_texts) else (lambda: dict(get_ignored_texts))
        )
        self._get_ignored_images = (
            get_ignored_images if callable(get_ignored_images) else (lambda: dict(get_ignored_images))
        )
        self._on_restore_text = on_restore_text
        self._on_restore_image = on_restore_image
        self._on_clear_all = on_clear_all

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        tip = QLabel(
            "已加入白名单的段落与图片不会计入重复率与重复组，且会自动保存到本机用户目录，重启软件后仍然生效。\n"
            "隐私保护：配置文件仅保存 SHA-256 / pHash 哈希指纹与必要短标识，不保存标书正文或图片原数据。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#475569;font-size:12px;")
        root.addWidget(tip)

        if config_path:
            path_lbl = QLabel(f"配置文件路径：{config_path}")
            path_lbl.setWordWrap(True)
            path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            path_lbl.setStyleSheet(
                "background:#f8fafc;border:1px solid #dbe2ec;border-radius:6px;padding:6px 8px;color:#334155;font-size:11px;"
            )
            root.addWidget(path_lbl)

        root.addWidget(QLabel("<b>已忽略段落（仅存指纹）：</b>"))
        self._text_list = QListWidget()
        root.addWidget(self._text_list, 1)

        t_btn_row = QHBoxLayout()
        restore_t_btn = QPushButton("恢复选中段落")
        restore_t_btn.clicked.connect(self._restore_selected_text)
        t_btn_row.addStretch(1)
        t_btn_row.addWidget(restore_t_btn)
        root.addLayout(t_btn_row)

        root.addWidget(QLabel("<b>已忽略图片（仅存哈希）：</b>"))
        self._img_list = QListWidget()
        root.addWidget(self._img_list, 1)

        i_btn_row = QHBoxLayout()
        restore_i_btn = QPushButton("恢复选中图片")
        restore_i_btn.clicked.connect(self._restore_selected_image)
        i_btn_row.addStretch(1)
        i_btn_row.addWidget(restore_i_btn)
        root.addLayout(i_btn_row)

        bottom = QHBoxLayout()
        self.clear_all_btn = QPushButton("清除全部持久化白名单并重算")
        self.clear_all_btn.setObjectName("DangerGhostBtn")
        self.clear_all_btn.clicked.connect(self._clear_all)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(self.clear_all_btn)
        bottom.addStretch(1)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

        self._reload_lists()

    def _reload_lists(self) -> None:
        self._text_list.clear()
        for key, label in self._get_ignored_texts().items():
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            self._text_list.addItem(it)

        self._img_list.clear()
        for key, label in self._get_ignored_images().items():
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            self._img_list.addItem(it)

    def _restore_selected_text(self) -> None:
        items = self._text_list.selectedItems()
        if not items:
            return
        for it in items:
            key = it.data(Qt.UserRole)
            self._on_restore_text(key)
        self._reload_lists()

    def _restore_selected_image(self) -> None:
        items = self._img_list.selectedItems()
        if not items:
            return
        for it in items:
            key = it.data(Qt.UserRole)
            self._on_restore_image(key)
        self._reload_lists()

    def _clear_all(self) -> None:
        self._on_clear_all()
        self._reload_lists()
