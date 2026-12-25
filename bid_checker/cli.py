"""标书查重命令行入口。

示例：
    .venv/bin/python -m bid_checker samples/bid_A_华科建设.docx samples/bid_B_启航工程.pdf samples/bid_C_智联科技.docx \\
        --tender samples/tender_招标文件.docx -o report.md
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from bid_checker._version import __version__
from bid_checker.config import CheckConfig, IgnoreRules
from bid_checker.engine import BidCheckEngine
from bid_checker.reporter import render_html_report, render_markdown_report, write_json_report


def _load_tender_paragraphs(path: str) -> List[str]:
    with open(path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    return [p.strip() for p in raw.split("\n\n") if p.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bid_checker",
        description=f"宁波联通标书本地离线查重系统 v{__version__} 命令行引擎（支持 .docx 与文字版 .pdf 跨格式查重，支持 2 份及以上）",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"LT-BidChecker {__version__}",
    )
    parser.add_argument(
        "files",
        nargs="+",
        help="待查重的标书文件路径（至少 2 份，支持 .docx / .pdf，份数不设上限）",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="report.md",
        help="输出 Markdown 报告路径（默认：report.md）",
    )
    parser.add_argument(
        "--html-out",
        default="",
        help="可选：同时导出离线 HTML 报告路径（含图片缩略图并排对照与点击查看大图）",
    )
    parser.add_argument(
        "--json-out",
        default="",
        help="可选：同时导出 JSON 结构化报告路径",
    )
    parser.add_argument(
        "--tender",
        action="extend",
        nargs="+",
        default=[],
        metavar="FILE",
        help="可选：招标文件/答疑补遗基准文件（支持多份 .docx/.pdf，可多次传入；独立作排除基准，不入矩阵）",
    )
    parser.add_argument(
        "--tender-file",
        default="",
        help="可选：纯文本招标原文/固定条款文件（空行分段，兼容旧方式），命中段落将自动忽略",
    )
    parser.add_argument(
        "--ignore-company",
        action="append",
        default=[],
        help="可选：规范化时脱敏/忽略的公司名称（可多次传入）",
    )
    parser.add_argument(
        "--min-para-chars",
        type=int,
        default=25,
        help="正文段落参与查重的最小规范化字数（默认 25）",
    )
    parser.add_argument(
        "--near-threshold",
        type=float,
        default=0.35,
        help="近似重复综合相似度阈值（默认 0.35）",
    )
    parser.add_argument(
        "--min-img-size",
        type=int,
        default=80,
        help="参与图片查重的最小宽高像素（默认 80，用于过滤 Logo/小图标）",
    )
    parser.add_argument(
        "--no-ignore-toc",
        action="store_true",
        help="关闭目录自动忽略",
    )
    parser.add_argument(
        "--no-ignore-hf",
        action="store_true",
        help="关闭页眉页脚自动忽略",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if len(args.files) < 2:
        parser.error("至少需要提供 2 份标书文件。")

    tender_texts: List[str] = []
    if args.tender_file:
        tender_texts = _load_tender_paragraphs(args.tender_file)

    ignore = IgnoreRules(
        ignore_toc=not args.no_ignore_toc,
        ignore_headers_footers=not args.no_ignore_hf,
        ignore_tender_texts=tender_texts,
        ignore_company_names=list(args.ignore_company or []),
        min_image_width=args.min_img_size,
        min_image_height=args.min_img_size,
        min_image_area=max(args.min_img_size * args.min_img_size, 10000),
    )
    config = CheckConfig(
        min_paragraph_chars=args.min_para_chars,
        near_min_score=args.near_threshold,
        ignore=ignore,
    )

    engine = BidCheckEngine(config=config)
    report = engine.check_files(args.files, tender_files=args.tender or None)
    md_text = render_markdown_report(report)

    out_dir = os.path.dirname(os.path.abspath(args.output))
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(md_text)

    if args.html_out:
        html_dir = os.path.dirname(os.path.abspath(args.html_out))
        if html_dir and not os.path.exists(html_dir):
            os.makedirs(html_dir, exist_ok=True)
        with open(args.html_out, "w", encoding="utf-8") as fh:
            fh.write(render_html_report(report))

    if args.json_out:
        write_json_report(report, args.json_out)

    print(f"[bid-checker] 查重完成（模式: {report.mode}，共 {len(report.documents)} 份投标文件）")
    if report.tender_exclusion.enabled:
        te = report.tender_exclusion
        print(
            f"[bid-checker] 招标基准: {len(te.tender_documents)} 份（不入矩阵）｜"
            f"已排除文字 {te.excluded_text_segment_count} 处/{te.excluded_text_char_count} 字"
            f"（含混合段落保留查重 {te.partial_paragraph_count} 段），图片 {te.excluded_image_count} 张"
        )
    print(f"[bid-checker] 报告已写入: {os.path.abspath(args.output)}")
    if args.html_out:
        print(f"[bid-checker] HTML 报告已写入: {os.path.abspath(args.html_out)}")
    if args.json_out:
        print(f"[bid-checker] JSON 已写入: {os.path.abspath(args.json_out)}")
    print(
        f"[bid-checker] 汇总: 文本重复组 {len(report.all_text_groups)} 组"
        f"（三方共同 {len(report.common_text_groups)} 组）｜"
        f"图片重复组 {len(report.all_image_groups)} 组"
        f"（三方共同 {len(report.common_image_groups)} 组）｜"
        f"文档痕迹线索 {len(report.metadata_findings)} 项"
    )
    for ps in report.pairwise_summaries:
        full_str = (
            f"{ps.full_text_similarity * 100:.1f}%"
            if ps.full_text_similarity is not None
            else "N/A"
        )
        text_str = f"{ps.text_dup_rate * 100:.1f}%" if ps.text_dup_rate is not None else "N/A"
        warn_suffix = (
            " [⚠ 几乎完全相同]"
            if ps.full_text_similarity is not None and ps.full_text_similarity >= 0.95
            else ""
        )
        print(
            f"[bid-checker] 两两比对 {ps.doc_a_id}({ps.doc_a_name}) ↔ {ps.doc_b_id}({ps.doc_b_name}): "
            f"全文一致性(含招标原文) {full_str}{warn_suffix} ｜ "
            f"剔除招标后文字重复率 {text_str} ｜ 图片重复 {ps.image_match_groups} 组"
        )
    for w in report.warnings:
        if "几乎完全相同" in w:
            print(f"[bid-checker] {w}")
    if not report.ocr_enabled:
        print(f"[bid-checker] 提示: {report.ocr_status_message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
