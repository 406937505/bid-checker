"""Word (.docx) 与 PDF (.pdf) 文档解析器。

支持：
- 提取段落级正文与位置信息（Word 章节+段落序号 / PDF 页码+段落序号）；
- 跨格式文本行拼接（处理 PDF 中文软换行，保证 Word 转 PDF 后文本一致）；
- 自动识别并排除页眉/页脚/页码；
- 扫描版 PDF 检测（无文字层时显式告警，绝不假装查过）；
- 嵌入图片抽取（含位置、宽高、格式、原始字节，PDF 自动合成透明通道 SMask）；
- 文档痕迹/元数据提取（作者、最后修改人、创建/修改时间、模板、生成软件等）。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import docx
import fitz
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image

from bid_checker.config import CheckConfig
from bid_checker.models import DocumentData, DocumentMetadata, ImageItem, TextBlock
from bid_checker.text_matcher import normalize_text

# Word XML 命名空间
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_V = "urn:schemas-microsoft-com:vml"

# 中文/数字章节标题正则
_HEADING_PATTERNS = [
    re.compile(r"^第[一二三四五六七八九十百零0-9]+[章节篇部分条款]\s*\S{0,35}$"),
    re.compile(r"^[一二三四五六七八九十]+[、.．]\s*\S{1,35}$"),
    re.compile(r"^\d+(?:\.\d+){0,2}\s+[\u4e00-\u9fa5A-Za-z]\S{1,35}$"),
    re.compile(r"^(?:目录|目\s*录|附\s*件\s*\d*.*)$"),
]

_PAGE_NUM_PATTERNS = [
    re.compile(r"^[-—–]?\s*\d+\s*[-—–]?$"),
    re.compile(r"^第\s*\d+\s*页(?:\s*[/／共]\s*共?\s*\d+\s*页?)?$"),
    re.compile(r"^\d+\s*/\s*\d+$"),
    re.compile(r"^Page\s+\d+(?:\s+of\s+\d+)?$", re.IGNORECASE),
]

_CJK_CHAR = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def _is_heading_text(text: str, style_name: str = "") -> bool:
    s = text.strip()
    if not s or len(s) > 45:
        return False
    style_lower = (style_name or "").lower()
    if style_lower.startswith("heading") or style_lower.startswith("标题") or style_lower == "title":
        return True
    if s.endswith(("。", "；", "，", "！", "？")):
        return False
    return any(p.match(s) for p in _HEADING_PATTERNS)


def _is_page_number_line(text: str) -> bool:
    s = text.strip()
    if not s or len(s) > 30:
        return False
    return any(p.match(s) for p in _PAGE_NUM_PATTERNS)


def _format_dt(dt: Optional[datetime]) -> str:
    if dt is None:
        return ""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse_pdf_date(raw: str) -> str:
    """将 PDF 元数据日期 D:20261224153000+08'00' 规范化为 YYYY-MM-DD HH:MM:SS。"""
    if not raw:
        return ""
    s = raw.strip()
    if s.startswith("D:"):
        s = s[2:]
    m = re.match(r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s)
    if not m:
        return raw.strip()
    y = m.group(1)
    mo = m.group(2) or "01"
    d = m.group(3) or "01"
    hh = m.group(4) or "00"
    mm = m.group(5) or "00"
    ss = m.group(6) or "00"
    return f"{y}-{mo}-{d} {hh}:{mm}:{ss}"


def _read_docx_app_properties(file_path: str) -> Dict[str, str]:
    """从 .docx 压缩包的 docProps/app.xml 读取模板名、应用与公司字段。"""
    result = {"template": "", "application": "", "company": ""}
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            if "docProps/app.xml" not in zf.namelist():
                return result
            xml_bytes = zf.read("docProps/app.xml")
        root = ET.fromstring(xml_bytes)
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            val = (elem.text or "").strip()
            if tag == "Template":
                result["template"] = val
            elif tag == "Application":
                result["application"] = val
            elif tag == "Company":
                result["company"] = val
    except Exception:
        pass
    return result


def _inspect_image_bytes(raw_bytes: bytes) -> Tuple[int, int, str]:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            w, h = im.size
            fmt = (im.format or "").upper()
            return w, h, fmt
    except Exception:
        return 0, 0, ""


def _extract_images_from_xml_element(
    elem,
    related_parts: Dict[str, object],
) -> List[bytes]:
    """从 Word XML 节点（段落/单元格）提取所有嵌入图片的原始字节。"""
    blobs: List[bytes] = []
    # DrawingML (<a:blip r:embed="rIdX"/>)
    for blip in elem.findall(f".//{{{_NS_A}}}blip"):
        r_id = blip.get(f"{{{_NS_R}}}embed")
        if r_id and r_id in related_parts:
            part = related_parts[r_id]
            blob = getattr(part, "blob", None)
            if blob:
                blobs.append(blob)
    # 兼容旧版 VML (<v:imagedata r:id="rIdX"/>)
    for img_data in elem.findall(f".//{{{_NS_V}}}imagedata"):
        r_id = img_data.get(f"{{{_NS_R}}}id")
        if r_id and r_id in related_parts:
            part = related_parts[r_id]
            blob = getattr(part, "blob", None)
            if blob:
                blobs.append(blob)
    return blobs


def _join_pdf_lines(lines: List[str]) -> str:
    """将 PDF 同一文本块内的折行重新拼接，消除中文软换行导致的空格差异。"""
    cleaned = [ln.strip() for ln in lines if ln.strip()]
    if not cleaned:
        return ""
    out = cleaned[0]
    for nxt in cleaned[1:]:
        if _CJK_CHAR.search(out[-1]) or _CJK_CHAR.search(nxt[0]):
            out += nxt
        else:
            out += " " + nxt
    return out


def extract_docx(file_path: str, doc_id: str, config: CheckConfig) -> DocumentData:
    """解析 .docx 文件，抽取文本段落、表格文本、嵌入图片与元数据。"""
    file_name = os.path.basename(file_path)
    try:
        doc = docx.Document(file_path)
    except Exception as exc:
        raise ValueError(
            f"无法解析 Word 文件「{file_name}」：文件可能已损坏、受密码保护或不是有效的 .docx 格式（{exc}）"
        ) from exc

    # 元数据
    core = doc.core_properties
    app_props = _read_docx_app_properties(file_path)
    metadata = DocumentMetadata(
        author=(core.author or "").strip(),
        last_modified_by=(core.last_modified_by or "").strip(),
        created=_format_dt(core.created),
        modified=_format_dt(core.modified),
        template=app_props.get("template", ""),
        application=app_props.get("application", ""),
        company=app_props.get("company", ""),
        title=(core.title or "").strip(),
        subject=(core.subject or "").strip(),
        revision=str(core.revision or "").strip(),
    )

    # 统计页眉页脚非空段落数（正文不读取页眉页脚，天然忽略）
    hf_count = 0
    if config.ignore.ignore_headers_footers:
        seen_hf_texts = set()
        for sec in doc.sections:
            for part_obj in (sec.header, sec.footer):
                if part_obj is None:
                    continue
                for p in part_obj.paragraphs:
                    t = p.text.strip()
                    if t and t not in seen_hf_texts:
                        seen_hf_texts.add(t)
                        hf_count += 1

    text_blocks: List[TextBlock] = []
    images: List[ImageItem] = []
    related_parts = doc.part.related_parts

    current_section = "未分章节"
    para_seq = 0
    tbl_seq = 0
    img_seq = 0

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            para_seq += 1
            raw = para.text.strip()
            style_name = para.style.name if para.style else ""

            if raw:
                is_heading = _is_heading_text(raw, style_name)
                if is_heading:
                    current_section = raw
                norm = normalize_text(raw, config.ignore.ignore_company_names)
                location = f"章节「{current_section}」/ 第{para_seq}段"
                text_blocks.append(
                    TextBlock(
                        block_id=f"{doc_id}_T{len(text_blocks) + 1:04d}",
                        doc_id=doc_id,
                        doc_name=file_name,
                        index=para_seq,
                        raw_text=raw,
                        normalized_text=norm,
                        location=location,
                        section=current_section,
                        page=None,
                        is_heading=is_heading,
                        ignored_reason="章节标题" if is_heading else None,
                    )
                )

            # 段落内图片
            for blob in _extract_images_from_xml_element(child, related_parts):
                img_seq += 1
                w, h, fmt = _inspect_image_bytes(blob)
                images.append(
                    ImageItem(
                        image_id=f"{doc_id}_I{img_seq:03d}",
                        doc_id=doc_id,
                        doc_name=file_name,
                        index=img_seq,
                        location=f"章节「{current_section}」/ 第{para_seq}段附图(图{img_seq})",
                        section=current_section,
                        page=None,
                        width=w,
                        height=h,
                        img_format=fmt,
                        sha256=hashlib.sha256(blob).hexdigest(),
                        raw_bytes=blob,
                    )
                )

        elif isinstance(child, CT_Tbl):
            tbl_seq += 1
            table = Table(child, doc)
            seen_cells = set()
            for r_idx, row in enumerate(table.rows, start=1):
                for c_idx, cell in enumerate(row.cells, start=1):
                    # 合并单元格去重
                    tc_id = id(cell._tc)
                    if tc_id in seen_cells:
                        continue
                    seen_cells.add(tc_id)
                    cell_text = "\n".join(p.text.strip() for p in cell.paragraphs if p.text.strip()).strip()
                    if cell_text:
                        para_seq += 1
                        norm = normalize_text(cell_text, config.ignore.ignore_company_names)
                        text_blocks.append(
                            TextBlock(
                                block_id=f"{doc_id}_T{len(text_blocks) + 1:04d}",
                                doc_id=doc_id,
                                doc_name=file_name,
                                index=para_seq,
                                raw_text=cell_text,
                                normalized_text=norm,
                                location=f"章节「{current_section}」/ 表{tbl_seq}({r_idx}行{c_idx}列)",
                                section=current_section,
                                page=None,
                                is_heading=False,
                            )
                        )
                    for blob in _extract_images_from_xml_element(cell._tc, related_parts):
                        img_seq += 1
                        w, h, fmt = _inspect_image_bytes(blob)
                        images.append(
                            ImageItem(
                                image_id=f"{doc_id}_I{img_seq:03d}",
                                doc_id=doc_id,
                                doc_name=file_name,
                                index=img_seq,
                                location=f"章节「{current_section}」/ 表{tbl_seq}({r_idx}行{c_idx}列)附图(图{img_seq})",
                                section=current_section,
                                page=None,
                                width=w,
                                height=h,
                                img_format=fmt,
                                sha256=hashlib.sha256(blob).hexdigest(),
                                raw_bytes=blob,
                            )
                        )

    return DocumentData(
        doc_id=doc_id,
        file_path=os.path.abspath(file_path),
        file_name=file_name,
        file_type="docx",
        page_count=None,
        is_scanned_pdf=False,
        metadata=metadata,
        text_blocks=text_blocks,
        images=images,
        ignored_header_footer_count=hf_count,
    )


def _extract_pdf_image_bytes(pdf_doc: fitz.Document, xref: int, smask: int) -> Tuple[bytes, int, int, str]:
    """抽取 PDF 图像字节；若带透明通道（SMask）则合成白底 RGB PNG，保证与 Word PNG 一致。"""
    if smask and smask > 0:
        try:
            pix_base = fitz.Pixmap(pdf_doc, xref)
            pix_mask = fitz.Pixmap(pdf_doc, smask)
            pix = fitz.Pixmap(pix_base, pix_mask)
            if pix.n - pix.alpha > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            png_bytes = pix.tobytes("png")
            w, h, fmt = _inspect_image_bytes(png_bytes)
            return png_bytes, w, h, fmt or "PNG"
        except Exception:
            pass
    extracted = pdf_doc.extract_image(xref)
    blob = extracted["image"]
    w = int(extracted.get("width", 0))
    h = int(extracted.get("height", 0))
    ext = str(extracted.get("ext", "")).upper()
    if not w or not h:
        w, h, fmt2 = _inspect_image_bytes(blob)
        ext = ext or fmt2
    return blob, w, h, ext


def extract_pdf(file_path: str, doc_id: str, config: CheckConfig) -> DocumentData:
    """解析文字版 PDF 文件，并自动检测扫描版 PDF。"""
    file_name = os.path.basename(file_path)
    try:
        pdf_doc = fitz.open(file_path)
    except Exception as exc:
        raise ValueError(
            f"无法解析 PDF 文件「{file_name}」：文件可能已损坏或不是有效的 PDF 格式（{exc}）"
        ) from exc
    if pdf_doc.needs_pass:
        pdf_doc.close()
        raise ValueError(f"PDF 文件「{file_name}」已加密且需要密码，请先解除密码保护后再导入。")
    page_count = len(pdf_doc)
    if page_count == 0:
        pdf_doc.close()
        raise ValueError(f"PDF 文件「{file_name}」为空文件（0 页），无法参与查重。")

    meta_raw = pdf_doc.metadata or {}
    metadata = DocumentMetadata(
        author=(meta_raw.get("author") or "").strip(),
        last_modified_by="",  # PDF 标准元数据不含独立 last_modified_by
        created=_parse_pdf_date(meta_raw.get("creationDate") or ""),
        modified=_parse_pdf_date(meta_raw.get("modDate") or ""),
        template="",
        application=(meta_raw.get("creator") or "").strip(),
        producer=(meta_raw.get("producer") or "").strip(),
        title=(meta_raw.get("title") or "").strip(),
        subject=(meta_raw.get("subject") or "").strip(),
    )

    # 第一遍：收集各页文本块与顶/底边缘重复页眉页脚候选
    page_raw_blocks: List[List[Tuple[float, float, float, float, str, float]]] = []
    hf_signature_counts: Dict[str, int] = {}
    total_raw_chars = 0

    for page_idx in range(page_count):
        page = pdf_doc[page_idx]
        page_h = float(page.rect.height) or 842.0
        text_dict = page.get_text("dict")
        blocks_on_page: List[Tuple[float, float, float, float, str, float]] = []

        for blk in text_dict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            bbox = blk.get("bbox", (0, 0, 0, 0))
            lines_text: List[str] = []
            max_font_size = 0.0
            for ln in blk.get("lines", []):
                span_texts = []
                for sp in ln.get("spans", []):
                    t = sp.get("text", "")
                    if t:
                        span_texts.append(t)
                        sz = float(sp.get("size", 0.0))
                        if sz > max_font_size:
                            max_font_size = sz
                line_str = "".join(span_texts).strip()
                if line_str:
                    lines_text.append(line_str)
            joined = _join_pdf_lines(lines_text)
            if not joined:
                continue
            total_raw_chars += len(re.sub(r"\s+", "", joined))
            x0, y0, x1, y1 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            blocks_on_page.append((y0, x0, y1, x1, joined, max_font_size))

            # 顶部 9% 或底部 9% 的短文本，统计跨页重复频次以识别页眉页脚
            if len(joined) <= 60 and (y1 <= page_h * 0.095 or y0 >= page_h * 0.905):
                sig = re.sub(r"\d+", "#", joined).strip()
                hf_signature_counts[sig] = hf_signature_counts.get(sig, 0) + 1

        blocks_on_page.sort(key=lambda item: (round(item[0], 1), round(item[1], 1)))
        page_raw_blocks.append(blocks_on_page)

    repeating_hf_sigs = {
        sig for sig, cnt in hf_signature_counts.items() if cnt >= 2
    }

    text_blocks: List[TextBlock] = []
    images: List[ImageItem] = []
    hf_ignored_count = 0
    current_section = ""
    img_seq = 0
    para_seq = 0

    for page_idx in range(page_count):
        page_num = page_idx + 1
        page = pdf_doc[page_idx]
        page_h = float(page.rect.height) or 842.0
        block_on_page_seq = 0

        for y0, x0, y1, x1, joined, max_font_size in page_raw_blocks[page_idx]:
            in_margin = (y1 <= page_h * 0.095) or (y0 >= page_h * 0.905)
            sig = re.sub(r"\d+", "#", joined).strip()
            if config.ignore.ignore_headers_footers and (
                _is_page_number_line(joined) or (in_margin and sig in repeating_hf_sigs)
            ):
                hf_ignored_count += 1
                continue

            is_heading = _is_heading_text(joined) or (
                max_font_size >= 14.5 and len(joined) <= 35 and not joined.endswith(("。", "；", "，"))
            )
            if is_heading:
                current_section = joined

            para_seq += 1
            block_on_page_seq += 1
            norm = normalize_text(joined, config.ignore.ignore_company_names)
            sec_part = f"（{current_section}）" if current_section else ""
            location = f"第{page_num}页{sec_part} / 第{block_on_page_seq}段"
            text_blocks.append(
                TextBlock(
                    block_id=f"{doc_id}_T{len(text_blocks) + 1:04d}",
                    doc_id=doc_id,
                    doc_name=file_name,
                    index=para_seq,
                    raw_text=joined,
                    normalized_text=norm,
                    location=location,
                    section=current_section,
                    page=page_num,
                    is_heading=is_heading,
                    ignored_reason="章节标题" if is_heading else None,
                )
            )

        # 提取当前页图片，按纵坐标排序
        page_imgs = page.get_images(full=True)
        seen_xrefs_on_page = set()
        img_entries = []
        for img_info in page_imgs:
            xref = img_info[0]
            smask = img_info[1]
            if xref in seen_xrefs_on_page:
                continue
            seen_xrefs_on_page.add(xref)
            rects = page.get_image_rects(xref)
            y_pos = float(rects[0].y0) if rects else 0.0
            img_entries.append((y_pos, xref, smask))
        img_entries.sort(key=lambda item: item[0])

        page_img_idx = 0
        for _, xref, smask in img_entries:
            try:
                blob, w, h, ext = _extract_pdf_image_bytes(pdf_doc, xref, smask)
            except Exception:
                continue
            img_seq += 1
            page_img_idx += 1
            images.append(
                ImageItem(
                    image_id=f"{doc_id}_I{img_seq:03d}",
                    doc_id=doc_id,
                    doc_name=file_name,
                    index=img_seq,
                    location=f"第{page_num}页 / 图{page_img_idx}",
                    section=current_section,
                    page=page_num,
                    width=w,
                    height=h,
                    img_format=ext,
                    sha256=hashlib.sha256(blob).hexdigest(),
                    raw_bytes=blob,
                )
            )

    pdf_doc.close()

    # 扫描版 PDF 检测：无有效文字层且存在页面图像
    warnings: List[str] = []
    is_scanned_pdf = False
    if page_count > 0 and (
        total_raw_chars == 0
        or (total_raw_chars < 20 and len(images) >= page_count)
    ):
        is_scanned_pdf = True
        warnings.append(
            f"【扫描版 PDF 告警】{file_name} 未检测到可用文字层（共 {page_count} 页，提取字符数 {total_raw_chars}，含图片 {len(images)} 张）。"
            f"本版本不做整页 OCR，该文件文字查重无法执行（报告中以 N/A 标注，不视为 0% 重复），仅保留图片查重与元数据检查。"
        )

    return DocumentData(
        doc_id=doc_id,
        file_path=os.path.abspath(file_path),
        file_name=file_name,
        file_type="pdf",
        page_count=page_count,
        is_scanned_pdf=is_scanned_pdf,
        warnings=warnings,
        metadata=metadata,
        text_blocks=text_blocks,
        images=images,
        ignored_header_footer_count=hf_ignored_count,
    )


def extract_document(file_path: str, doc_id: str, config: CheckConfig) -> DocumentData:
    """按文件扩展名分发解析 Word (.docx) 或 PDF (.pdf)。"""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"文件不存在: {file_path}")
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".docx":
        return extract_docx(file_path, doc_id, config)
    if ext == ".pdf":
        return extract_pdf(file_path, doc_id, config)
    raise ValueError(f"不支持的文件格式: {ext}（仅支持 .docx 与 .pdf）")
