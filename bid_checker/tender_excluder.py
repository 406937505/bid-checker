"""招标基准文件排除模块（片段级文字排除 + 单张图片排除）。

核心原则：
1. 招标文件（支持多份，含答疑/补遗，.docx / .pdf）仅作为独立排除基准，
   不计入投标方、不进入两两矩阵、不参与投标方间相似度计算。
2. 文字采用「片段级排除」（字符最长公共片段 + 小间隙桥接 + 句子级高重合复核），
   绝不整段一刀切：若一个段落前半段来自招标文件、后半段为投标方自写或抄袭，
   仅剔除招标片段并留存审计记录，剩余非招标内容仍参与投标方间查重。
3. 图片采用与主查重引擎一致的三级视觉比对（精确哈希 -> pHash/dHash+NCC -> SIFT+RANSAC+重叠NCC），
   单张命中即排除并记录到「与招标文件一致，已排除」审计清单，支持缩放/压缩/转格式/裁剪版招标图。
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

import cv2

from bid_checker.config import CheckConfig
from bid_checker.extractors import extract_document
from bid_checker.image_matcher import (
    _ImageFeatureCache,
    _MATCH_TYPE_LABELS,
    compare_image_pair,
    prepare_document_images,
)
from bid_checker.models import (
    DocumentData,
    ExcludedImageItem,
    ExcludedTextItem,
    ImageItem,
    TextBlock,
)
from bid_checker.ocr import OCRBackend
from bid_checker.text_matcher import apply_text_ignore_rules, char_ngrams, normalize_text

_WORD_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_TRAILING_PUNCT_CHARS = set("。！？；，、：.,;:!?）》】”’\"' \t\r\n")
_LEADING_TRIM_CHARS = set("。！？；，、：.,;:!? \t\r\n")
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？；\n]+[。！？；\n]?")


def normalize_with_map(text: str) -> Tuple[str, List[int]]:
    """规范化文本并保留每个规范化字符对应原文的字符下标。"""
    norm_chars: List[str] = []
    raw_positions: List[int] = []
    for raw_idx, ch in enumerate(text):
        nk = unicodedata.normalize("NFKC", ch).lower()
        for sub_ch in nk:
            if _WORD_CHAR_RE.match(sub_ch):
                norm_chars.append(sub_ch)
                raw_positions.append(raw_idx)
    return "".join(norm_chars), raw_positions


@dataclass
class _TenderBlockEntry:
    entry_idx: int
    doc: DocumentData
    block: TextBlock
    norm_text: str
    bigrams: Set[str]
    trigrams: Set[str]


def _merged_interval_length(intervals: Sequence[Tuple[int, int]]) -> int:
    """计算规范化字符半开区间 [start, end) 的并集总长度，避免重叠区间重复计数。"""
    valid = sorted((max(0, s), max(0, e)) for s, e in intervals if e > s)
    if not valid:
        return 0
    total = 0
    cur_s, cur_e = valid[0]
    for s, e in valid[1:]:
        if s <= cur_e:
            if e > cur_e:
                cur_e = e
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    return total


@dataclass
class _MatchedSpan:
    b_start: int  # 规范化文本起始下标（含）
    b_end: int    # 规范化文本结束下标（不含）
    entry_idx: int
    matched_chars: int
    match_type: str  # "片段一致" | "片段近似一致"
    similarity: float
    detail: str
    covered_intervals: Tuple[Tuple[int, int], ...] = ()


class TenderBaselineIndex:
    """多份招标基准文件（含答疑/补遗）的文字片段与图片特征索引。"""

    def __init__(
        self,
        tender_docs: List[DocumentData],
        text_entries: List[_TenderBlockEntry],
        seed_index: Dict[str, List[Tuple[int, int]]],
        trigram_index: Dict[str, List[int]],
        tender_images: List[Tuple[DocumentData, ImageItem]],
        image_features: Dict[str, _ImageFeatureCache],
        seed_k: int,
        warnings: List[str],
    ) -> None:
        self.tender_docs = tender_docs
        self.text_entries = text_entries
        self.seed_index = seed_index
        self.trigram_index = trigram_index
        self.tender_images = tender_images
        self.image_features = image_features
        self.seed_k = seed_k
        self.warnings = warnings

    @classmethod
    def from_files(
        cls,
        tender_paths: Sequence[str],
        config: CheckConfig,
        ocr_backend: OCRBackend,
        sift: cv2.SIFT,
    ) -> "TenderBaselineIndex":
        """解析全部招标基准文件并构建片段级文字索引与图片视觉特征库。"""
        tender_docs: List[DocumentData] = []
        text_entries: List[_TenderBlockEntry] = []
        seed_index: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
        trigram_index: Dict[str, List[int]] = defaultdict(list)
        tender_images: List[Tuple[DocumentData, ImageItem]] = []
        image_features: Dict[str, _ImageFeatureCache] = {}
        warnings: List[str] = []

        min_seg = max(8, config.ignore.tender_min_segment_chars)
        seed_k = max(6, min(config.ignore.tender_seed_ngram, min_seg))

        for idx, path in enumerate(tender_paths):
            tid = f"T{idx + 1}"
            tdoc = extract_document(path, tid, config)
            tender_docs.append(tdoc)

            if tdoc.is_scanned_pdf:
                warnings.append(
                    f"【招标基准扫描件告警】招标基准文件 {tdoc.file_name} 为扫描版 PDF（无可用文字层），"
                    f"无法执行基于该文件的文字片段排除，仅可对其中的图片执行排除。"
                )

            # 过滤目录与章节标题（保留正文段落与表格条款供片段级索引）
            apply_text_ignore_rules(tdoc, config, filter_short=False)
            for blk in tdoc.text_blocks:
                if blk.is_ignored or blk.is_heading:
                    continue
                norm, _ = normalize_with_map(blk.raw_text)
                if len(norm) < min_seg:
                    continue
                entry_idx = len(text_entries)
                bi = char_ngrams(norm, 2)
                tri = char_ngrams(norm, 3)
                text_entries.append(
                    _TenderBlockEntry(
                        entry_idx=entry_idx,
                        doc=tdoc,
                        block=blk,
                        norm_text=norm,
                        bigrams=bi,
                        trigrams=tri,
                    )
                )
                for p in range(len(norm) - seed_k + 1):
                    seed_index[norm[p : p + seed_k]].append((entry_idx, p))
                for tg in tri:
                    trigram_index[tg].append(entry_idx)

            # 招标文件图片索引
            f_cache, _ = prepare_document_images(tdoc, config, ocr_backend, sift)
            image_features.update(f_cache)
            for im in tdoc.active_images:
                if im.image_id in f_cache:
                    tender_images.append((tdoc, im))

        return cls(
            tender_docs=tender_docs,
            text_entries=text_entries,
            seed_index=dict(seed_index),
            trigram_index=dict(trigram_index),
            tender_images=tender_images,
            image_features=image_features,
            seed_k=seed_k,
            warnings=warnings,
        )

    def _find_exact_and_bridged_spans(
        self,
        b_norm: str,
        config: CheckConfig,
    ) -> List[_MatchedSpan]:
        """阶段一：基于 k-gram 种子扩展 + 小间隙桥接，定位投标段落中来自招标文件的连续片段。"""
        L = len(b_norm)
        min_seg = max(8, config.ignore.tender_min_segment_chars)
        k = self.seed_k
        max_gap = max(0, config.ignore.tender_bridge_max_gap_chars)
        if L < min_seg or not self.seed_index:
            return []

        # 按招标块分别收集所有 >=k 的最大精确匹配段
        runs_by_entry: Dict[int, List[Tuple[int, int, int, int]]] = defaultdict(list)
        max_end_by_diag: Dict[Tuple[int, int], int] = {}

        for pos in range(L - k + 1):
            gram = b_norm[pos : pos + k]
            hits = self.seed_index.get(gram)
            if not hits:
                continue
            for entry_idx, t_pos in hits:
                diag = pos - t_pos
                key = (entry_idx, diag)
                if pos < max_end_by_diag.get(key, -1):
                    continue
                t_norm = self.text_entries[entry_idx].norm_text
                t_len = len(t_norm)
                bs, ts = pos, t_pos
                while bs > 0 and ts > 0 and b_norm[bs - 1] == t_norm[ts - 1]:
                    bs -= 1
                    ts -= 1
                be, te = pos + k, t_pos + k
                while be < L and te < t_len and b_norm[be] == t_norm[te]:
                    be += 1
                    te += 1
                max_end_by_diag[key] = be
                runs_by_entry[entry_idx].append((bs, be, ts, te))

        candidates: List[_MatchedSpan] = []
        for entry_idx, runs in runs_by_entry.items():
            # 按投标段起点排序并桥接同一招标段落中 <= max_gap 字的轻微改字间隙
            runs.sort(key=lambda r: (r[0], -(r[1] - r[0])))
            # 去重完全被包含的子区间
            dedup: List[Tuple[int, int, int, int]] = []
            for r in runs:
                if dedup and r[0] >= dedup[-1][0] and r[1] <= dedup[-1][1]:
                    continue
                dedup.append(r)

            merged: List[Tuple[int, int, int, int, int, List[Tuple[int, int]]]] = []  # bs, be, ts, te, exact_chars, runs
            for bs, be, ts, te in dedup:
                run_len = be - bs
                if merged:
                    pbs, pbe, pts, pte, p_exact, p_runs = merged[-1]
                    b_gap = bs - pbe
                    t_gap = ts - pte
                    if (
                        0 <= b_gap <= max_gap
                        and 0 <= t_gap <= max_gap
                        and abs(b_gap - t_gap) <= max_gap
                    ):
                        p_runs.append((bs, be))
                        merged[-1] = (pbs, be, pts, te, p_exact + run_len, p_runs)
                        continue
                merged.append((bs, be, ts, te, run_len, [(bs, be)]))

            for bs, be, ts, te, exact_chars, exact_runs in merged:
                span_len = be - bs
                if exact_chars < min_seg:
                    continue
                sim = min(1.0, exact_chars / max(1, span_len))
                if exact_chars == span_len:
                    m_type = "片段一致"
                    detail = f"与招标原文连续 {span_len} 字完全一致"
                else:
                    m_type = "片段一致"
                    detail = f"与招标原文高度一致（精确重合 {exact_chars}/{span_len} 字，含轻微词句调整）"
                candidates.append(
                    _MatchedSpan(
                        b_start=bs,
                        b_end=be,
                        entry_idx=entry_idx,
                        matched_chars=exact_chars,
                        match_type=m_type,
                        similarity=round(sim, 4),
                        detail=detail,
                        covered_intervals=tuple(exact_runs),
                    )
                )

        if not candidates:
            return []

        # 贪心选择最长不重叠区间（优先保留最长精确覆盖）
        candidates.sort(key=lambda c: (-c.matched_chars, -(c.b_end - c.b_start), c.b_start))
        selected: List[_MatchedSpan] = []
        occupied = [False] * L

        for cand in candidates:
            # 裁剪已被更高优先级区间覆盖的边缘
            s, e = cand.b_start, cand.b_end
            while s < e and occupied[s]:
                s += 1
            while e > s and occupied[e - 1]:
                e -= 1
            if e - s < min_seg:
                continue
            if any(occupied[i] for i in range(s, e)):
                continue
            clipped_runs: List[Tuple[int, int]] = []
            for rs_i, re_i in cand.covered_intervals:
                cs = max(s, rs_i)
                ce = min(e, re_i)
                if ce > cs:
                    clipped_runs.append((cs, ce))
            clipped_exact = _merged_interval_length(clipped_runs)
            if clipped_exact < min_seg:
                continue
            for i in range(s, e):
                occupied[i] = True
            selected.append(
                _MatchedSpan(
                    b_start=s,
                    b_end=e,
                    entry_idx=cand.entry_idx,
                    matched_chars=clipped_exact,
                    match_type=cand.match_type,
                    similarity=cand.similarity,
                    detail=cand.detail,
                    covered_intervals=tuple(clipped_runs),
                )
            )

        selected.sort(key=lambda sp: sp.b_start)
        return selected

    def _find_near_sentence_spans(
        self,
        raw_text: str,
        raw_positions: List[int],
        existing_spans: List[_MatchedSpan],
        config: CheckConfig,
    ) -> List[_MatchedSpan]:
        """阶段二：对未被精确命中的残余句子做高阈值句级复核（捕获小幅改写的招标句）。"""
        min_seg = max(8, config.ignore.tender_min_segment_chars)
        if not self.trigram_index or not raw_positions:
            return []

        L = len(raw_positions)
        covered_norm = [False] * L
        for sp in existing_spans:
            for i in range(sp.b_start, sp.b_end):
                covered_norm[i] = True

        # 构建 raw_idx -> norm_idx 映射（同一 raw_idx 取首/尾）
        extra_spans: List[_MatchedSpan] = []
        for m in _SENTENCE_SPLIT_RE.finditer(raw_text):
            rs, re_idx = m.start(), m.end()
            # 找出落在该句子内的规范化下标范围
            norm_idxs = [ni for ni, rpos in enumerate(raw_positions) if rs <= rpos < re_idx]
            if len(norm_idxs) < min_seg:
                continue
            if any(covered_norm[ni] for ni in norm_idxs):
                continue

            sent_norm, _ = normalize_with_map(m.group(0))
            if len(sent_norm) < min_seg:
                continue

            s_tri = char_ngrams(sent_norm, 3)
            if not s_tri:
                continue
            hit_counts: Dict[int, int] = defaultdict(int)
            for tg in s_tri:
                for eidx in self.trigram_index.get(tg, ()):
                    hit_counts[eidx] += 1

            s_bi = char_ngrams(sent_norm, 2)
            best_entry: Optional[int] = None
            best_score = 0.0
            best_bi_cont = 0.0
            best_tri_cont = 0.0
            best_ordered_ratio = 0.0
            best_local_blocks: List[difflib.Match] = []

            sent_len = len(sent_norm)
            max_t_window = max(sent_len * 2, sent_len + 24)
            min_ordered_chars = max(10, int(min_seg * 0.70))

            for eidx, tri_common in hit_counts.items():
                tri_cont = tri_common / len(s_tri)
                if tri_cont < config.ignore.tender_sentence_trigram_threshold:
                    continue
                entry = self.text_entries[eidx]
                bi_cont = len(s_bi & entry.bigrams) / max(1, len(s_bi))
                if bi_cont < config.ignore.tender_sentence_containment_threshold:
                    continue

                # 局部顺序匹配复核：防止长招标段中分散的常用 2/3-gram 误触发整句排除，
                # 同时按真实有序重合子区间计入 covered_intervals，避免 matched_chars 虚高为整句长度
                matcher = difflib.SequenceMatcher(None, sent_norm, entry.norm_text, autojunk=False)
                mblocks = [mb for mb in matcher.get_matching_blocks() if mb.size >= 2]
                if not mblocks:
                    continue

                cluster: List[difflib.Match] = []
                cluster_chars = 0
                for i_mb in range(len(mblocks)):
                    t_limit = mblocks[i_mb].b + max_t_window
                    cur_cluster: List[difflib.Match] = []
                    cur_chars = 0
                    for j_mb in range(i_mb, len(mblocks)):
                        if mblocks[j_mb].b + mblocks[j_mb].size <= t_limit:
                            cur_cluster.append(mblocks[j_mb])
                            cur_chars += mblocks[j_mb].size
                        else:
                            break
                    if cur_chars > cluster_chars:
                        cluster_chars = cur_chars
                        cluster = cur_cluster

                ordered_ratio = cluster_chars / max(1, sent_len)
                if cluster_chars < min_ordered_chars or ordered_ratio < 0.72:
                    continue

                score = 0.35 * bi_cont + 0.35 * tri_cont + 0.30 * ordered_ratio
                if score > best_score:
                    best_score = score
                    best_entry = eidx
                    best_bi_cont = bi_cont
                    best_tri_cont = tri_cont
                    best_ordered_ratio = ordered_ratio
                    best_local_blocks = cluster

            if best_entry is not None:
                ns, ne = norm_idxs[0], norm_idxs[-1] + 1
                sent_cov: List[Tuple[int, int]] = []
                for mb in best_local_blocks:
                    cs = ns + mb.a
                    ce = min(ne, ns + mb.a + mb.size)
                    if ce > cs:
                        sent_cov.append((cs, ce))
                actual_matched = min(ne - ns, _merged_interval_length(sent_cov))
                if actual_matched < min_ordered_chars:
                    continue
                for ni in range(ns, ne):
                    covered_norm[ni] = True
                extra_spans.append(
                    _MatchedSpan(
                        b_start=ns,
                        b_end=ne,
                        entry_idx=best_entry,
                        matched_chars=actual_matched,
                        match_type="片段近似一致",
                        similarity=round(best_score, 4),
                        detail=(
                            f"句级高重合招标原文（2-gram包含度={best_bi_cont:.1%}，"
                            f"3-gram包含度={best_tri_cont:.1%}，局部顺序重合={best_ordered_ratio:.1%}）"
                        ),
                        covered_intervals=tuple(sent_cov),
                    )
                )

        return extra_spans

    def exclude_document_text(
        self,
        doc: DocumentData,
        config: CheckConfig,
    ) -> Tuple[List[ExcludedTextItem], Dict[str, int]]:
        """对单份投标文件的正文段落执行片段级招标原文排除。

        三分支规则（防止低覆盖整段误吞投标方自有/抄袭内容）：
        1. 混合段落（剔除招标片段后剩余规范化文本 >= min_paragraph_chars）：
           仅剥离招标片段，剩余非招标正文继续参与投标方间查重；
        2. 整段排除（剩余 < min_paragraph_chars 且 招标覆盖率 >= tender_full_exclude_min_coverage，默认 70%）：
           允许整段排除（normalized_text=""、ignored_reason="与招标文件一致，已排除"、excluded_by_tender=True）；
        3. 低覆盖整段保留（剩余 < min_paragraph_chars 且 招标覆盖率 < 70%）：
           低覆盖时整段排除会把投标方自有/抄袭内容一并吞掉，宁可保留整段让两两查重判断。
           保留整段参与查重（normalized_text 保持整段规范化文本、remaining_raw_text=None、ignored_reason 不设招标排除），
           同时将命中的招标片段写入审计清单并明确标注「覆盖率不足，整段保留查重」。

        覆盖率口径：本段被招标片段覆盖的规范化字符数（区间并集，避免重叠重复计数）/ 段落规范化文本总长。
        """
        excluded_items: List[ExcludedTextItem] = []
        stats: Dict[str, int] = defaultdict(int)

        if doc.is_scanned_pdf or not self.text_entries:
            return excluded_items, dict(stats)

        min_coverage = config.ignore.tender_full_exclude_min_coverage

        for blk in doc.text_blocks:
            if blk.is_ignored or blk.is_heading:
                continue

            b_norm, raw_positions = normalize_with_map(blk.raw_text)
            if not b_norm:
                continue

            spans = self._find_exact_and_bridged_spans(b_norm, config)
            near_spans = self._find_near_sentence_spans(blk.raw_text, raw_positions, spans, config)
            if near_spans:
                spans.extend(near_spans)
                spans.sort(key=lambda sp: sp.b_start)

            if not spans:
                continue

            # 将规范化区间映射回原文字符区间（顺带吸收句尾标点，保证剩余文本干净可读）
            raw_len = len(blk.raw_text)
            raw_intervals: List[Tuple[int, int, _MatchedSpan]] = []
            for idx_sp, sp in enumerate(spans):
                rs = raw_positions[sp.b_start]
                re_idx = raw_positions[sp.b_end - 1] + 1
                next_rs = (
                    raw_positions[spans[idx_sp + 1].b_start]
                    if idx_sp + 1 < len(spans)
                    else raw_len
                )
                while re_idx < next_rs and blk.raw_text[re_idx] in _TRAILING_PUNCT_CHARS:
                    re_idx += 1
                raw_intervals.append((rs, re_idx, sp))

            # 拼接剔除招标片段后的剩余非招标原文
            kept_pieces: List[str] = []
            cursor = 0
            for rs, re_idx, _ in raw_intervals:
                if rs > cursor:
                    piece = blk.raw_text[cursor:rs].strip()
                    if piece:
                        kept_pieces.append(piece)
                cursor = max(cursor, re_idx)
            if cursor < raw_len:
                tail = blk.raw_text[cursor:].strip()
                if tail:
                    kept_pieces.append(tail)

            remaining_raw = " ".join(kept_pieces).strip()
            while remaining_raw and remaining_raw[0] in _LEADING_TRIM_CHARS:
                remaining_raw = remaining_raw[1:].strip()

            remaining_norm = normalize_text(remaining_raw, config.ignore.ignore_company_names)

            # 按区间并集计算本段招标覆盖率（避免重叠重复计数，近似句按真实有序匹配区间计）
            covered_intervals: List[Tuple[int, int]] = []
            for _, _, sp in raw_intervals:
                if sp.covered_intervals:
                    covered_intervals.extend(sp.covered_intervals)
                else:
                    covered_intervals.append((sp.b_start, sp.b_end))
            covered_norm_chars = min(len(b_norm), _merged_interval_length(covered_intervals))
            coverage_ratio = covered_norm_chars / len(b_norm) if b_norm else 0.0

            is_partial = len(remaining_norm) >= config.min_paragraph_chars
            is_full_excluded = (not is_partial) and (coverage_ratio >= min_coverage)
            is_retained_low_cov = (not is_partial) and (coverage_ratio < min_coverage)

            if is_partial:
                # 混合段落：更新参与查重的规范化文本为剩余非招标部分，继续保留在 active_text_blocks 中！
                blk.remaining_raw_text = remaining_raw
                blk.tender_excluded_chars = covered_norm_chars
                blk.normalized_text = remaining_norm
                blk.excluded_by_tender = False
                stats["招标混合段落(剔除片段保留查重)"] += 1
            elif is_full_excluded:
                # 剩余不足最小查重字数且覆盖率 >= 70%：允许整段排除，不计入重复率
                blk.remaining_raw_text = remaining_raw
                blk.tender_excluded_chars = covered_norm_chars
                blk.normalized_text = ""
                blk.ignored_reason = "与招标文件一致，已排除"
                blk.excluded_by_tender = True
                stats["与招标文件一致(整段排除)"] += 1
            else:
                # 剩余不足最小查重字数但覆盖率 < 70%：不得整段排除！
                # 低覆盖时整段排除会把投标方自有/抄袭内容一并吞掉，宁可保留整段让两两查重判断。
                if not blk.normalized_text:
                    blk.normalized_text = normalize_text(
                        blk.raw_text, config.ignore.ignore_company_names
                    )
                blk.remaining_raw_text = None
                blk.tender_excluded_chars = 0
                blk.excluded_by_tender = False
                stats["招标片段覆盖率不足(整段保留查重)"] += 1

            audit_remaining_len = (
                len(blk.normalized_text) if is_retained_low_cov else len(remaining_norm)
            )

            for rs, re_idx, sp in raw_intervals:
                entry = self.text_entries[sp.entry_idx]
                frag_raw = blk.raw_text[rs:re_idx].strip()
                frag_norm_len = sp.matched_chars if sp.covered_intervals else (sp.b_end - sp.b_start)
                if is_full_excluded and len(raw_intervals) == 1 and coverage_ratio >= 0.90:
                    display_type = "整段一致"
                else:
                    display_type = sp.match_type

                item_detail = sp.detail
                if is_retained_low_cov:
                    item_detail = (
                        f"{sp.detail}；覆盖率不足（{coverage_ratio:.1%}<{min_coverage:.0%}），整段保留查重"
                    )

                excluded_items.append(
                    ExcludedTextItem(
                        bid_doc_id=doc.doc_id,
                        bid_doc_name=doc.file_name,
                        bid_block_id=blk.block_id,
                        bid_location=blk.location,
                        tender_doc_id=entry.doc.doc_id,
                        tender_doc_name=entry.doc.file_name,
                        tender_location=entry.block.location,
                        excluded_text=frag_raw,
                        excluded_char_len=frag_norm_len,
                        match_type=display_type,
                        similarity=sp.similarity,
                        is_partial_paragraph=is_partial,
                        remaining_char_len=audit_remaining_len,
                        detail=item_detail,
                        retained_full_paragraph=is_retained_low_cov,
                        coverage_ratio=round(coverage_ratio, 4),
                    )
                )

        return excluded_items, dict(stats)

    def exclude_document_images(
        self,
        doc: DocumentData,
        bid_feature_cache: Dict[str, _ImageFeatureCache],
        config: CheckConfig,
    ) -> Tuple[List[ExcludedImageItem], Dict[str, int]]:
        """对单份投标文件的有效图片执行单张招标基准图片排除。"""
        excluded_items: List[ExcludedImageItem] = []
        stats: Dict[str, int] = defaultdict(int)

        if not self.tender_images:
            return excluded_items, dict(stats)

        for img in list(doc.active_images):
            fa = bid_feature_cache.get(img.image_id)
            if fa is None:
                continue

            best_pair = None
            best_tender_doc: Optional[DocumentData] = None
            best_tender_img: Optional[ImageItem] = None

            for t_doc, t_img in self.tender_images:
                fb = self.image_features.get(t_img.image_id)
                if fb is None:
                    continue
                pair = compare_image_pair(img, t_img, fa, fb, config)
                if pair is not None:
                    if best_pair is None or pair.similarity > best_pair.similarity:
                        best_pair = pair
                        best_tender_doc = t_doc
                        best_tender_img = t_img

            if best_pair is not None and best_tender_doc is not None and best_tender_img is not None:
                img.ignored_reason = "与招标文件一致，已排除"
                stats["与招标文件一致(图片排除)"] += 1
                excluded_items.append(
                    ExcludedImageItem(
                        bid_doc_id=doc.doc_id,
                        bid_doc_name=doc.file_name,
                        bid_image_id=img.image_id,
                        bid_location=img.location,
                        bid_size=f"{img.width}x{img.height}",
                        bid_format=img.img_format,
                        bid_sha256=img.sha256,
                        bid_phash=img.phash,
                        tender_doc_id=best_tender_doc.doc_id,
                        tender_doc_name=best_tender_doc.file_name,
                        tender_image_id=best_tender_img.image_id,
                        tender_location=best_tender_img.location,
                        match_type=_MATCH_TYPE_LABELS.get(best_pair.match_type, best_pair.match_type),
                        similarity=best_pair.similarity,
                        detail=best_pair.detail,
                    )
                )

        return excluded_items, dict(stats)
