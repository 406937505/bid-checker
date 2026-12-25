"""查重报告渲染器（Markdown 原型报告 + 离线自包含 HTML 报告（含图片缩略图）+ JSON 结构化导出）。"""

from __future__ import annotations

import base64
import html as html_lib
import io
import json
from typing import Any, Dict, List, Optional

from PIL import Image

from bid_checker._version import __version__
from bid_checker.models import CheckReport, DocumentData, ImageItem
from bid_checker.text_matcher import highlight_common_spans


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/A（扫描件）"
    return f"{val * 100:.1f}%"


def _fmt_full_pct(val: Optional[float]) -> str:
    if val is None:
        return "N/A（扫描件/空文本）"
    return f"{val * 100:.1f}%"


def _snippet(text: str, max_len: int = 90) -> str:
    s = " ".join(text.split())
    if len(s) <= max_len:
        return s
    return s[:max_len] + "…"


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown_report(report: CheckReport) -> str:
    """将 CheckReport 渲染为完整、分项清晰的 Markdown 查重报告。"""
    lines: List[str] = []
    doc_by_id: Dict[str, DocumentData] = {d.doc_id: d for d in report.documents}
    mode_label = "双份核对模式（2 份）" if report.mode == "pair" else f"多份联查模式（{len(report.documents)} 份）"

    lines.append("# 宁波联通标书本地离线查重系统")
    lines.append("")
    lines.append("> 离线查重分析报告 · 纯本地离线 · Word/PDF 跨格式查重")
    lines.append("")
    lines.append(f"- **软件版本**：v{__version__}")
    lines.append(f"- **生成时间**：{report.generated_at}")
    lines.append(f"- **运行模式**：{mode_label}（按导入文件数自动切换）")
    te = report.tender_exclusion
    if te.enabled:
        t_names = "、".join(td.file_name for td in te.tender_documents)
        lines.append(
            f"- **招标基准文件**：已导入 {len(te.tender_documents)} 份（{t_names}）"
            f"——独立作为排除基准，不算投标方、不进入两两矩阵"
        )
    else:
        lines.append("- **招标基准文件**：未导入")
    lines.append(f"- **证书 OCR 状态**：{'已启用' if report.ocr_enabled else '未启用'} — {report.ocr_status_message}")
    lines.append("")

    # 告警区块（扫描版 PDF / OCR 未启用等）
    if report.warnings:
        lines.append("## 风险提示与运行说明")
        lines.append("")
        for w in report.warnings:
            lines.append(f"> {w}")
            lines.append("")

    # 1. 核心分项指标概览（文字、图片、三方共同重复严格分开算，不混成单一总分）
    valid_rates = [ps.text_dup_rate for ps in report.pairwise_summaries if ps.text_dup_rate is not None]
    max_text_rate = max(valid_rates) if valid_rates else None
    valid_full_sims = [
        ps.full_text_similarity for ps in report.pairwise_summaries if ps.full_text_similarity is not None
    ]
    max_full_sim = max(valid_full_sims) if valid_full_sims else None
    lines.append("## 一、分项查重概览（全文一致性、剔除招标后文字重复率、图片、共同重复分开计分）")
    lines.append("")
    lines.append("| 指标项 | 数值 | 说明 |")
    lines.append("| --- | --- | --- |")
    lines.append(f"| 参检标书份数 | {len(report.documents)} 份 | 支持 .docx 与文字版 .pdf 跨格式比对 |")
    full_sim_val_str = _fmt_full_pct(max_full_sim)
    if max_full_sim is not None and max_full_sim >= 0.95:
        full_sim_val_str = f"**{full_sim_val_str}（⚠ 两份文件几乎完全相同）**"
    lines.append(
        f"| 最高两两全文一致性（含招标原文） | {full_sim_val_str} | "
        f"包含招标原文，不受招标排除与用户白名单影响（字符 5-gram 多重集 Dice；≥95% 触发高度雷同警告） |"
    )
    lines.append(
        f"| 最高两两文字重复率（剔除招标原文后） | {_fmt_pct(max_text_rate)} | 仅统计有效正文段落，已排除目录/页眉页脚/招标原文 |"
    )
    lines.append(
        f"| 文本重复组数（跨 >=2 份） | {len(report.all_text_groups)} 组 | 含完全重复与改字/删句/调序近似重复 |"
    )
    lines.append(
        f"| 图片重复组数（跨 >=2 份） | {len(report.all_image_groups)} 组 | 含完全一致、缩放压缩转格式、裁剪局部复用 |"
    )
    if len(report.documents) >= 3:
        lines.append(
            f"| **三方及以上共同重复文字段数** | **{len(report.common_text_groups)} 组** | 同一段落（含近似改写）同时出现在 >=3 份标书中 |"
        )
        lines.append(
            f"| **三方及以上共同重复图片组数** | **{len(report.common_image_groups)} 组** | 同一图片（含缩放/压缩/转格式）同时出现在 >=3 份标书中 |"
        )
    lines.append(
        f"| 文档痕迹雷同线索 | {len(report.metadata_findings)} 项 | 作者、最后修改人、模板、创建时间接近度 |"
    )
    if te.enabled:
        lines.append(
            f"| 招标基准文件数（不入矩阵） | {len(te.tender_documents)} 份 | 独立排除基准（含答疑/补遗），不计入投标方与重复率 |"
        )
        lines.append(
            f"| 与招标文件一致已排除（可展开审计） | 文字 {te.excluded_text_segment_count} 处（{te.excluded_text_char_count} 字）/ 图片 {te.excluded_image_count} 张 | "
            f"整段排除 {te.full_excluded_paragraph_count} 段，混合段保留 {te.partial_paragraph_count} 段"
            + (
                f"，低覆盖整段保留 {te.retained_low_coverage_paragraph_count} 段"
                if te.retained_low_coverage_paragraph_count > 0
                else ""
            )
            + " |"
        )
    lines.append("")

    # 2. 参检文件清单
    lines.append("## 二、参检文件清单")
    lines.append("")
    lines.append(
        "| 编号 | 文件名 | 格式 | 页数 | 全文段落数 | 参与查重段落数 | 招标已排除段落数 | 有效正文字数 | 有效图片/忽略图片 | 文字层状态 |"
    )
    lines.append("| --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |")
    for d in report.documents:
        pages_str = str(d.page_count) if d.page_count is not None else "Word(流式)"
        ignored_imgs = len(d.images) - len(d.active_images)
        layer_status = "**扫描版 PDF（文字无法查）**" if d.is_scanned_pdf else "正常"
        lines.append(
            f"| {d.doc_id} | {_escape_md(d.file_name)} | .{d.file_type} | {pages_str} | "
            f"{d.total_paragraph_count} 段 | {d.active_paragraph_count} 段 | {d.tender_excluded_paragraph_count} 段 | "
            f"{d.active_char_count} 字 | {len(d.active_images)} 张 / 忽略 {ignored_imgs} 张 | {layer_status} |"
        )
    lines.append("")
    lines.append(
        "> **段落计数口径说明**：全文段落数 = 抽取的正文段落总数（不含章节标题与页眉页脚，含目录/短文本/招标排除/白名单等被忽略段）；"
        "参与查重段落数 = 实际参与两两文字查重及重复率分母的有效段落数；"
        "招标已排除段落数 = 因与招标基准一致而被整段排除的段落数（混合段落保留查重及覆盖率不足 70% 整段保留查重均不计入）。"
    )
    lines.append("")

    if te.enabled:
        lines.append("### 招标基准文件（独立基准，不参与投标方两两比对）")
        lines.append("")
        lines.append("| 基准编号 | 文件名 | 格式 | 页数 | 索引段落数 | 索引图片数 | 角色说明 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for td in te.tender_documents:
            pages_str = str(td.page_count) if td.page_count is not None else "Word(流式)"
            idx_blocks = sum(1 for b in td.text_blocks if not b.is_ignored and not b.is_heading)
            role_note = "扫描件（仅图片基准）" if td.is_scanned_pdf else "排除基准（不入矩阵）"
            lines.append(
                f"| {td.doc_id} | {_escape_md(td.file_name)} | .{td.file_type} | {pages_str} | "
                f"{idx_blocks} 段 | {len(td.active_images)} 张 | {role_note} |"
            )
        lines.append("")

    # 3. 两两相似度矩阵（剔除招标后文字重复率、全文一致性、图片重复组数 严格分开列三张表）
    lines.append("## 三、两两相似度矩阵")
    lines.append("")
    lines.append("### 3.1 两两文字重复率矩阵（剔除招标原文后，对称加权正文重合率）")
    lines.append("")
    header_cells = ["文件"] + [f"{d.doc_id} ({_escape_md(d.file_name)})" for d in report.documents]
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(["---"] * len(header_cells)) + " |")
    for da in report.documents:
        row = [f"**{da.doc_id}** ({_escape_md(da.file_name)})"]
        for db in report.documents:
            if da.doc_id == db.doc_id:
                row.append("—" if not da.is_scanned_pdf else "N/A")
            else:
                row.append(_fmt_pct(report.text_matrix.get((da.doc_id, db.doc_id))))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append("### 3.2 两两全文一致性矩阵（含招标原文，不受招标排除与白名单影响）")
    lines.append("")
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(["---"] * len(header_cells)) + " |")
    for da in report.documents:
        row = [f"**{da.doc_id}** ({_escape_md(da.file_name)})"]
        for db in report.documents:
            if da.doc_id == db.doc_id:
                row.append("—" if report.full_text_matrix.get((da.doc_id, da.doc_id)) is not None else "N/A")
            else:
                f_val = report.full_text_matrix.get((da.doc_id, db.doc_id))
                if f_val is not None and f_val >= 0.95:
                    row.append(f"**{f_val * 100:.1f}%（⚠几乎完全相同）**")
                else:
                    row.append(_fmt_full_pct(f_val))
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    lines.append("### 3.3 两两图片重复组数矩阵（按重复图片组计数）")
    lines.append("")
    lines.append("| " + " | ".join(header_cells) + " |")
    lines.append("| " + " | ".join(["---"] * len(header_cells)) + " |")
    for da in report.documents:
        row = [f"**{da.doc_id}** ({_escape_md(da.file_name)})"]
        for db in report.documents:
            if da.doc_id == db.doc_id:
                row.append("—")
            else:
                cnt = report.image_pair_matrix.get((da.doc_id, db.doc_id), 0)
                row.append(f"{cnt} 组")
        lines.append("| " + " | ".join(row) + " |")
    lines.append("")

    # 4. 三方（多方）共同重复清单
    if len(report.documents) >= 3:
        lines.append("## 四、三方（多方）共同重复清单")
        lines.append("")
        lines.append("### 4.1 三方及以上共同重复文字段落")
        lines.append("")
        if not report.common_text_groups:
            lines.append("未检出三方及以上共同重复的正文段落。")
            lines.append("")
        else:
            for g in report.common_text_groups:
                involved_names = "、".join(f"{did}({doc_by_id[did].file_name})" for did in g.doc_ids)
                lines.append(
                    f"#### [{g.group_id}] {g.match_type}｜涉及 {len(g.doc_ids)} 份：{involved_names}｜"
                    f"平均相似度 {g.avg_similarity * 100:.1f}%"
                )
                lines.append("")
                lines.append("| 文件 | 定位（章节/页码） | 字数 | 段落内容摘录 |")
                lines.append("| --- | --- | --- | --- |")
                for blk in g.blocks:
                    prefix = (
                        f"[已剔除招标片段{blk.tender_excluded_chars}字，仅比对剩余部分] "
                        if blk.tender_excluded_chars > 0
                        else ""
                    )
                    lines.append(
                        f"| {blk.doc_id} ({_escape_md(blk.doc_name)}) | {_escape_md(blk.location)} | "
                        f"{blk.char_len} | {_escape_md(prefix + _snippet(blk.check_raw_text, 110))} |"
                    )
                lines.append("")

        lines.append("### 4.2 三方及以上共同重复图片组")
        lines.append("")
        if not report.common_image_groups:
            lines.append("未检出三方及以上共同重复的图片组。")
            lines.append("")
        else:
            for g in report.common_image_groups:
                involved_names = "、".join(f"{did}({doc_by_id[did].file_name})" for did in g.doc_ids)
                lines.append(
                    f"#### [{g.group_id}] 【{g.risk_level}】{' / '.join(g.match_types)}｜涉及 {len(g.doc_ids)} 份：{involved_names}｜"
                    f"相似度 {g.min_similarity * 100:.1f}%~{g.max_similarity * 100:.1f}%"
                )
                lines.append("")
                lines.append(f"- **风险说明**：{g.risk_reason}")
                if g.matched_cert_numbers:
                    lines.append(f"- **命中证书编号（高风险）**：`{', '.join(g.matched_cert_numbers)}`")
                else:
                    lines.append(f"- **证书编号 OCR**：{'未检出编号' if report.ocr_enabled else 'OCR 未启用（仅视觉比对）'}")
                lines.append("")
                lines.append("| 图片ID | 来源文件 | 定位（章节/页码） | 分辨率/格式 | 识别证书编号 | SHA-256(前12位) | pHash |")
                lines.append("| --- | --- | --- | --- | --- | --- | --- |")
                for im in g.images:
                    cert_col = ", ".join(im.cert_numbers) if im.cert_numbers else ("—" if report.ocr_enabled else "OCR未启用")
                    lines.append(
                        f"| {im.image_id} | {im.doc_id} ({_escape_md(im.doc_name)}) | {_escape_md(im.location)} | "
                        f"{im.width}x{im.height} {im.img_format} | `{_escape_md(cert_col)}` | `{im.sha256[:12]}` | `{im.phash}` |"
                    )
                lines.append("")

    # 5. 全部图片重复组详情（含两方裁剪/缩放复用与并排核验信息）
    sec_num = "五" if len(report.documents) >= 3 else "四"
    lines.append(f"## {sec_num}、全部图片重复组清单（含缩放/压缩/转格式/裁剪）")
    lines.append("")
    if not report.all_image_groups:
        lines.append("未检出重复图片组。")
        lines.append("")
    else:
        for g in report.all_image_groups:
            involved = "、".join(f"{did}({doc_by_id[did].file_name})" for did in g.doc_ids)
            lines.append(
                f"### [{g.group_id}] 【{g.risk_level}】{' / '.join(g.match_types)}｜涉及 {len(g.doc_ids)} 份：{involved}"
            )
            lines.append("")
            lines.append(
                f"- **相似度区间**：{g.min_similarity * 100:.1f}% ~ {g.max_similarity * 100:.1f}%（均值 {g.avg_similarity * 100:.1f}%）"
            )
            lines.append(f"- **风险判定**：{g.risk_reason}")
            if g.matched_cert_numbers:
                lines.append(f"- **证书编号一致**：`{', '.join(g.matched_cert_numbers)}`")
            elif not report.ocr_enabled:
                lines.append("- **证书编号识别**：OCR 未启用（仅完成图像视觉比对）")
            lines.append("")
            lines.append("| 图片ID | 来源文件 | 定位 | 尺寸/格式 | 识别证书编号 | SHA-256(前12位) | pHash |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for im in g.images:
                cert_col = ", ".join(im.cert_numbers) if im.cert_numbers else ("—" if report.ocr_enabled else "OCR未启用")
                lines.append(
                    f"| {im.image_id} | {im.doc_id} ({_escape_md(im.doc_name)}) | {_escape_md(im.location)} | "
                    f"{im.width}x{im.height} {im.img_format} | `{_escape_md(cert_col)}` | `{im.sha256[:12]}` | `{im.phash}` |"
                )
            lines.append("")
            lines.append("**组内两两比对明细**：")
            lines.append("")
            for pm in g.pair_matches:
                lines.append(
                    f"- `{pm.image_a.image_id}`（{pm.image_a.doc_name} · {pm.image_a.location}） ↔ "
                    f"`{pm.image_b.image_id}`（{pm.image_b.doc_name} · {pm.image_b.location}）："
                    f"相似度 **{pm.similarity * 100:.1f}%** — {pm.detail}"
                )
            lines.append("")

    # 6. 两两明细对照（逐对展开，便于双份对照或从矩阵钻取）
    sec_num = "六" if len(report.documents) >= 3 else "五"
    lines.append(f"## {sec_num}、两两详细对照清单")
    lines.append("")
    for ps in report.pairwise_summaries:
        lines.append(
            f"### {ps.doc_a_id} ({ps.doc_a_name}) ↔ {ps.doc_b_id} ({ps.doc_b_name})"
        )
        lines.append("")
        full_warn_tag = (
            " **（⚠ 两份文件几乎完全相同）**"
            if ps.full_text_similarity is not None and ps.full_text_similarity >= 0.95
            else ""
        )
        lines.append(
            f"- **全文一致性（含招标原文）**：{_fmt_full_pct(ps.full_text_similarity)}{full_warn_tag}"
        )
        lines.append(
            f"- **文字重复率（剔除招标原文后）**：{_fmt_pct(ps.text_dup_rate)}（{ps.doc_a_id} 被覆盖 {_fmt_pct(ps.text_coverage_a_in_b)}，"
            f"{ps.doc_b_id} 被覆盖 {_fmt_pct(ps.text_coverage_b_in_a)}；完全重复 {ps.exact_text_matches} 对，近似重复 {ps.near_text_matches} 对）"
        )
        lines.append(
            f"- **图片重复**：{ps.image_match_groups} 组（共 {ps.image_match_pairs} 对命中）"
        )
        if ps.note:
            lines.append(f"- **说明**：{ps.note}")
        lines.append("")

        if ps.text_matches:
            lines.append("| 类型 | 相似度 | A 定位 | B 定位 | 判定依据 | 文本对照摘录 |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
            for tm in ps.text_matches:
                t_label = "完全重复" if tm.match_type == "exact" else "近似重复"
                note_a = (
                    f"[混合段剔除招标{tm.block_a.tender_excluded_chars}字后] "
                    if tm.block_a.tender_excluded_chars > 0
                    else ""
                )
                note_b = (
                    f"[混合段剔除招标{tm.block_b.tender_excluded_chars}字后] "
                    if tm.block_b.tender_excluded_chars > 0
                    else ""
                )
                if tm.match_type == "near":
                    excerpt = (
                        f"A: {note_a}{_snippet(tm.block_a.check_raw_text, 48)}<br>"
                        f"B: {note_b}{_snippet(tm.block_b.check_raw_text, 48)}"
                    )
                else:
                    excerpt = f"{note_a}{_snippet(tm.block_a.check_raw_text, 90)}"
                lines.append(
                    f"| {t_label} | {tm.similarity * 100:.1f}% | {_escape_md(tm.block_a.location)} | "
                    f"{_escape_md(tm.block_b.location)} | {_escape_md(tm.detail)} | {_escape_md(excerpt)} |"
                )
            lines.append("")
        elif not ps.note:
            lines.append("（该文档对未检出重复正文段落）")
            lines.append("")

    # 7. 与招标文件一致，已排除清单（默认折叠，可展开审计）
    next_sec_idx = 7 if len(report.documents) >= 3 else 6
    _CN_NUMS = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]

    def _cn_sec(idx: int) -> str:
        return _CN_NUMS[idx] if 0 <= idx < len(_CN_NUMS) else str(idx)

    if te.enabled:
        lines.append(f"## {_cn_sec(next_sec_idx)}、与招标文件一致，已排除清单（默认折叠，可展开审计）")
        next_sec_idx += 1
        lines.append("")
        lines.append(
            "以下内容因与导入的招标基准文件一致，已按**片段级（句子/字符片段）与单张图片**排除，"
            "不标为重复、不计入重复率；混合段落中不属于招标文件的剩余部分已保留参与投标方间查重。"
        )
        lines.append("")
        lines.append(
            f"- **排除汇总统计**：文字片段 **{te.excluded_text_segment_count} 处**（合计 **{te.excluded_text_char_count} 字**，"
            f"其中混合段落剔除片段后仍保留非招标部分查重 **{te.partial_paragraph_count} 段**）；"
            f"图片 **{te.excluded_image_count} 张**。"
        )
        lines.append("")

        # 按投标文件分项统计
        lines.append("| 来源投标文件 | 排除文字片段数 | 排除文字字数 | 混合段落保留查重数 | 排除图片数 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for d in report.documents:
            d_txts = [x for x in te.excluded_text_items if x.bid_doc_id == d.doc_id]
            d_imgs = [x for x in te.excluded_image_items if x.bid_doc_id == d.doc_id]
            d_partial = len({x.bid_block_id for x in d_txts if x.is_partial_paragraph})
            lines.append(
                f"| {d.doc_id} ({_escape_md(d.file_name)}) | {len(d_txts)} 处 | "
                f"{sum(x.excluded_char_len for x in d_txts)} 字 | {d_partial} 段 | {len(d_imgs)} 张 |"
            )
        lines.append("")

        # 默认折叠：文字片段明细
        lines.append("<details>")
        lines.append(
            f"<summary>展开审计：与招标文件一致已排除的文字片段明细（共 {te.excluded_text_segment_count} 处，合计 {te.excluded_text_char_count} 字）</summary>"
        )
        lines.append("")
        if not te.excluded_text_items:
            lines.append("本次查重未发现与招标基准文件一致的文字片段。")
            lines.append("")
        else:
            lines.append(
                "| 来源投标文件 | 投标文件定位 | 排除类型 | 对应招标基准与定位 | 排除字数 | 段落剩余查重字数 | 排除文字片段摘录 |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for item in te.excluded_text_items:
                if item.retained_full_paragraph:
                    rem_note = (
                        f"**{item.remaining_char_len} 字（覆盖率不足 {item.coverage_ratio * 100:.1f}%，整段保留查重）**"
                    )
                elif item.is_partial_paragraph:
                    rem_note = f"**{item.remaining_char_len} 字（保留查重）**"
                else:
                    rem_note = f"{item.remaining_char_len} 字（整段已排除）"
                lines.append(
                    f"| {item.bid_doc_id} ({_escape_md(item.bid_doc_name)}) | {_escape_md(item.bid_location)} | "
                    f"{_escape_md(item.match_type)} | {item.tender_doc_id}({_escape_md(item.tender_doc_name)}) · {_escape_md(item.tender_location)} | "
                    f"{item.excluded_char_len} | {rem_note} | {_escape_md(_snippet(item.excluded_text, 95))} |"
                )
            lines.append("")
        lines.append("</details>")
        lines.append("")

        # 默认折叠：图片明细
        lines.append("<details>")
        lines.append(
            f"<summary>展开审计：与招标文件一致已排除的图片明细（共 {te.excluded_image_count} 张）</summary>"
        )
        lines.append("")
        if not te.excluded_image_items:
            lines.append("本次查重未发现与招标基准文件一致的图片。")
            lines.append("")
        else:
            lines.append(
                "| 来源投标文件 | 投标文件定位 | 图片ID/尺寸格式 | 对应招标基准与定位 | 匹配方式 | 相似度 | 判定说明 |"
            )
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for item in te.excluded_image_items:
                lines.append(
                    f"| {item.bid_doc_id} ({_escape_md(item.bid_doc_name)}) | {_escape_md(item.bid_location)} | "
                    f"{item.bid_image_id} ({item.bid_size} {item.bid_format}) | "
                    f"{item.tender_doc_id}({_escape_md(item.tender_doc_name)}) · {_escape_md(item.tender_location)} | "
                    f"{_escape_md(item.match_type)} | {item.similarity * 100:.1f}% | {_escape_md(item.detail)} |"
                )
            lines.append("")
        lines.append("</details>")
        lines.append("")

    # 文档痕迹对比
    lines.append(f"## {_cn_sec(next_sec_idx)}、文档痕迹（元数据）对比")
    next_sec_idx += 1
    lines.append("")
    lines.append("| 文件 | 作者 | 最后修改人 | 创建时间 | 修改时间 | 模板 | 生成软件/Producer |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for d in report.documents:
        m = d.metadata
        app_str = " / ".join(x for x in (m.application, m.producer) if x)
        lines.append(
            f"| {d.doc_id} ({_escape_md(d.file_name)}) | {_escape_md(m.author or '—')} | "
            f"{_escape_md(m.last_modified_by or '—')} | {m.created or '—'} | {m.modified or '—'} | "
            f"{_escape_md(m.template or '—')} | {_escape_md(app_str or '—')} |"
        )
    lines.append("")

    if report.metadata_findings:
        lines.append("**检出的文档痕迹雷同线索**：")
        lines.append("")
        for f in report.metadata_findings:
            lines.append(
                f"- **【{f.risk_level}】{f.field_name}**：`{f.value}` — 涉及 {', '.join(f.doc_names)}（{f.detail}）"
            )
        lines.append("")
    else:
        lines.append("未检出明显的文档元数据雷同线索。")
        lines.append("")

    # 忽略规则与过滤统计
    lines.append(f"## {_cn_sec(next_sec_idx)}、忽略规则与过滤统计说明")
    lines.append("")
    ig = report.ignore_summary
    lines.append(f"- 目录自动忽略：{'开启' if ig.get('ignore_toc') else '关闭'}")
    lines.append(f"- 页眉/页脚/页码自动忽略：{'开启' if ig.get('ignore_headers_footers') else '关闭'}")
    t_base_files = ig.get("tender_baseline_files") or []
    lines.append(
        f"- 招标基准文件排除：{', '.join(t_base_files) if t_base_files else '未导入'}"
        + (
            f"（已排除文字 {ig.get('tender_excluded_text_segments', 0)} 处/{ig.get('tender_excluded_text_chars', 0)} 字，"
            f"图片 {ig.get('tender_excluded_images', 0)} 张）"
            if t_base_files
            else ""
        )
    )
    lines.append(f"- 已配置忽略招标原文/固定条款文本条数（--tender-file）：{ig.get('tender_texts_configured', 0)} 条")
    comps = ig.get("company_names_configured") or []
    lines.append(f"- 已配置脱敏/忽略公司名：{', '.join(comps) if comps else '无'}")
    lines.append(f"- 图片最小参与尺寸阈值：{ig.get('min_image_size')}（低于该阈值的小图标/Logo 自动忽略）")
    lines.append(
        f"- 单文档内高频重复模板图自动忽略阈值：同文档重复出现 >= {ig.get('repeated_in_doc_img_threshold')} 次"
    )
    lines.append("")

    t_counts: Dict[str, int] = ig.get("text_ignored_counts") or {}  # type: ignore[assignment]
    i_counts: Dict[str, int] = ig.get("image_ignored_counts") or {}  # type: ignore[assignment]
    if t_counts:
        t_parts = [f"{k} {v} 处" for k, v in sorted(t_counts.items())]
        lines.append(f"- **文本已过滤统计**：{'；'.join(t_parts)}")
    if i_counts:
        i_parts = [f"{k} {v} 张" for k, v in sorted(i_counts.items())]
        lines.append(f"- **图片已过滤统计**：{'；'.join(i_parts)}")
    lines.append("")

    return "\n".join(lines)


def report_to_dict(report: CheckReport) -> Dict[str, Any]:
    """将 CheckReport 转为可 JSON 序列化的字典（供后续 PySide6 界面或自动化程序读取）。"""
    return {
        "mode": report.mode,
        "generated_at": report.generated_at,
        "ocr_enabled": report.ocr_enabled,
        "ocr_engine_name": report.ocr_engine_name,
        "ocr_status_message": report.ocr_status_message,
        "warnings": report.warnings,
        "documents": [
            {
                "doc_id": d.doc_id,
                "file_name": d.file_name,
                "file_type": d.file_type,
                "page_count": d.page_count,
                "is_scanned_pdf": d.is_scanned_pdf,
                "total_paragraphs": d.total_paragraph_count,
                "active_paragraphs": d.active_paragraph_count,
                "tender_excluded_paragraphs": d.tender_excluded_paragraph_count,
                "active_text_blocks": len(d.active_text_blocks),
                "active_char_count": d.active_char_count,
                "active_images": len(d.active_images),
                "total_images": len(d.images),
                "metadata": d.metadata.as_dict(),
            }
            for d in report.documents
        ],
        "pairwise": [
            {
                "doc_a": ps.doc_a_name,
                "doc_b": ps.doc_b_name,
                "full_text_similarity": ps.full_text_similarity,
                "text_dup_rate": ps.text_dup_rate,
                "text_coverage_a_in_b": ps.text_coverage_a_in_b,
                "text_coverage_b_in_a": ps.text_coverage_b_in_a,
                "exact_text_matches": ps.exact_text_matches,
                "near_text_matches": ps.near_text_matches,
                "image_match_groups": ps.image_match_groups,
                "image_match_pairs": ps.image_match_pairs,
                "note": ps.note,
            }
            for ps in report.pairwise_summaries
        ],
        "common_text_groups": [
            {
                "group_id": g.group_id,
                "match_type": g.match_type,
                "doc_ids": g.doc_ids,
                "avg_similarity": g.avg_similarity,
                "locations": [
                    {"doc_id": b.doc_id, "doc_name": b.doc_name, "location": b.location}
                    for b in g.blocks
                ],
            }
            for g in report.common_text_groups
        ],
        "image_groups": [
            {
                "group_id": g.group_id,
                "doc_ids": g.doc_ids,
                "match_types": g.match_types,
                "avg_similarity": g.avg_similarity,
                "min_similarity": g.min_similarity,
                "max_similarity": g.max_similarity,
                "risk_level": g.risk_level,
                "risk_reason": g.risk_reason,
                "matched_cert_numbers": g.matched_cert_numbers,
                "images": [
                    {
                        "image_id": im.image_id,
                        "doc_id": im.doc_id,
                        "doc_name": im.doc_name,
                        "location": im.location,
                        "width": im.width,
                        "height": im.height,
                        "format": im.img_format,
                    }
                    for im in g.images
                ],
            }
            for g in report.all_image_groups
        ],
        "metadata_findings": [
            {
                "field_name": f.field_name,
                "value": f.value,
                "doc_names": f.doc_names,
                "risk_level": f.risk_level,
                "detail": f.detail,
            }
            for f in report.metadata_findings
        ],
        "tender_exclusion": {
            "enabled": report.tender_exclusion.enabled,
            "tender_documents": [
                {
                    "doc_id": td.doc_id,
                    "file_name": td.file_name,
                    "file_type": td.file_type,
                    "page_count": td.page_count,
                    "is_scanned_pdf": td.is_scanned_pdf,
                }
                for td in report.tender_exclusion.tender_documents
            ],
            "stats": {
                "excluded_text_segments": report.tender_exclusion.excluded_text_segment_count,
                "excluded_text_chars": report.tender_exclusion.excluded_text_char_count,
                "full_excluded_paragraphs": report.tender_exclusion.full_excluded_paragraph_count,
                "partial_paragraphs_retained": report.tender_exclusion.partial_paragraph_count,
                "retained_low_coverage_paragraphs": report.tender_exclusion.retained_low_coverage_paragraph_count,
                "excluded_images": report.tender_exclusion.excluded_image_count,
            },
            "excluded_text_items": [
                {
                    "bid_doc_id": x.bid_doc_id,
                    "bid_doc_name": x.bid_doc_name,
                    "bid_location": x.bid_location,
                    "tender_doc_id": x.tender_doc_id,
                    "tender_doc_name": x.tender_doc_name,
                    "tender_location": x.tender_location,
                    "match_type": x.match_type,
                    "similarity": x.similarity,
                    "excluded_char_len": x.excluded_char_len,
                    "is_partial_paragraph": x.is_partial_paragraph,
                    "retained_full_paragraph": x.retained_full_paragraph,
                    "coverage_ratio": x.coverage_ratio,
                    "remaining_char_len": x.remaining_char_len,
                    "excluded_text": x.excluded_text,
                    "detail": x.detail,
                }
                for x in report.tender_exclusion.excluded_text_items
            ],
            "excluded_image_items": [
                {
                    "bid_doc_id": x.bid_doc_id,
                    "bid_doc_name": x.bid_doc_name,
                    "bid_image_id": x.bid_image_id,
                    "bid_location": x.bid_location,
                    "bid_size": x.bid_size,
                    "bid_format": x.bid_format,
                    "tender_doc_id": x.tender_doc_id,
                    "tender_doc_name": x.tender_doc_name,
                    "tender_image_id": x.tender_image_id,
                    "tender_location": x.tender_location,
                    "match_type": x.match_type,
                    "similarity": x.similarity,
                    "detail": x.detail,
                }
                for x in report.tender_exclusion.excluded_image_items
            ],
        },
        "ignore_summary": report.ignore_summary,
    }


def write_json_report(report: CheckReport, out_path: str) -> None:
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report_to_dict(report), fh, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# 离线单文件 HTML 报告渲染（含 Base64 图片缩略图并排、点击查看大图、文本差异高亮与折叠审计清单）
# ---------------------------------------------------------------------------

def _image_to_data_uri(raw_bytes: bytes, max_side: int = 380, quality: int = 82) -> str:
    """将图片压缩缩放为离线 Base64 Data URI（用于 HTML 缩略图与大图预览）。"""
    if not raw_bytes:
        return ""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg.convert("RGB")
            else:
                rgb = im.convert("RGB")
            w, h = rgb.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                rgb = rgb.resize(
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    Image.LANCZOS,
                )
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
    except Exception:
        return ""


def _esc(text: str) -> str:
    return html_lib.escape(text or "")


def _render_highlighted_html(segments: List[tuple]) -> str:
    parts: List[str] = []
    for seg_text, is_hl in segments:
        escaped = _esc(seg_text)
        if is_hl:
            parts.append(f'<mark class="hl-dup">{escaped}</mark>')
        else:
            parts.append(escaped)
    return "".join(parts)


def _risk_badge_class(risk_level: str) -> str:
    if "高风险" in risk_level:
        return "badge-high"
    if "中风险" in risk_level:
        return "badge-mid"
    return "badge-info"


def _rate_cell_style(val: Optional[float]) -> str:
    if val is None:
        return "background:#f3f4f6;color:#6b7280;"
    if val >= 0.40:
        return "background:#fde8e8;color:#b91c1c;font-weight:700;"
    if val >= 0.20:
        return "background:#fef3c7;color:#b45309;font-weight:600;"
    if val > 0:
        return "background:#eff6ff;color:#1d4ed8;"
    return "background:#f9fafb;color:#4b5563;"


def _full_sim_cell_style(val: Optional[float]) -> str:
    if val is None:
        return "background:#f3f4f6;color:#6b7280;"
    if val >= 0.95:
        return "background:#fee2e2;color:#b91c1c;font-weight:700;"
    if val >= 0.70:
        return "background:#fef3c7;color:#b45309;font-weight:600;"
    if val > 0:
        return "background:#eff6ff;color:#1d4ed8;"
    return "background:#f9fafb;color:#4b5563;"


def _img_count_cell_style(cnt: int) -> str:
    if cnt >= 2:
        return "background:#fde8e8;color:#b91c1c;font-weight:700;"
    if cnt == 1:
        return "background:#fef3c7;color:#b45309;font-weight:600;"
    return "background:#f9fafb;color:#4b5563;"


def render_html_report(report: CheckReport) -> str:
    """将 CheckReport 渲染为可离线打开的单文件 HTML 查重报告（含图片缩略图并排与大图预览）。"""
    doc_by_id: Dict[str, DocumentData] = {d.doc_id: d for d in report.documents}
    image_by_id: Dict[str, ImageItem] = {
        im.image_id: im for d in report.documents for im in d.images
    }
    mode_label = (
        "双份核对模式（2 份自动切换）"
        if report.mode == "pair"
        else f"多份联查模式（{len(report.documents)} 份自动切换）"
    )
    te = report.tender_exclusion
    valid_rates = [ps.text_dup_rate for ps in report.pairwise_summaries if ps.text_dup_rate is not None]
    max_text_rate = max(valid_rates) if valid_rates else None
    valid_full_sims = [
        ps.full_text_similarity for ps in report.pairwise_summaries if ps.full_text_similarity is not None
    ]
    max_full_sim = max(valid_full_sims) if valid_full_sims else None

    # 预先收集唯一证书编号汇总
    all_matched_certs = sorted(
        {c for g in report.all_image_groups for c in g.matched_cert_numbers}
    )

    chunks: List[str] = []
    chunks.append(
        f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>宁波联通标书本地离线查重系统 - {_esc(report.generated_at)}</title>
<style>
  :root {{
    --bg: #f6f8fb;
    --card: #ffffff;
    --border: #dfe5ef;
    --text: #1e293b;
    --muted: #64748b;
    --primary: #1d4ed8;
    --primary-soft: #eff6ff;
    --danger: #dc2626;
    --danger-soft: #fef2f2;
    --warn: #d97706;
    --warn-soft: #fffbeb;
    --ok: #15803d;
    --ok-soft: #f0fdf4;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 0;
    background: var(--bg); color: var(--text);
    font-family: "PingFang SC", "Microsoft YaHei", "Segoe UI", system-ui, -apple-system, sans-serif;
    font-size: 14px; line-height: 1.65;
  }}
  .header {{
    background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
    color: #fff; padding: 26px 32px;
  }}
  .header h1 {{ margin: 0 0 4px 0; font-size: 24px; letter-spacing: 0.4px; }}
  .header-sub {{ margin: 0 0 10px 0; font-size: 13px; color: #bfdbfe; }}
  .header-meta {{ display: flex; flex-wrap: wrap; gap: 10px 18px; font-size: 13px; color: #dbeafe; }}
  .pill {{
    display: inline-block; padding: 2px 10px; border-radius: 999px;
    font-size: 12px; font-weight: 600; vertical-align: middle;
  }}
  .pill-mode {{ background: rgba(255,255,255,0.18); color: #fff; }}
  .pill-ocr-on {{ background: #dcfce7; color: #166534; }}
  .pill-ocr-off {{ background: #fef3c7; color: #92400e; }}
  .container {{ max-width: 1240px; margin: 0 auto; padding: 22px 24px 48px; }}
  .alert {{
    background: var(--warn-soft); border: 1px solid #fcd34d; border-left: 4px solid var(--warn);
    border-radius: 8px; padding: 12px 16px; margin-bottom: 14px; color: #78350f;
  }}
  .alert-danger {{
    background: var(--danger-soft); border-color: #fca5a5; border-left-color: var(--danger); color: #7f1d1d;
  }}
  .section {{
    background: var(--card); border: 1px solid var(--border); border-radius: 10px;
    padding: 20px 22px; margin-bottom: 18px; box-shadow: 0 1px 2px rgba(15,23,42,0.04);
  }}
  .section h2 {{
    margin: 0 0 14px 0; font-size: 17px; color: #0f172a;
    border-bottom: 2px solid #e2e8f0; padding-bottom: 8px;
  }}
  .section h3 {{ margin: 16px 0 10px 0; font-size: 15px; color: #1e293b; }}
  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 12px; margin-bottom: 6px;
  }}
  .kpi-card {{
    border: 1px solid var(--border); border-radius: 8px; padding: 14px;
    background: #fcfdff;
  }}
  .kpi-card.danger {{ border-top: 3px solid var(--danger); }}
  .kpi-card.warn {{ border-top: 3px solid var(--warn); }}
  .kpi-card.primary {{ border-top: 3px solid var(--primary); }}
  .kpi-card.ok {{ border-top: 3px solid var(--ok); }}
  .kpi-label {{ font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
  .kpi-val {{ font-size: 22px; font-weight: 700; color: #0f172a; }}
  .kpi-sub {{ font-size: 11px; color: var(--muted); margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 10px 0 14px; font-size: 13px; }}
  th, td {{ border: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; color: #334155; font-weight: 600; }}
  .matrix-table th, .matrix-table td {{ text-align: center; }}
  .matrix-table td:first-child {{ text-align: left; font-weight: 600; background: #f8fafc; }}
  .badge {{
    display: inline-block; padding: 2px 8px; border-radius: 4px;
    font-size: 12px; font-weight: 600; margin-right: 6px;
  }}
  .badge-high {{ background: #fee2e2; color: #b91c1c; }}
  .badge-mid {{ background: #fef3c7; color: #b45309; }}
  .badge-info {{ background: #dbeafe; color: #1d4ed8; }}
  .badge-cert {{ background: #dc2626; color: #ffffff; }}
  .badge-exact {{ background: #fee2e2; color: #b91c1c; }}
  .badge-near {{ background: #fef3c7; color: #b45309; }}
  .img-group-card {{
    border: 1px solid var(--border); border-radius: 10px; padding: 16px;
    margin-bottom: 16px; background: #fafcff;
  }}
  .img-group-head {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
    margin-bottom: 10px; font-weight: 600;
  }}
  .img-grid {{
    display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 14px; margin: 12px 0;
  }}
  .img-card {{
    border: 1px solid var(--border); border-radius: 8px; background: #fff;
    padding: 10px; display: flex; flex-direction: column;
  }}
  .img-thumb-wrap {{
    height: 185px; display: flex; align-items: center; justify-content: center;
    background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px;
    overflow: hidden; cursor: zoom-in; margin-bottom: 8px;
  }}
  .img-thumb-wrap img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
  .img-meta {{ font-size: 12px; color: #334155; line-height: 1.5; }}
  .img-meta .loc {{ color: var(--muted); }}
  .ocr-box {{
    margin-top: 6px; padding: 6px 8px; background: #f8fafc; border: 1px dashed #cbd5e1;
    border-radius: 6px; font-size: 12px;
  }}
  .compare-card {{
    border: 1px solid var(--border); border-radius: 8px; margin-bottom: 12px; overflow: hidden;
  }}
  .compare-head {{
    background: #f8fafc; padding: 8px 12px; border-bottom: 1px solid var(--border);
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px;
  }}
  .compare-grid {{
    display: grid; grid-template-columns: 1fr 1fr; gap: 0;
  }}
  @media (max-width: 820px) {{
    .compare-grid {{ grid-template-columns: 1fr; }}
  }}
  .compare-col {{ padding: 12px 14px; font-size: 13px; line-height: 1.75; }}
  .compare-col:first-child {{ border-right: 1px solid var(--border); }}
  .compare-loc {{ font-size: 12px; color: var(--primary); font-weight: 600; margin-bottom: 6px; }}
  mark.hl-dup {{ background: #fef08a; color: #1e293b; padding: 1px 2px; border-radius: 3px; }}
  details {{
    border: 1px solid var(--border); border-radius: 8px; padding: 10px 14px;
    background: #fafbfc; margin-bottom: 10px;
  }}
  summary {{ cursor: pointer; font-weight: 600; color: #1e293b; }}
  .muted {{ color: var(--muted); font-size: 12px; }}
  .modal-backdrop {{
    display: none; position: fixed; inset: 0; background: rgba(15,23,42,0.82);
    z-index: 9999; align-items: center; justify-content: center; padding: 24px;
  }}
  .modal-backdrop.open {{ display: flex; }}
  .modal-box {{
    background: #fff; border-radius: 10px; max-width: 92vw; max-height: 92vh;
    padding: 16px; display: flex; flex-direction: column; gap: 10px;
  }}
  .modal-box img {{ max-width: 86vw; max-height: 76vh; object-fit: contain; }}
  .modal-bar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
  .modal-close {{
    border: none; background: #1e293b; color: #fff; padding: 6px 14px;
    border-radius: 6px; cursor: pointer; font-size: 13px;
  }}
</style>
</head>
<body>
<div class="header">
  <h1>宁波联通标书本地离线查重系统</h1>
  <div class="header-sub">离线查重分析报告 · 纯本地离线 · Word/PDF 跨格式查重</div>
  <div class="header-meta">
    <span><span class="pill pill-mode">{_esc(mode_label)}</span></span>
    <span>软件版本：v{_esc(__version__)}</span>
    <span>生成时间：{_esc(report.generated_at)}</span>
    <span>证书 OCR：<span class="pill {'pill-ocr-on' if report.ocr_enabled else 'pill-ocr-off'}">{'已启用' if report.ocr_enabled else '未启用'}</span> {_esc(report.ocr_status_message)}</span>
    <span>招标排除基准：{'已导入 ' + str(len(te.tender_documents)) + ' 份（独立基准，不入矩阵）' if te.enabled else '未导入'}</span>
  </div>
</div>
<div class="container">
"""
    )

    # 告警横幅
    for w in report.warnings:
        cls = "alert alert-danger" if ("扫描版" in w or "几乎完全相同" in w) else "alert"
        chunks.append(f'<div class="{cls}">{_esc(w)}</div>')

    # 一、分项概览 KPI
    chunks.append('<div class="section"><h2>一、分项查重概览（全文一致性、剔除招标后文字重复率、图片、共同重复分开计分）</h2>')
    chunks.append('<div class="kpi-grid">')
    chunks.append(
        f'<div class="kpi-card primary"><div class="kpi-label">参检投标文件</div>'
        f'<div class="kpi-val">{len(report.documents)} 份</div>'
        f'<div class="kpi-sub">支持 .docx / 文字版 .pdf 跨格式</div></div>'
    )
    full_card_cls = (
        "danger"
        if (max_full_sim or 0.0) >= 0.95
        else ("warn" if (max_full_sim or 0.0) >= 0.70 else "primary")
    )
    full_val_style = ' style="color:#dc2626;"' if (max_full_sim or 0.0) >= 0.95 else ""
    full_card_label = (
        "全文一致性（含招标原文）" if report.mode == "pair" else "最高两两全文一致性（含招标原文）"
    )
    full_card_sub = (
        "⚠ 两份文件几乎完全相同（含招标原文部分）"
        if (max_full_sim or 0.0) >= 0.95
        else "含招标原文，不受招标排除与白名单影响（与剔除招标后重复率严格分开）"
    )
    chunks.append(
        f'<div class="kpi-card {full_card_cls}">'
        f'<div class="kpi-label">{full_card_label}</div>'
        f'<div class="kpi-val"{full_val_style}>{_esc(_fmt_full_pct(max_full_sim))}</div>'
        f'<div class="kpi-sub">{full_card_sub}</div></div>'
    )
    chunks.append(
        f'<div class="kpi-card {"danger" if (max_text_rate or 0) >= 0.30 else "warn"}">'
        f'<div class="kpi-label">最高两两文字重复率（剔除招标后）</div>'
        f'<div class="kpi-val">{_esc(_fmt_pct(max_text_rate))}</div>'
        f'<div class="kpi-sub">仅计有效正文，已排目录/页眉/招标原文</div></div>'
    )
    chunks.append(
        f'<div class="kpi-card warn"><div class="kpi-label">文本重复组（跨 ≥2 份）</div>'
        f'<div class="kpi-val">{len(report.all_text_groups)} 组</div>'
        f'<div class="kpi-sub">含完全重复与改字/删句/调序近似重复</div></div>'
    )
    chunks.append(
        f'<div class="kpi-card danger"><div class="kpi-label">图片重复组（跨 ≥2 份）</div>'
        f'<div class="kpi-val">{len(report.all_image_groups)} 组</div>'
        f'<div class="kpi-sub">{"命中证书编号：" + _esc(", ".join(all_matched_certs)) if all_matched_certs else "含原图/缩放压缩/裁剪复用"}</div></div>'
    )
    if len(report.documents) >= 3:
        chunks.append(
            f'<div class="kpi-card danger"><div class="kpi-label">三方共同重复（文字 / 图片）</div>'
            f'<div class="kpi-val">{len(report.common_text_groups)} 段 / {len(report.common_image_groups)} 组</div>'
            f'<div class="kpi-sub">同时出现在 ≥3 份投标文件中</div></div>'
        )
    chunks.append(
        f'<div class="kpi-card {"warn" if report.metadata_findings else "ok"}">'
        f'<div class="kpi-label">文档痕迹雷同线索</div>'
        f'<div class="kpi-val">{len(report.metadata_findings)} 项</div>'
        f'<div class="kpi-sub">作者、修改人、模板、创建时间</div></div>'
    )
    if te.enabled:
        chunks.append(
            f'<div class="kpi-card ok"><div class="kpi-label">与招标一致已排除</div>'
            f'<div class="kpi-val">{te.excluded_text_segment_count} 处 / {te.excluded_image_count} 图</div>'
            f'<div class="kpi-sub">共排除 {te.excluded_text_char_count} 字，混合段保留 {te.partial_paragraph_count} 段</div></div>'
        )
    chunks.append("</div>")

    # 参检文件清单
    chunks.append("<h3>参检投标文件清单</h3><table><thead><tr>")
    chunks.append(
        "<th>编号</th><th>文件名</th><th>格式</th><th>页数</th>"
        "<th>全文段落数</th><th>参与查重段落数</th><th>招标已排除段落数</th>"
        "<th>有效正文字数</th><th>有效图片 / 忽略图片</th><th>文字层状态</th>"
    )
    chunks.append("</tr></thead><tbody>")
    for d in report.documents:
        pages_str = str(d.page_count) if d.page_count is not None else "Word(流式)"
        ignored_imgs = len(d.images) - len(d.active_images)
        status_html = (
            '<span class="badge badge-high">扫描版 PDF（文字无法查）</span>'
            if d.is_scanned_pdf
            else '<span class="badge badge-info">正常</span>'
        )
        chunks.append(
            f"<tr><td><strong>{_esc(d.doc_id)}</strong></td><td>{_esc(d.file_name)}</td><td>.{_esc(d.file_type)}</td>"
            f"<td>{_esc(pages_str)}</td>"
            f"<td>{d.total_paragraph_count} 段</td><td><strong>{d.active_paragraph_count} 段</strong></td>"
            f"<td>{d.tender_excluded_paragraph_count} 段</td><td>{d.active_char_count} 字</td>"
            f"<td>{len(d.active_images)} 张 / 忽略 {ignored_imgs} 张</td><td>{status_html}</td></tr>"
        )
    chunks.append("</tbody></table>")
    chunks.append(
        '<p class="muted">段落计数口径：全文段落数 = 抽取的正文段落总数（不含章节标题与页眉页脚，含目录/短文本/招标排除/白名单等被忽略段）；'
        "参与查重段落数 = 实际参与两两文字查重及重复率分母的有效段落数；"
        "招标已排除段落数 = 因与招标基准一致而被整段排除的段落数（混合段落保留查重及覆盖率不足 70% 整段保留查重均不计入）。</p>"
    )

    if te.enabled:
        chunks.append("<h3>招标基准文件（独立基准，不进入两两矩阵）</h3><table><thead><tr>")
        chunks.append("<th>基准编号</th><th>文件名</th><th>格式</th><th>页数</th><th>索引段落</th><th>索引图片</th><th>说明</th>")
        chunks.append("</tr></thead><tbody>")
        for td in te.tender_documents:
            pages_str = str(td.page_count) if td.page_count is not None else "Word(流式)"
            idx_blocks = sum(1 for b in td.text_blocks if not b.is_ignored and not b.is_heading)
            role_note = "扫描件（仅图片基准）" if td.is_scanned_pdf else "独立排除基准（不入矩阵）"
            chunks.append(
                f"<tr><td><strong>{_esc(td.doc_id)}</strong></td><td>{_esc(td.file_name)}</td><td>.{_esc(td.file_type)}</td>"
                f"<td>{_esc(pages_str)}</td><td>{idx_blocks} 段</td><td>{len(td.active_images)} 张</td><td>{_esc(role_note)}</td></tr>"
            )
        chunks.append("</tbody></table>")
    chunks.append("</div>")

    # 二、两两相似度矩阵
    chunks.append('<div class="section"><h2>二、两两相似度矩阵</h2>')
    chunks.append("<h3>2.1 两两文字重复率矩阵（剔除招标原文后，对称加权正文重合率）</h3>")
    chunks.append('<table class="matrix-table"><thead><tr><th>文件</th>')
    for d in report.documents:
        chunks.append(f"<th>{_esc(d.doc_id)}<br><span class=\"muted\">{_esc(d.file_name)}</span></th>")
    chunks.append("</tr></thead><tbody>")
    for da in report.documents:
        chunks.append(f"<tr><td>{_esc(da.doc_id)} ({_esc(da.file_name)})</td>")
        for db in report.documents:
            if da.doc_id == db.doc_id:
                chunks.append('<td style="background:#f8fafc;color:#94a3b8;">—</td>')
            else:
                val = report.text_matrix.get((da.doc_id, db.doc_id))
                chunks.append(f'<td style="{_rate_cell_style(val)}">{_esc(_fmt_pct(val))}</td>')
        chunks.append("</tr>")
    chunks.append("</tbody></table>")

    chunks.append("<h3>2.2 两两全文一致性矩阵（含招标原文，不受招标排除与白名单影响）</h3>")
    chunks.append('<table class="matrix-table"><thead><tr><th>文件</th>')
    for d in report.documents:
        chunks.append(f"<th>{_esc(d.doc_id)}<br><span class=\"muted\">{_esc(d.file_name)}</span></th>")
    chunks.append("</tr></thead><tbody>")
    for da in report.documents:
        chunks.append(f"<tr><td>{_esc(da.doc_id)} ({_esc(da.file_name)})</td>")
        for db in report.documents:
            if da.doc_id == db.doc_id:
                chunks.append('<td style="background:#f8fafc;color:#94a3b8;">—</td>')
            else:
                f_val = report.full_text_matrix.get((da.doc_id, db.doc_id))
                label_txt = _fmt_full_pct(f_val)
                if f_val is not None and f_val >= 0.95:
                    label_txt = f"⚠ {label_txt}（几乎完全相同）"
                chunks.append(f'<td style="{_full_sim_cell_style(f_val)}">{_esc(label_txt)}</td>')
        chunks.append("</tr>")
    chunks.append("</tbody></table>")

    chunks.append("<h3>2.3 两两图片重复组数矩阵（按重复图片组计数）</h3>")
    chunks.append('<table class="matrix-table"><thead><tr><th>文件</th>')
    for d in report.documents:
        chunks.append(f"<th>{_esc(d.doc_id)}<br><span class=\"muted\">{_esc(d.file_name)}</span></th>")
    chunks.append("</tr></thead><tbody>")
    for da in report.documents:
        chunks.append(f"<tr><td>{_esc(da.doc_id)} ({_esc(da.file_name)})</td>")
        for db in report.documents:
            if da.doc_id == db.doc_id:
                chunks.append('<td style="background:#f8fafc;color:#94a3b8;">—</td>')
            else:
                cnt = report.image_pair_matrix.get((da.doc_id, db.doc_id), 0)
                chunks.append(f'<td style="{_img_count_cell_style(cnt)}">{cnt} 组</td>')
        chunks.append("</tr>")
    chunks.append("</tbody></table></div>")

    # 三、三方共同重复（>=3 份显示）
    if len(report.documents) >= 3:
        chunks.append('<div class="section"><h2>三、三方（多方）共同重复清单</h2>')
        chunks.append("<h3>3.1 三方及以上共同重复文字段落</h3>")
        if not report.common_text_groups:
            chunks.append('<p class="muted">未检出三方及以上共同重复的正文段落。</p>')
        else:
            for g in report.common_text_groups:
                involved = "、".join(f"{did}({doc_by_id[did].file_name})" for did in g.doc_ids)
                chunks.append(
                    f'<div class="compare-card"><div class="compare-head">'
                    f'<span class="badge badge-exact">{_esc(g.group_id)}</span>'
                    f'<span class="badge badge-high">{_esc(g.match_type)}</span>'
                    f'<span>涉及 {len(g.doc_ids)} 份：{_esc(involved)}</span>'
                    f'<span>平均相似度 <strong>{g.avg_similarity * 100:.1f}%</strong></span>'
                    f"</div><table><thead><tr><th>来源文件</th><th>定位（章节/页码）</th><th>字数</th><th>段落正文</th></tr></thead><tbody>"
                )
                for blk in g.blocks:
                    note_tag = (
                        f'<span class="badge badge-info">已剔除招标{blk.tender_excluded_chars}字</span> '
                        if blk.tender_excluded_chars > 0
                        else ""
                    )
                    chunks.append(
                        f"<tr><td>{_esc(blk.doc_id)} ({_esc(blk.doc_name)})</td><td>{_esc(blk.location)}</td>"
                        f"<td>{blk.char_len}</td><td>{note_tag}<mark class=\"hl-dup\">{_esc(blk.check_raw_text)}</mark></td></tr>"
                    )
                chunks.append("</tbody></table></div>")
        chunks.append("</div>")

    # 四、图片重复组（缩略图并排 + OCR 证书编号 + 点击查看大图）
    chunks.append('<div class="section"><h2>四、图片重复组（缩略图并排对照 · 点击缩略图查看大图）</h2>')
    if not report.all_image_groups:
        chunks.append('<p class="muted">未检出重复图片组。</p>')
    else:
        for g in report.all_image_groups:
            involved = "、".join(f"{did}({doc_by_id[did].file_name})" for did in g.doc_ids)
            cert_badge = (
                f'<span class="badge badge-cert">证书编号一致：{_esc(", ".join(g.matched_cert_numbers))}</span>'
                if g.matched_cert_numbers
                else (
                    '<span class="badge badge-mid">OCR 未启用（仅视觉比对）</span>'
                    if not report.ocr_enabled
                    else ""
                )
            )
            common_badge = (
                f'<span class="badge badge-high">{len(g.doc_ids)}方共同重复</span>'
                if len(g.doc_ids) >= 3
                else ""
            )
            chunks.append(
                f'<div class="img-group-card">'
                f'<div class="img-group-head">'
                f'<span class="badge {_risk_badge_class(g.risk_level)}">{_esc(g.risk_level)}</span>'
                f'<span>[{_esc(g.group_id)}] {_esc(" / ".join(g.match_types))}</span>'
                f"{common_badge}{cert_badge}"
                f'<span class="muted">相似度 {g.min_similarity * 100:.1f}% ~ {g.max_similarity * 100:.1f}%（均值 {g.avg_similarity * 100:.1f}%）</span>'
                f"</div>"
                f'<div class="muted" style="margin-bottom:8px;">涉及文件：{_esc(involved)} ｜ 风险判定：{_esc(g.risk_reason)}</div>'
                f'<div class="img-grid">'
            )
            for im in g.images:
                thumb_uri = _image_to_data_uri(im.raw_bytes, max_side=360, quality=80)
                full_uri = _image_to_data_uri(im.raw_bytes, max_side=1200, quality=88)
                caption_txt = f"{im.doc_id} {im.doc_name} · {im.location} ({im.width}x{im.height} {im.img_format})"
                ocr_html = ""
                if im.cert_numbers:
                    extra = []
                    if im.cert_company:
                        extra.append(f"获证单位：{_esc(im.cert_company)}")
                    if im.cert_expiry:
                        extra.append(f"有效期至：{_esc(im.cert_expiry)}")
                    extra_str = ("<br>" + " ｜ ".join(extra)) if extra else ""
                    ocr_html = (
                        f'<div class="ocr-box"><strong>OCR 证书编号：</strong>'
                        f'<span class="badge badge-cert">{_esc(", ".join(im.cert_numbers))}</span>{extra_str}</div>'
                    )
                elif not report.ocr_enabled:
                    ocr_html = '<div class="ocr-box muted">OCR 未启用（仅完成图像视觉比对）</div>'
                elif im.ocr_text:
                    ocr_html = f'<div class="ocr-box muted">OCR 文本摘要：{_esc(_snippet(im.ocr_text, 60))}</div>'

                chunks.append(
                    f'<div class="img-card">'
                    f'<div class="img-thumb-wrap" onclick="openModal(this)" data-full="{full_uri}" data-caption="{_esc(caption_txt)}">'
                    f'<img src="{thumb_uri}" alt="{_esc(im.image_id)}"></div>'
                    f'<div class="img-meta">'
                    f'<div><strong>{_esc(im.doc_id)} {_esc(im.doc_name)}</strong></div>'
                    f'<div class="loc">{_esc(im.location)}</div>'
                    f'<div class="loc">{_esc(im.image_id)} ｜ {im.width}x{im.height} {_esc(im.img_format)} ｜ pHash {_esc(im.phash)}</div>'
                    f"{ocr_html}</div></div>"
                )
            chunks.append("</div>")

            # 组内两两明细
            chunks.append('<ul class="muted" style="margin:6px 0 0 18px;padding:0;">')
            for pm in g.pair_matches:
                chunks.append(
                    f"<li><code>{_esc(pm.image_a.image_id)}</code>（{_esc(pm.image_a.doc_name)} · {_esc(pm.image_a.location)}） ↔ "
                    f"<code>{_esc(pm.image_b.image_id)}</code>（{_esc(pm.image_b.doc_name)} · {_esc(pm.image_b.location)}）："
                    f"相似度 <strong>{pm.similarity * 100:.1f}%</strong> — {_esc(pm.detail)}</li>"
                )
            chunks.append("</ul></div>")
    chunks.append("</div>")

    # 五、两两文字重复对照（高亮）
    chunks.append('<div class="section"><h2>五、文字重复对照（重复片段高亮 + 章节/页码定位）</h2>')
    for ps in report.pairwise_summaries:
        full_badge = (
            f' <span class="badge badge-high">⚠ 全文一致性 {_esc(_fmt_full_pct(ps.full_text_similarity))}（几乎完全相同）</span>'
            if ps.full_text_similarity is not None and ps.full_text_similarity >= 0.95
            else f' <span class="muted">｜全文一致性（含招标原文）{_esc(_fmt_full_pct(ps.full_text_similarity))}</span>'
        )
        chunks.append(
            f"<h3>{_esc(ps.doc_a_id)} ({_esc(ps.doc_a_name)}) ↔ {_esc(ps.doc_b_id)} ({_esc(ps.doc_b_name)})"
            f"{full_badge}"
            f' <span class="muted">｜剔除招标后文字重复率 {_esc(_fmt_pct(ps.text_dup_rate))}（完全重复 {ps.exact_text_matches} 对，近似重复 {ps.near_text_matches} 对）｜图片重复 {ps.image_match_groups} 组</span></h3>'
        )
        if ps.note:
            chunks.append(f'<div class="alert alert-danger">{_esc(ps.note)}</div>')
        if not ps.text_matches:
            if not ps.note:
                chunks.append('<p class="muted">该文档对未检出重复正文段落。</p>')
            continue
        for tm in ps.text_matches:
            t_label = "完全重复" if tm.match_type == "exact" else "近似重复"
            badge_cls = "badge-exact" if tm.match_type == "exact" else "badge-near"
            text_a = tm.block_a.check_raw_text
            text_b = tm.block_b.check_raw_text
            segs_a, segs_b = highlight_common_spans(text_a, text_b)
            note_a = (
                f' <span class="badge badge-info">混合段已剔除招标{tm.block_a.tender_excluded_chars}字</span>'
                if tm.block_a.tender_excluded_chars > 0
                else ""
            )
            note_b = (
                f' <span class="badge badge-info">混合段已剔除招标{tm.block_b.tender_excluded_chars}字</span>'
                if tm.block_b.tender_excluded_chars > 0
                else ""
            )
            chunks.append(
                f'<div class="compare-card"><div class="compare-head">'
                f'<span class="badge {badge_cls}">{t_label}</span>'
                f'<span>相似度 <strong>{tm.similarity * 100:.1f}%</strong></span>'
                f'<span class="muted">{_esc(tm.detail)}</span></div>'
                f'<div class="compare-grid">'
                f'<div class="compare-col"><div class="compare-loc">{_esc(ps.doc_a_id)} · {_esc(tm.block_a.location)}{note_a}</div>'
                f"<div>{_render_highlighted_html(segs_a)}</div></div>"
                f'<div class="compare-col"><div class="compare-loc">{_esc(ps.doc_b_id)} · {_esc(tm.block_b.location)}{note_b}</div>'
                f"<div>{_render_highlighted_html(segs_b)}</div></div>"
                f"</div></div>"
            )
    chunks.append("</div>")

    # 六、文档痕迹
    chunks.append('<div class="section"><h2>六、文档痕迹（元数据）对比</h2>')
    if report.metadata_findings:
        chunks.append("<ul>")
        for f in report.metadata_findings:
            chunks.append(
                f'<li><span class="badge {_risk_badge_class(f.risk_level)}">{_esc(f.risk_level)}</span>'
                f"<strong>{_esc(f.field_name)}</strong>：<code>{_esc(f.value)}</code> — 涉及 {_esc(', '.join(f.doc_names))}（{_esc(f.detail)}）</li>"
            )
        chunks.append("</ul>")
    else:
        chunks.append('<p class="muted">未检出明显的文档元数据雷同线索。</p>')

    chunks.append(
        "<table><thead><tr><th>文件</th><th>作者</th><th>最后修改人</th><th>创建时间</th><th>修改时间</th><th>模板</th><th>生成软件</th></tr></thead><tbody>"
    )
    for d in report.documents:
        m = d.metadata
        app_str = " / ".join(x for x in (m.application, m.producer) if x)
        chunks.append(
            f"<tr><td><strong>{_esc(d.doc_id)}</strong> ({_esc(d.file_name)})</td>"
            f"<td>{_esc(m.author or '—')}</td><td>{_esc(m.last_modified_by or '—')}</td>"
            f"<td>{_esc(m.created or '—')}</td><td>{_esc(m.modified or '—')}</td>"
            f"<td>{_esc(m.template or '—')}</td><td>{_esc(app_str or '—')}</td></tr>"
        )
    chunks.append("</tbody></table></div>")

    # 七、与招标文件一致，已排除清单（默认折叠，可展开审计）
    if te.enabled:
        chunks.append('<div class="section"><h2>七、与招标文件一致，已排除（默认折叠，点击展开审计）</h2>')
        chunks.append(
            f"<p>以下内容因与导入的招标基准文件一致，已按<strong>片段级与单张图片</strong>排除，不标为重复、不计入重复率；"
            f"混合段落中非招标剩余部分仍保留参与投标方间查重（共排除文字 <strong>{te.excluded_text_segment_count} 处 / {te.excluded_text_char_count} 字</strong>，"
            f"混合段落保留 <strong>{te.partial_paragraph_count} 段</strong>，排除图片 <strong>{te.excluded_image_count} 张</strong>）。</p>"
        )
        chunks.append(
            f"<details><summary>展开审计：与招标文件一致已排除的文字片段明细（{te.excluded_text_segment_count} 处 / {te.excluded_text_char_count} 字）</summary>"
        )
        if te.excluded_text_items:
            chunks.append(
                "<table><thead><tr><th>投标文件</th><th>定位</th><th>排除类型</th><th>对应招标定位</th><th>排除字数</th><th>段落剩余查重字数</th><th>排除片段</th></tr></thead><tbody>"
            )
            for item in te.excluded_text_items:
                if item.retained_full_paragraph:
                    rem_html = (
                        f"<strong>{item.remaining_char_len} 字（覆盖率不足 {item.coverage_ratio * 100:.1f}%，整段保留查重）</strong>"
                    )
                elif item.is_partial_paragraph:
                    rem_html = f"<strong>{item.remaining_char_len} 字（保留查重）</strong>"
                else:
                    rem_html = f"{item.remaining_char_len} 字（整段已排除）"
                chunks.append(
                    f"<tr><td>{_esc(item.bid_doc_id)} ({_esc(item.bid_doc_name)})</td><td>{_esc(item.bid_location)}</td>"
                    f"<td>{_esc(item.match_type)}</td><td>{_esc(item.tender_doc_id)}({_esc(item.tender_doc_name)}) · {_esc(item.tender_location)}</td>"
                    f"<td>{item.excluded_char_len}</td><td>{rem_html}</td><td>{_esc(_snippet(item.excluded_text, 100))}</td></tr>"
                )
            chunks.append("</tbody></table>")
        else:
            chunks.append('<p class="muted">无排除文字片段。</p>')
        chunks.append("</details>")

        chunks.append(
            f"<details><summary>展开审计：与招标文件一致已排除的图片明细（{te.excluded_image_count} 张）</summary>"
        )
        if te.excluded_image_items:
            chunks.append(
                "<table><thead><tr><th>缩略图</th><th>投标文件与定位</th><th>对应招标定位</th><th>匹配方式与相似度</th><th>说明</th></tr></thead><tbody>"
            )
            for item in te.excluded_image_items:
                im_obj = image_by_id.get(item.bid_image_id)
                thumb_html = ""
                if im_obj and im_obj.raw_bytes:
                    t_uri = _image_to_data_uri(im_obj.raw_bytes, max_side=160, quality=75)
                    f_uri = _image_to_data_uri(im_obj.raw_bytes, max_side=1100, quality=85)
                    thumb_html = (
                        f'<img src="{t_uri}" style="max-width:110px;max-height:76px;cursor:zoom-in;border:1px solid #cbd5e1;border-radius:4px;" '
                        f'onclick="openModal(this)" data-full="{f_uri}" data-caption="{_esc(item.bid_doc_name + " · " + item.bid_location)}">'
                    )
                chunks.append(
                    f"<tr><td>{thumb_html or '—'}</td>"
                    f"<td><strong>{_esc(item.bid_doc_id)}</strong> ({_esc(item.bid_doc_name)})<br><span class=\"muted\">{_esc(item.bid_location)} ({_esc(item.bid_size)} {_esc(item.bid_format)})</span></td>"
                    f"<td>{_esc(item.tender_doc_id)}({_esc(item.tender_doc_name)})<br><span class=\"muted\">{_esc(item.tender_location)}</span></td>"
                    f"<td>{_esc(item.match_type)} ({item.similarity * 100:.1f}%)</td><td>{_esc(item.detail)}</td></tr>"
                )
            chunks.append("</tbody></table>")
        else:
            chunks.append('<p class="muted">无排除图片。</p>')
        chunks.append("</details></div>")

    # 八、忽略规则与白名单统计
    ig = report.ignore_summary
    wl = ig.get("user_whitelist")
    chunks.append('<div class="section"><h2>过滤规则与白名单统计</h2><ul class="muted">')
    chunks.append(f"<li>目录自动忽略：{'开启' if ig.get('ignore_toc') else '关闭'} ｜ 页眉页脚自动忽略：{'开启' if ig.get('ignore_headers_footers') else '关闭'}</li>")
    chunks.append(f"<li>图片最小参与尺寸阈值：{_esc(str(ig.get('min_image_size')))}</li>")
    if isinstance(wl, dict):
        chunks.append(
            f"<li>用户白名单忽略：段落规则 {wl.get('ignored_text_rules', 0)} 条（影响 {wl.get('ignored_text_blocks_affected', 0)} 处段落），"
            f"图片规则 {wl.get('ignored_image_rules', 0)} 条（影响 {wl.get('ignored_images_affected', 0)} 张图片）</li>"
        )
    chunks.append("</ul></div>")

    chunks.append(
        """</div>
<div id="imgModal" class="modal-backdrop" onclick="if(event.target===this) closeModal()">
  <div class="modal-box">
    <div class="modal-bar">
      <strong id="modalCaption"></strong>
      <button class="modal-close" onclick="closeModal()">关闭</button>
    </div>
    <img id="modalImg" src="" alt="大图预览">
  </div>
</div>
<script>
function openModal(el) {
  var full = el.getAttribute('data-full');
  var cap = el.getAttribute('data-caption') || '';
  if (!full) return;
  document.getElementById('modalImg').src = full;
  document.getElementById('modalCaption').textContent = cap;
  document.getElementById('imgModal').classList.add('open');
}
function closeModal() {
  document.getElementById('imgModal').classList.remove('open');
}
document.addEventListener('keydown', function(e) { if (e.key === 'Escape') closeModal(); });
</script>
</body>
</html>"""
    )
    return "\n".join(chunks)
