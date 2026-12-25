"""标书查重主编排引擎（支持 2 份双份核对与 3+ 份多方联查，份数不设上限）。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
import os
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import cv2

from bid_checker.config import CheckConfig
from bid_checker.extractors import extract_document
from bid_checker.image_matcher import (
    _ImageFeatureCache,
    compare_document_images,
    group_image_matches,
    prepare_document_images,
)
from bid_checker.metadata_analyzer import analyze_metadata
from bid_checker.models import (
    CheckReport,
    DocumentData,
    ExcludedImageItem,
    ExcludedTextItem,
    ImageMatchPair,
    PairwiseSummary,
    TenderExclusionSummary,
    TextMatchPair,
)
from bid_checker.ocr import OCRBackend, detect_default_ocr_backend
from bid_checker.tender_excluder import TenderBaselineIndex
from bid_checker.text_matcher import (
    apply_text_ignore_rules,
    build_full_text_ngram_multiset,
    compare_text_documents,
    compute_full_text_similarity_from_multisets,
    compute_pairwise_text_rates,
    group_text_matches,
)
from bid_checker.whitelist import WhitelistStore, text_fingerprint


class BidCheckEngine:
    """离线标书查重引擎。"""

    def __init__(
        self,
        config: Optional[CheckConfig] = None,
        ocr_backend: Optional[OCRBackend] = None,
    ) -> None:
        self.config = config or CheckConfig()
        self.ocr_backend = ocr_backend if ocr_backend is not None else detect_default_ocr_backend()

    def check_files(
        self,
        file_paths: Sequence[str],
        tender_files: Optional[Sequence[str]] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None,
    ) -> CheckReport:
        """对 2 份或以上标书文件执行全量离线查重。

        参数:
            file_paths: 待查重的投标文件路径（至少 2 份，支持 .docx / .pdf）。
            tender_files: 可选，独立招标基准文件（支持多份，含答疑/补遗），
                不算投标方、不进入两两矩阵，用于片段级文字排除与单张图片排除。
            progress_callback: 可选，进度回调函数 `(percent: int, message: str) -> None`。
        """
        if len(file_paths) < 2:
            raise ValueError("至少需要提供 2 份标书文件才能进行查重比对。")

        def _notify(pct: int, msg: str) -> None:
            if progress_callback is not None:
                try:
                    progress_callback(max(0, min(100, int(pct))), msg)
                except Exception:
                    pass

        mode = "pair" if len(file_paths) == 2 else "multi"
        _notify(3, "正在初始化图像特征与离线 OCR 引擎…")
        sift = cv2.SIFT_create(nfeatures=1200)

        docs: List[DocumentData] = []
        doc_order: Dict[str, int] = {}
        full_text_multisets: Dict[str, Optional[Dict[str, int]]] = {}
        feature_cache: Dict[str, _ImageFeatureCache] = {}
        text_ignore_totals: Dict[str, int] = defaultdict(int)
        image_ignore_totals: Dict[str, int] = defaultdict(int)
        warnings: List[str] = []

        # 0. 可选：解析招标基准文件（独立索引，绝不混入投标方列表与两两矩阵）
        tender_paths = [p for p in (tender_files or []) if p]
        tender_index: Optional[TenderBaselineIndex] = None
        excluded_text_items: List[ExcludedTextItem] = []
        excluded_image_items: List[ExcludedImageItem] = []
        if tender_paths:
            _notify(8, f"正在解析 {len(tender_paths)} 份招标基准文件…")
            tender_index = TenderBaselineIndex.from_files(
                tender_paths, self.config, self.ocr_backend, sift
            )
            warnings.extend(tender_index.warnings)

        # 1. 文档解析 + 忽略过滤 + 招标基准片段/图片排除 + 特征提取 + 可选证书 OCR
        total_docs = len(file_paths)
        for idx, path in enumerate(file_paths):
            doc_id = f"D{idx + 1}"
            base_pct = 15 + int((idx / max(1, total_docs)) * 45)
            _notify(base_pct, f"正在解析投标文件 ({idx + 1}/{total_docs})：{os.path.basename(path)}")
            doc = extract_document(path, doc_id, self.config)
            doc_order[doc_id] = idx
            docs.append(doc)
            warnings.extend(doc.warnings)

            t_stats = apply_text_ignore_rules(doc, self.config)
            for k, v in t_stats.items():
                text_ignore_totals[k] += v

            # 在招标基准排除之前，基于未被招标排除改写的原始规范化段落构建全文 n-gram 多重集
            full_text_multisets[doc_id] = build_full_text_ngram_multiset(
                doc,
                ignore_company_names=self.config.ignore.ignore_company_names,
                n=self.config.full_text_ngram_size,
            )

            if tender_index is not None:
                ex_texts, ex_t_stats = tender_index.exclude_document_text(doc, self.config)
                excluded_text_items.extend(ex_texts)
                for k, v in ex_t_stats.items():
                    text_ignore_totals[k] += v

            ocr_hint = "与证书 OCR 识别" if self.ocr_backend.is_available() else ""
            _notify(
                base_pct + int(22 / max(1, total_docs)),
                f"正在提取图片特征{ocr_hint} ({idx + 1}/{total_docs})：{doc.file_name}",
            )
            f_cache, i_stats = prepare_document_images(doc, self.config, self.ocr_backend, sift)
            feature_cache.update(f_cache)
            for k, v in i_stats.items():
                image_ignore_totals[k] += v

            if tender_index is not None:
                ex_imgs, ex_i_stats = tender_index.exclude_document_images(doc, f_cache, self.config)
                excluded_image_items.extend(ex_imgs)
                for k, v in ex_i_stats.items():
                    image_ignore_totals[k] += v

        if not self.ocr_backend.is_available():
            warnings.append(
                f"【证书 OCR 提示】{self.ocr_backend.status_message}。"
                f"当前证书图片仍通过图像哈希与局部特征完成视觉查重，但未抽取图中证书编号/有效期文字。"
            )

        # 2. 两两比对（文字与图片严格分开计算；全文一致性与剔除招标后文字重复率严格分开计算）
        all_text_matches: List[TextMatchPair] = []
        all_image_matches: List[ImageMatchPair] = []
        pairwise_summaries: List[PairwiseSummary] = []
        text_matrix: Dict[Tuple[str, str], Optional[float]] = {}
        full_text_matrix: Dict[Tuple[str, str], Optional[float]] = {}
        image_pair_matrix: Dict[Tuple[str, str], int] = {}

        for d in docs:
            text_matrix[(d.doc_id, d.doc_id)] = None if d.is_scanned_pdf else 1.0
            full_text_matrix[(d.doc_id, d.doc_id)] = (
                None if not full_text_multisets.get(d.doc_id) else 1.0
            )
            image_pair_matrix[(d.doc_id, d.doc_id)] = len(d.active_images)

        total_pairs = len(docs) * (len(docs) - 1) // 2
        pair_idx = 0
        for i in range(len(docs)):
            for j in range(i + 1, len(docs)):
                pair_idx += 1
                da, db = docs[i], docs[j]
                _notify(
                    62 + int((pair_idx / max(1, total_pairs)) * 28),
                    f"正在两两比对 ({pair_idx}/{total_pairs})：{da.file_name} ↔ {db.file_name}",
                )
                t_matches = compare_text_documents(da, db, self.config)
                i_matches = compare_document_images(da, db, feature_cache, self.config)
                all_text_matches.extend(t_matches)
                all_image_matches.extend(i_matches)

                sym_rate, cov_a, cov_b = compute_pairwise_text_rates(da, db, t_matches)
                text_matrix[(da.doc_id, db.doc_id)] = sym_rate
                text_matrix[(db.doc_id, da.doc_id)] = sym_rate

                full_sim = compute_full_text_similarity_from_multisets(
                    full_text_multisets.get(da.doc_id),  # type: ignore[arg-type]
                    full_text_multisets.get(db.doc_id),  # type: ignore[arg-type]
                )
                full_text_matrix[(da.doc_id, db.doc_id)] = full_sim
                full_text_matrix[(db.doc_id, da.doc_id)] = full_sim

                if full_sim is not None and full_sim >= self.config.full_text_warn_threshold:
                    warnings.append(
                        f"【高度雷同警告】{da.file_name} 与 {db.file_name} 两份文件几乎完全相同（含招标原文部分），"
                        f"全文一致性达 {full_sim * 100:.1f}%！请重点人工核查（即使剔除招标原文后文字重复条数较少）。"
                    )

                # 统计该文档对内按图对命中的去重图片组数
                pair_img_groups = group_image_matches(i_matches, doc_order)
                image_pair_matrix[(da.doc_id, db.doc_id)] = len(pair_img_groups)
                image_pair_matrix[(db.doc_id, da.doc_id)] = len(pair_img_groups)

                exact_cnt = sum(1 for m in t_matches if m.match_type == "exact")
                near_cnt = sum(1 for m in t_matches if m.match_type == "near")
                note = ""
                if da.is_scanned_pdf or db.is_scanned_pdf:
                    scanned_names = [x.file_name for x in (da, db) if x.is_scanned_pdf]
                    note = f"因 {', '.join(scanned_names)} 为扫描版 PDF（无文字层），文字重复率无法计算（标注 N/A）"

                pairwise_summaries.append(
                    PairwiseSummary(
                        doc_a_id=da.doc_id,
                        doc_b_id=db.doc_id,
                        doc_a_name=da.file_name,
                        doc_b_name=db.file_name,
                        text_dup_rate=sym_rate,
                        text_coverage_a_in_b=cov_a,
                        text_coverage_b_in_a=cov_b,
                        exact_text_matches=exact_cnt,
                        near_text_matches=near_cnt,
                        image_match_pairs=len(i_matches),
                        image_match_groups=len(pair_img_groups),
                        text_matches=t_matches,
                        image_matches=i_matches,
                        note=note,
                        full_text_similarity=full_sim,
                    )
                )

        # 3. 跨多方聚合（自动识别 3 方及以上共同重复段落与共同重复图片组）
        _notify(92, "正在聚合多方共同重复并检查文档痕迹…")
        all_text_groups = group_text_matches(all_text_matches, doc_order)
        common_text_groups = [g for g in all_text_groups if len(g.doc_ids) >= 3]

        all_image_groups = group_image_matches(all_image_matches, doc_order)
        common_image_groups = [g for g in all_image_groups if len(g.doc_ids) >= 3]

        # 4. 文档痕迹/元数据对比
        metadata_findings = analyze_metadata(docs, self.config)
        _notify(100, "查重完成")

        tender_exclusion = TenderExclusionSummary(
            tender_documents=tender_index.tender_docs if tender_index is not None else [],
            excluded_text_items=excluded_text_items,
            excluded_image_items=excluded_image_items,
        )

        ignore_summary = {
            "ignore_toc": self.config.ignore.ignore_toc,
            "ignore_headers_footers": self.config.ignore.ignore_headers_footers,
            "tender_texts_configured": len(self.config.ignore.ignore_tender_texts),
            "tender_baseline_files": [td.file_name for td in tender_exclusion.tender_documents],
            "tender_excluded_text_segments": tender_exclusion.excluded_text_segment_count,
            "tender_excluded_text_chars": tender_exclusion.excluded_text_char_count,
            "tender_full_excluded_paragraphs": tender_exclusion.full_excluded_paragraph_count,
            "tender_low_coverage_retained_paragraphs": tender_exclusion.retained_low_coverage_paragraph_count,
            "tender_excluded_images": tender_exclusion.excluded_image_count,
            "company_names_configured": list(self.config.ignore.ignore_company_names),
            "min_image_size": f"{self.config.ignore.min_image_width}x{self.config.ignore.min_image_height} (面积>={self.config.ignore.min_image_area})",
            "repeated_in_doc_img_threshold": self.config.ignore.ignore_repeated_in_doc_min_count,
            "text_ignored_counts": dict(text_ignore_totals),
            "image_ignored_counts": dict(image_ignore_totals),
        }

        return CheckReport(
            mode=mode,
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            documents=docs,
            pairwise_summaries=pairwise_summaries,
            text_matrix=text_matrix,
            image_pair_matrix=image_pair_matrix,
            all_text_groups=all_text_groups,
            common_text_groups=common_text_groups,
            all_image_groups=all_image_groups,
            common_image_groups=common_image_groups,
            metadata_findings=metadata_findings,
            ocr_enabled=self.ocr_backend.is_available(),
            ocr_engine_name=self.ocr_backend.name,
            ocr_status_message=self.ocr_backend.status_message,
            ignore_summary=ignore_summary,
            warnings=warnings,
            tender_exclusion=tender_exclusion,
            full_text_matrix=full_text_matrix,
        )


def filter_report_with_whitelist(
    base_report: CheckReport,
    ignored_text_norms: Optional[Set[str]] = None,
    ignored_text_fingerprints: Optional[Set[str]] = None,
    ignored_block_ids: Optional[Set[str]] = None,
    ignored_image_sha256: Optional[Set[str]] = None,
    ignored_image_phashes: Optional[Set[str]] = None,
    ignored_image_ids: Optional[Set[str]] = None,
    whitelist_store: Optional[WhitelistStore] = None,
) -> CheckReport:
    """基于已完成查重的基线报告，应用用户白名单并即时重算全部重复率、矩阵与重复组。

    不修改 base_report，因此随时支持移除白名单项后毫秒级还原重算。
    支持直接传入 `whitelist_store`（仅凭 SHA-256 指纹与图片哈希匹配，不依赖正文原文）。
    """
    txt_norms = set(ignored_text_norms or ())
    txt_fps = {fp.lower() for fp in (ignored_text_fingerprints or ()) if fp}
    blk_ids = set(ignored_block_ids or ())
    img_shas = {s.lower() for s in (ignored_image_sha256 or ()) if s}
    img_phashes = {p.lower() for p in (ignored_image_phashes or ()) if p}
    img_ids = set(ignored_image_ids or ())

    if whitelist_store is not None:
        txt_fps.update(whitelist_store.text_fingerprints())
        store_shas, store_phashes = whitelist_store.image_hashes()
        img_shas.update(store_shas)
        img_phashes.update(store_phashes)

    has_any = bool(txt_norms or txt_fps or blk_ids or img_shas or img_phashes or img_ids)
    if not has_any:
        return base_report

    # 1. 浅拷贝文档与段落/图片状态，把命中白名单的段落与图片标记为「用户白名单忽略」
    new_docs: List[DocumentData] = []
    block_lookup: Dict[str, object] = {}
    image_lookup: Dict[str, object] = {}
    ignored_text_hit_count = 0
    ignored_image_hit_count = 0

    for doc in base_report.documents:
        new_blocks = []
        for blk in doc.text_blocks:
            blk_fp = text_fingerprint(blk.normalized_text) if (txt_fps and blk.normalized_text) else ""
            should_ignore = (
                blk.ignored_reason is None
                and (
                    (blk.block_id in blk_ids)
                    or (bool(blk.normalized_text) and blk.normalized_text in txt_norms)
                    or (bool(blk_fp) and blk_fp in txt_fps)
                )
            )
            if should_ignore:
                nb = replace(blk, ignored_reason="用户白名单忽略")
                ignored_text_hit_count += 1
            else:
                nb = blk
            new_blocks.append(nb)
            block_lookup[nb.block_id] = nb

        new_images = []
        for im in doc.images:
            should_ignore = (
                im.ignored_reason is None
                and (
                    (im.image_id in img_ids)
                    or (bool(im.sha256) and im.sha256.lower() in img_shas)
                    or (bool(im.phash) and im.phash.lower() in img_phashes)
                )
            )
            if should_ignore:
                ni = replace(im, ignored_reason="用户白名单忽略")
                ignored_image_hit_count += 1
            else:
                ni = im
            new_images.append(ni)
            image_lookup[ni.image_id] = ni

        new_docs.append(replace(doc, text_blocks=new_blocks, images=new_images))

    doc_by_id = {d.doc_id: d for d in new_docs}
    doc_order = {d.doc_id: i for i, d in enumerate(new_docs)}

    # 2. 过滤两两命中并重算对称文字重复率、图片重复组数矩阵
    all_text_matches: List[TextMatchPair] = []
    all_image_matches: List[ImageMatchPair] = []
    pairwise_summaries: List[PairwiseSummary] = []
    text_matrix: Dict[Tuple[str, str], Optional[float]] = {}
    image_pair_matrix: Dict[Tuple[str, str], int] = {}

    for d in new_docs:
        text_matrix[(d.doc_id, d.doc_id)] = None if d.is_scanned_pdf else 1.0
        image_pair_matrix[(d.doc_id, d.doc_id)] = len(d.active_images)

    for ps in base_report.pairwise_summaries:
        da = doc_by_id[ps.doc_a_id]
        db = doc_by_id[ps.doc_b_id]

        kept_t_matches: List[TextMatchPair] = []
        for tm in ps.text_matches:
            ba = block_lookup.get(tm.block_a.block_id)
            bb = block_lookup.get(tm.block_b.block_id)
            if ba is None or bb is None or ba.is_ignored or bb.is_ignored:  # type: ignore[attr-defined]
                continue
            kept_t_matches.append(tm)

        kept_i_matches: List[ImageMatchPair] = []
        for im_pair in ps.image_matches:
            ia = image_lookup.get(im_pair.image_a.image_id)
            ib = image_lookup.get(im_pair.image_b.image_id)
            if ia is None or ib is None or ia.is_ignored or ib.is_ignored:  # type: ignore[attr-defined]
                continue
            kept_i_matches.append(im_pair)

        all_text_matches.extend(kept_t_matches)
        all_image_matches.extend(kept_i_matches)

        sym_rate, cov_a, cov_b = compute_pairwise_text_rates(da, db, kept_t_matches)
        text_matrix[(da.doc_id, db.doc_id)] = sym_rate
        text_matrix[(db.doc_id, da.doc_id)] = sym_rate

        pair_img_groups = group_image_matches(kept_i_matches, doc_order)
        image_pair_matrix[(da.doc_id, db.doc_id)] = len(pair_img_groups)
        image_pair_matrix[(db.doc_id, da.doc_id)] = len(pair_img_groups)

        exact_cnt = sum(1 for m in kept_t_matches if m.match_type == "exact")
        near_cnt = sum(1 for m in kept_t_matches if m.match_type == "near")

        pairwise_summaries.append(
            PairwiseSummary(
                doc_a_id=da.doc_id,
                doc_b_id=db.doc_id,
                doc_a_name=da.file_name,
                doc_b_name=db.file_name,
                text_dup_rate=sym_rate,
                text_coverage_a_in_b=cov_a,
                text_coverage_b_in_a=cov_b,
                exact_text_matches=exact_cnt,
                near_text_matches=near_cnt,
                image_match_pairs=len(kept_i_matches),
                image_match_groups=len(pair_img_groups),
                text_matches=kept_t_matches,
                image_matches=kept_i_matches,
                note=ps.note,
                # 白名单不应改变全文一致性（全文一致性包含全部原文）
                full_text_similarity=ps.full_text_similarity,
            )
        )

    # 3. 重新聚合跨多方文本组与图片组
    all_text_groups = group_text_matches(all_text_matches, doc_order)
    common_text_groups = [g for g in all_text_groups if len(g.doc_ids) >= 3]
    all_image_groups = group_image_matches(all_image_matches, doc_order)
    common_image_groups = [g for g in all_image_groups if len(g.doc_ids) >= 3]

    new_ignore_summary = dict(base_report.ignore_summary)
    t_counts = dict(base_report.ignore_summary.get("text_ignored_counts") or {})  # type: ignore[arg-type]
    i_counts = dict(base_report.ignore_summary.get("image_ignored_counts") or {})  # type: ignore[arg-type]
    if ignored_text_hit_count > 0:
        t_counts["用户白名单忽略"] = t_counts.get("用户白名单忽略", 0) + ignored_text_hit_count
    if ignored_image_hit_count > 0:
        i_counts["用户白名单忽略"] = i_counts.get("用户白名单忽略", 0) + ignored_image_hit_count
    new_ignore_summary["text_ignored_counts"] = t_counts
    new_ignore_summary["image_ignored_counts"] = i_counts
    new_ignore_summary["user_whitelist"] = {
        "ignored_text_rules": len(txt_norms) + len(txt_fps) + len(blk_ids),
        "ignored_text_blocks_affected": ignored_text_hit_count,
        "ignored_image_rules": len(img_shas) + len(img_phashes) + len(img_ids),
        "ignored_images_affected": ignored_image_hit_count,
    }

    return CheckReport(
        mode=base_report.mode,
        generated_at=base_report.generated_at,
        documents=new_docs,
        pairwise_summaries=pairwise_summaries,
        text_matrix=text_matrix,
        image_pair_matrix=image_pair_matrix,
        all_text_groups=all_text_groups,
        common_text_groups=common_text_groups,
        all_image_groups=all_image_groups,
        common_image_groups=common_image_groups,
        metadata_findings=base_report.metadata_findings,
        ocr_enabled=base_report.ocr_enabled,
        ocr_engine_name=base_report.ocr_engine_name,
        ocr_status_message=base_report.ocr_status_message,
        ignore_summary=new_ignore_summary,
        warnings=list(base_report.warnings),
        tender_exclusion=base_report.tender_exclusion,
        # 白名单重算严格保留全文一致性矩阵
        full_text_matrix=dict(base_report.full_text_matrix),
    )
