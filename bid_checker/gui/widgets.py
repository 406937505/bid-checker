"""PySide6 桌面端可复用组件：文件拖拽导入区、折叠审计面板、大图查看器、白名单管理对话框。"""

from __future__ import annotations

import os
from typing import List, Optional, Sequence, Tuple

from PySide6.QtCore import QModelIndex, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bid_checker.gui.styles import apply_soft_shadow
from bid_checker.models import ImageItem

SUPPORTED_EXTENSIONS = {".docx", ".pdf"}

_ROLE_TAG = Qt.UserRole + 101
_ROLE_NAME = Qt.UserRole + 102
_ROLE_EXT = Qt.UserRole + 103
_ROLE_IS_TENDER = Qt.UserRole + 104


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


class _ClickableDropHintLabel(QLabel):
    """支持点击直接弹出文件选择对话框的虚线拖放提示区。"""

    clicked = Signal()

    def __init__(self, text: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _FileCardRowDelegate(QStyledItemDelegate):
    """将文件列表项绘制为带序号标签、省略号文件名与格式徽章的卡片行，彻底消除横向滚动条。"""

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # type: ignore[override]
        return QSize(max(120, option.rect.width()), 34)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:  # type: ignore[override]
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = option.rect.adjusted(2, 2, -2, -2)
        is_selected = bool(option.state & QStyle.State_Selected)
        is_hover = bool(option.state & QStyle.State_MouseOver)
        is_tender = bool(index.data(_ROLE_IS_TENDER))

        # 卡片底色与细边框
        if is_selected:
            bg = QColor("#EEF2F7")
            border = QColor("#2F4B7C")
        elif is_hover:
            bg = QColor("#F8FAFC")
            border = QColor("#D1D5DB")
        else:
            bg = QColor("#FFFFFF")
            border = QColor("#E5E7EB")

        path = QPainterPath()
        path.addRoundedRect(rect.x() + 0.5, rect.y() + 0.5, rect.width() - 1, rect.height() - 1, 6, 6)
        painter.fillPath(path, bg)
        painter.setPen(QPen(border, 1))
        painter.drawPath(path)

        tag_text = str(index.data(_ROLE_TAG) or "")
        fname = str(index.data(_ROLE_NAME) or index.data(Qt.DisplayRole) or "")
        ext_text = str(index.data(_ROLE_EXT) or "")

        # 1. 左侧编号小徽章（D1 / T1）
        tag_font = QFont(option.font)
        tag_font.setPointSize(max(8, tag_font.pointSize() - 1))
        tag_font.setBold(True)
        painter.setFont(tag_font)
        tag_fm = QFontMetrics(tag_font)
        tag_w = max(26, tag_fm.horizontalAdvance(tag_text) + 10)
        tag_rect = QRect(rect.left() + 7, rect.top() + (rect.height() - 18) // 2, tag_w, 18)

        tag_bg = QColor("#FFFBEB") if is_tender else QColor("#EEF2F7")
        tag_fg = QColor("#92400E") if is_tender else QColor("#2F4B7C")
        tag_path = QPainterPath()
        tag_path.addRoundedRect(tag_rect, 4, 4)
        painter.fillPath(tag_path, tag_bg)
        painter.setPen(tag_fg)
        painter.drawText(tag_rect, Qt.AlignCenter, tag_text)

        # 2. 右侧格式徽章（DOCX / PDF）
        ext_font = QFont(option.font)
        ext_font.setPointSize(max(8, ext_font.pointSize() - 2))
        ext_font.setBold(True)
        painter.setFont(ext_font)
        ext_fm = QFontMetrics(ext_font)
        ext_w = max(34, ext_fm.horizontalAdvance(ext_text) + 10) if ext_text else 0
        ext_rect = QRect(rect.right() - ext_w - 7, rect.top() + (rect.height() - 18) // 2, ext_w, 18)
        if ext_w > 0:
            ext_path = QPainterPath()
            ext_path.addRoundedRect(ext_rect, 4, 4)
            painter.fillPath(ext_path, QColor("#F3F4F6"))
            painter.setPen(QColor("#6B7280"))
            painter.drawText(ext_rect, Qt.AlignCenter, ext_text)

        # 3. 中间文件名（按剩余宽度省略号截断，杜绝溢出）
        name_font = QFont(option.font)
        name_font.setPointSize(max(9, name_font.pointSize() - 1))
        name_font.setBold(False)
        painter.setFont(name_font)
        name_fm = QFontMetrics(name_font)

        name_left = tag_rect.right() + 7
        name_right = (ext_rect.left() - 7) if ext_w > 0 else (rect.right() - 8)
        avail_w = max(24, name_right - name_left)
        elided_name = name_fm.elidedText(fname, Qt.ElideMiddle, avail_w)
        name_rect = QRect(name_left, rect.top(), avail_w, rect.height())
        painter.setPen(QColor("#111827") if is_selected else QColor("#1F2937"))
        painter.drawText(name_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_name)

        painter.restore()


class FileDropZone(QFrame):
    """支持拖拽与选择按钮的现代卡片式文件导入区（通过色点与小标签区分投标/招标）。"""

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
        apply_soft_shadow(self, blur_radius=12, y_offset=2, alpha=12)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)

        # 标题行：小色点 + 标题 + 角色小标签 + 份数徽章
        top_row = QHBoxLayout()
        top_row.setSpacing(6)

        dot = QLabel()
        dot.setObjectName("BidDot" if role == "bid" else "TenderDot")
        top_row.addWidget(dot)

        title_lbl = QLabel(title)
        title_lbl.setObjectName("BidZoneTitle" if role == "bid" else "TenderZoneTitle")
        top_row.addWidget(title_lbl)

        role_tag = QLabel("必选" if role == "bid" else "排除基准")
        role_tag.setObjectName("ZoneRoleTagBid" if role == "bid" else "ZoneRoleTagTender")
        top_row.addWidget(role_tag)

        top_row.addStretch(1)

        self._count_lbl = QLabel("0 份")
        self._count_lbl.setStyleSheet(
            "background:#EEF2F7;color:#2F4B7C;border:1px solid #D3DEEC;border-radius:10px;"
            "padding:1px 8px;font-size:11px;font-weight:600;"
            if role == "bid"
            else "background:#F3F4F6;color:#4B5563;border:1px solid #E5E7EB;border-radius:10px;"
            "padding:1px 8px;font-size:11px;font-weight:600;"
        )
        top_row.addWidget(self._count_lbl)
        layout.addLayout(top_row)

        sub_lbl = QLabel(subtitle)
        sub_lbl.setWordWrap(True)
        sub_lbl.setStyleSheet("color:#6B7280;font-size:11px;background:transparent;")
        layout.addWidget(sub_lbl)

        # 虚线拖放区（支持 hover 与拖入时主色描边，点击也可选择文件）
        self._hint_lbl = _ClickableDropHintLabel(hint_text)
        self._hint_lbl.setAlignment(Qt.AlignCenter)
        self._hint_lbl.setWordWrap(True)
        self._hint_lbl.setObjectName("DropHintBid" if role == "bid" else "DropHintTender")
        self._hint_lbl.setProperty("dragActive", False)
        self._hint_lbl.clicked.connect(self._on_browse_files)
        layout.addWidget(self._hint_lbl)

        # 卡片行文件列表（严格禁用横向滚动条，长文件名省略号截断）
        self._list_widget = QListWidget()
        self._list_widget.setObjectName("FileCardList")
        self._list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._list_widget.setTextElideMode(Qt.ElideMiddle)
        self._list_widget.setUniformItemSizes(True)
        self._list_widget.setSpacing(2)
        self._list_widget.setMinimumHeight(112 if role == "bid" else 46)
        self._list_widget.setMaximumHeight(132 if role == "bid" else 82)
        self._list_widget.setSelectionMode(QListWidget.ExtendedSelection)
        self._list_widget.setItemDelegate(_FileCardRowDelegate(self._list_widget))
        layout.addWidget(self._list_widget)

        # 操作按钮栏（主选择次级按钮 + 小号移除/清空）
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._add_btn = QPushButton("选择投标文件" if role == "bid" else "选择招标基准")
        self._add_btn.setObjectName("SecondaryAccentBtn" if role == "bid" else "TenderBtn")
        self._add_btn.clicked.connect(self._on_browse_files)

        self._remove_btn = QPushButton("移除")
        self._remove_btn.setObjectName("SubtleSmallBtn")
        self._remove_btn.clicked.connect(self._on_remove_selected)

        self._clear_btn = QPushButton("清空")
        self._clear_btn.setObjectName("SubtleSmallBtn")
        self._clear_btn.clicked.connect(self.clear_files)

        btn_row.addWidget(self._add_btn, 3)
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

        self._sync_button_states()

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

    def _sync_button_states(self) -> None:
        has_files = bool(self._paths)
        self._remove_btn.setEnabled(has_files)
        self._clear_btn.setEnabled(has_files)

    def _refresh_list(self) -> None:
        self._list_widget.clear()
        prefix = "D" if self._role == "bid" else "T"
        is_tender = self._role == "tender"
        for idx, p in enumerate(self._paths, start=1):
            fname = os.path.basename(p)
            ext = os.path.splitext(fname)[1].lower().lstrip(".").upper()
            tag = f"{prefix}{idx}"
            item = QListWidgetItem(f"[{tag}] {fname} ({ext})")
            item.setData(_ROLE_TAG, tag)
            item.setData(_ROLE_NAME, fname)
            item.setData(_ROLE_EXT, ext)
            item.setData(_ROLE_IS_TENDER, is_tender)
            item.setToolTip(p)
            self._list_widget.addItem(item)
        cnt = len(self._paths)
        self._count_lbl.setText(f"{cnt} 份")
        self._sync_button_states()
        if self._mode_notice is not None:
            if cnt < 2:
                self._mode_notice.setText("请导入 ≥2 份投标文件（系统按份数自动切换对照模式）")
            elif cnt == 2:
                self._mode_notice.setText("已导入 2 份 · 自动进入「双份左右核对模式」")
            else:
                self._mode_notice.setText(
                    f"已导入 {cnt} 份 · 自动进入「两两相似度矩阵 + 三方共同重复」"
                )

    def _set_drag_active(self, active: bool) -> None:
        self._hint_lbl.setProperty("dragActive", active)
        self._hint_lbl.style().unpolish(self._hint_lbl)
        self._hint_lbl.style().polish(self._hint_lbl)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # type: ignore[override]
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        self._set_drag_active(False)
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
        root.setSpacing(6)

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
            "QFrame { background:#FFFFFF; border:1px solid #E5E7EB; border-radius:8px; }"
        )
        self._content_layout = QVBoxLayout(self._content_frame)
        self._content_layout.setContentsMargins(14, 12, 14, 12)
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
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # 元信息头
        info_lbl = QLabel(
            f"<b>来源文件：</b>{image_item.doc_id} ({image_item.doc_name}) ｜ "
            f"<b>定位：</b>{image_item.location} ｜ "
            f"<b>分辨率/格式：</b>{image_item.width}×{image_item.height} {image_item.img_format} ｜ "
            f"<b>pHash：</b>{image_item.phash or '—'}"
        )
        info_lbl.setWordWrap(True)
        info_lbl.setStyleSheet(
            "background:#FFFFFF;border:1px solid #E5E7EB;border-radius:8px;padding:10px 12px;color:#374151;"
        )
        root.addWidget(info_lbl)

        # 证书 OCR 关键字段条
        if image_item.cert_numbers:
            cert_parts = [
                f"<b>证书编号：</b><span style='color:#B91C1C;'>{', '.join(image_item.cert_numbers)}</span>"
            ]
            if image_item.cert_company:
                cert_parts.append(f"<b>获证单位：</b>{image_item.cert_company}")
            if image_item.cert_expiry:
                cert_parts.append(f"<b>有效期至：</b>{image_item.cert_expiry}")
            cert_lbl = QLabel(" ｜ ".join(cert_parts))
            cert_lbl.setWordWrap(True)
            cert_lbl.setStyleSheet(
                "background:#FEF2F2;border:1px solid #FECACA;border-left:3px solid #DC2626;"
                "border-radius:8px;padding:9px 12px;color:#991B1B;"
            )
            root.addWidget(cert_lbl)
        elif not ocr_enabled:
            no_ocr = QLabel("证书 OCR 状态：OCR 未启用（当前仅完成图像视觉比对）")
            no_ocr.setStyleSheet(
                "background:#FFFBEB;border:1px solid #FDE68A;border-left:3px solid #D97706;"
                "border-radius:8px;padding:8px 12px;color:#92400E;"
            )
            root.addWidget(no_ocr)

        # 大图滚动区
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignCenter)
        scroll.setStyleSheet("QScrollArea { background:#F3F4F6; border:1px solid #E5E7EB; border-radius:8px; }")
        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignCenter)
        img_lbl.setStyleSheet("background:#F3F4F6;padding:16px;")
        pm = pixmap_from_bytes(image_item.raw_bytes)
        if not pm.isNull():
            if pm.width() > 860 or pm.height() > 500:
                pm = pm.scaled(860, 500, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            img_lbl.setPixmap(pm)
        else:
            img_lbl.setText("无法解码图片预览")
            img_lbl.setStyleSheet("color:#6B7280;background:#F3F4F6;padding:24px;")
        scroll.setWidget(img_lbl)
        root.addWidget(scroll, 4)

        # 完整 OCR 识别文本区（若存在）
        if image_item.ocr_text:
            ocr_title = QLabel(f"OCR 离线识别全文（状态：{image_item.ocr_status or '已识别'}）：")
            ocr_title.setStyleSheet("font-weight:600;font-size:12px;color:#111827;background:transparent;")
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
        self.resize(700, 520)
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
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        tip = QLabel(
            "已加入白名单的段落与图片不会计入重复率与重复组，且会自动保存到本机用户目录，重启软件后仍然生效。\n"
            "隐私保护：配置文件仅保存 SHA-256 / pHash 哈希指纹与必要短标识，不保存标书正文或图片原数据。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#4B5563;font-size:12px;background:transparent;")
        root.addWidget(tip)

        if config_path:
            path_lbl = QLabel(f"配置文件路径：{config_path}")
            path_lbl.setWordWrap(True)
            path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            path_lbl.setStyleSheet(
                "background:#FFFFFF;border:1px solid #E5E7EB;border-radius:7px;"
                "padding:7px 10px;color:#374151;font-size:11px;"
            )
            root.addWidget(path_lbl)

        t_hdr = QLabel("已忽略段落（仅存指纹）")
        t_hdr.setStyleSheet("font-weight:600;font-size:12px;color:#111827;background:transparent;")
        root.addWidget(t_hdr)
        self._text_list = QListWidget()
        self._text_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._text_list.setTextElideMode(Qt.ElideMiddle)
        root.addWidget(self._text_list, 1)

        t_btn_row = QHBoxLayout()
        restore_t_btn = QPushButton("恢复选中段落")
        restore_t_btn.setObjectName("SubtleSmallBtn")
        restore_t_btn.clicked.connect(self._restore_selected_text)
        t_btn_row.addStretch(1)
        t_btn_row.addWidget(restore_t_btn)
        root.addLayout(t_btn_row)

        i_hdr = QLabel("已忽略图片（仅存哈希）")
        i_hdr.setStyleSheet("font-weight:600;font-size:12px;color:#111827;background:transparent;")
        root.addWidget(i_hdr)
        self._img_list = QListWidget()
        self._img_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._img_list.setTextElideMode(Qt.ElideMiddle)
        root.addWidget(self._img_list, 1)

        i_btn_row = QHBoxLayout()
        restore_i_btn = QPushButton("恢复选中图片")
        restore_i_btn.setObjectName("SubtleSmallBtn")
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
            it.setToolTip(label)
            self._text_list.addItem(it)

        self._img_list.clear()
        for key, label in self._get_ignored_images().items():
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setToolTip(label)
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
