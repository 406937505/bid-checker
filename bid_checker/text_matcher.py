"""文字规范化、忽略规则过滤、段落级完全重复与近似重复检测、多方聚合。"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Set, Tuple

from bid_checker.config import CheckConfig
from bid_checker.models import DocumentData, TextBlock, TextDuplicateGroup, TextMatchPair
from bid_checker.whitelist import text_fingerprint

# 全角/标点/空白清洗：保留中英文与数字用于比对，消除排版差异与跨格式符号差异
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")
_TOC_LINE_RE = re.compile(r"(?:\.{3,}|…{2,}|·{3,})\s*\d+\s*$")


def normalize_text(text: str, ignore_company_names: Optional[List[str]] = None) -> str:
    """文本规范化：NFKC 统一全角半角、小写化、可选剔除公司名、去空白与标点差异。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text).lower()
    if ignore_company_names:
        for name in ignore_company_names:
            clean_name = unicodedata.normalize("NFKC", name).lower().strip()
            if clean_name:
                s = s.replace(clean_name, "")
    return _NON_WORD_RE.sub("", s)


def char_ngrams(text: str, n: int) -> Set[str]:
    """生成字符 n-gram 集合（对改字、删句、调序均具备高鲁棒性）。"""
    if len(text) < n:
        return {text} if text else set()
    return {text[i : i + n] for i in range(len(text) - n + 1)}


def _ngram_metrics(grams_a: Set[str], grams_b: Set[str]) -> Tuple[int, float, float]:
    if not grams_a or not grams_b:
        return 0, 0.0, 0.0
    common = len(grams_a & grams_b)
    if common == 0:
        return 0, 0.0, 0.0
    union = len(grams_a) + len(grams_b) - common
    jaccard = common / union if union > 0 else 0.0
    containment = common / min(len(grams_a), len(grams_b))
    return common, jaccard, containment


def apply_text_ignore_rules(
    doc: DocumentData,
    config: CheckConfig,
    filter_short: bool = True,
) -> Dict[str, int]:
    """对文档段落执行忽略规则（目录、招标原文/固定条款、正则模板、可选过短段落过滤）。"""
    stats: Dict[str, int] = defaultdict(int)
    ignore = config.ignore

    # 预处理招标原文/固定条款 n-gram
    tender_grams: List[Tuple[str, Set[str]]] = []
    for t in ignore.ignore_tender_texts:
        nt = normalize_text(t, ignore.ignore_company_names)
        if len(nt) >= config.ngram_size:
            tender_grams.append((nt, char_ngrams(nt, config.ngram_size)))

    boilerplate_res = [re.compile(p) for p in ignore.ignore_boilerplate_patterns]
    in_toc_section = False

    for blk in doc.text_blocks:
        if blk.is_heading:
            stats["章节标题"] += 1
            heading_clean = re.sub(r"\s+", "", blk.raw_text)
            in_toc_section = heading_clean in ("目录", "目次", "contents")
            continue

        if blk.ignored_reason is not None:
            stats[blk.ignored_reason] += 1
            continue

        # 1. 目录过滤（仅过滤目录行，若遇到带句号的长正文段落则自动退出目录区，防止 PDF 缺标题时误吞正文）
        if ignore.ignore_toc:
            if _TOC_LINE_RE.search(blk.raw_text):
                blk.ignored_reason = "目录项"
                stats["目录项"] += 1
                continue
            if in_toc_section:
                if len(blk.raw_text) >= 45 and ("。" in blk.raw_text or "；" in blk.raw_text):
                    in_toc_section = False
                else:
                    blk.ignored_reason = "目录项"
                    stats["目录项"] += 1
                    continue

        # 2. 正则固定条款过滤
        if any(r.search(blk.raw_text) for r in boilerplate_res):
            blk.ignored_reason = "固定条款/模板"
            stats["固定条款/模板"] += 1
            continue

        # 2.5 用户白名单段落忽略（支持 SHA-256 指纹与旧版规范化文本两种形式）
        if ignore.ignore_text_fingerprints and blk.normalized_text:
            blk_fp = text_fingerprint(blk.normalized_text)
            if (
                blk.normalized_text in ignore.ignore_text_fingerprints
                or blk_fp in ignore.ignore_text_fingerprints
            ):
                blk.ignored_reason = "用户白名单忽略"
                stats["用户白名单忽略"] += 1
                continue

        # 3. 招标原文/固定条款比对过滤
        if tender_grams and len(blk.normalized_text) >= config.ngram_size:
            b_grams = char_ngrams(blk.normalized_text, config.ngram_size)
            matched_tender = False
            for t_norm, t_grams in tender_grams:
                if blk.normalized_text == t_norm or blk.normalized_text in t_norm:
                    matched_tender = True
                    break
                _, jacc, cont = _ngram_metrics(b_grams, t_grams)
                if cont >= ignore.tender_match_threshold or jacc >= ignore.tender_match_threshold:
                    matched_tender = True
                    break
            if matched_tender:
                blk.ignored_reason = "招标原文/固定条款"
                blk.excluded_by_tender = True
                stats["招标原文/固定条款"] += 1
                continue

        # 4. 过短段落（如表头、页签、单个字段）不计入正文查重
        if filter_short and blk.char_len < config.min_paragraph_chars:
            blk.ignored_reason = f"短文本(<{config.min_paragraph_chars}字)"
            stats["短文本"] += 1
            continue

    if doc.ignored_header_footer_count > 0:
        stats["页眉/页脚/页码"] += doc.ignored_header_footer_count

    return dict(stats)


def compare_text_documents(
    doc_a: DocumentData,
    doc_b: DocumentData,
    config: CheckConfig,
) -> List[TextMatchPair]:
    """比对两份文档的所有有效正文段落，返回完全重复与近似重复命中列表。"""
    if doc_a.is_scanned_pdf or doc_b.is_scanned_pdf:
        return []

    blocks_a = doc_a.active_text_blocks
    blocks_b = doc_b.active_text_blocks
    if not blocks_a or not blocks_b:
        return []

    n = config.ngram_size
    grams_a = {b.block_id: char_ngrams(b.normalized_text, n) for b in blocks_a}
    grams_b = {b.block_id: char_ngrams(b.normalized_text, n) for b in blocks_b}
    tri_a = {b.block_id: char_ngrams(b.normalized_text, 3) for b in blocks_a}
    tri_b = {b.block_id: char_ngrams(b.normalized_text, 3) for b in blocks_b}

    matches: List[TextMatchPair] = []
    for ba in blocks_a:
        ga = grams_a[ba.block_id]
        ta = tri_a[ba.block_id]
        for bb in blocks_b:
            # 完全重复：规范化文本严格相等
            if ba.normalized_text == bb.normalized_text:
                matches.append(
                    TextMatchPair(
                        doc_a=doc_a.doc_id,
                        doc_b=doc_b.doc_id,
                        block_a=ba,
                        block_b=bb,
                        match_type="exact",
                        similarity=1.0,
                        jaccard=1.0,
                        containment=1.0,
                        detail="规范化后文字完全一致",
                    )
                )
                continue

            gb = grams_b[bb.block_id]
            common, jaccard, containment = _ngram_metrics(ga, gb)
            if common < config.near_min_common_ngrams:
                continue

            common_tri = len(ta & tri_b[bb.block_id])
            if common_tri < config.near_min_common_trigrams:
                continue

            # 综合相似度兼顾整体重合度（Jaccard）与删句/截断包含度（Containment）
            score = 0.45 * jaccard + 0.55 * containment
            is_near = (
                jaccard >= config.near_jaccard_threshold
                and (
                    jaccard >= 0.35
                    or containment >= config.near_containment_threshold
                )
                and score >= config.near_min_score
            )
            if is_near:
                len_ratio = min(ba.char_len, bb.char_len) / max(ba.char_len, bb.char_len)
                if len_ratio < 0.88 and containment >= 0.50:
                    detail = (
                        f"疑似改字/删句（{n}-gram Jaccard={jaccard:.1%}，包含度={containment:.1%}，"
                        f"3-gram共享={common_tri}）"
                    )
                else:
                    detail = (
                        f"疑似改字/调序（{n}-gram Jaccard={jaccard:.1%}，包含度={containment:.1%}，"
                        f"3-gram共享={common_tri}）"
                    )
                matches.append(
                    TextMatchPair(
                        doc_a=doc_a.doc_id,
                        doc_b=doc_b.doc_id,
                        block_a=ba,
                        block_b=bb,
                        match_type="near",
                        similarity=round(score, 4),
                        jaccard=round(jaccard, 4),
                        containment=round(containment, 4),
                        detail=detail,
                    )
                )

    matches.sort(key=lambda m: (-m.similarity, m.block_a.index, m.block_b.index))
    return matches


def build_full_text_ngram_multiset(
    doc: DocumentData,
    ignore_company_names: Optional[List[str]] = None,
    n: int = 5,
) -> Optional[Counter[str]]:
    """为单份文档构建全文字符 n-gram 多重集（用于全文一致性指标）。

    口径：
    - 扫描版 PDF 或无可用文本的空文档返回 None；
    - 沿用页眉/页脚（解析阶段已过滤）与目录项忽略规则，但包含全部正文、标题、短段落与招标原文，
      严格不受招标排除（--tender / --tender-file）与用户白名单影响；
    - 使用原始 raw_text 规范化后拼接并构造字符 n-gram 多重集（Counter），保留重复段落计数。
    """
    if doc.is_scanned_pdf:
        return None
    parts: List[str] = []
    for blk in doc.text_blocks:
        if blk.ignored_reason == "目录项":
            continue
        norm = normalize_text(blk.raw_text, ignore_company_names)
        if norm:
            parts.append(norm)
    full_norm = "".join(parts)
    if not full_norm:
        return None
    if len(full_norm) < n:
        return Counter([full_norm])
    return Counter(full_norm[i : i + n] for i in range(len(full_norm) - n + 1))


def compute_full_text_similarity_from_multisets(
    counter_a: Optional[Counter[str]],
    counter_b: Optional[Counter[str]],
) -> Optional[float]:
    """基于两个字符 n-gram 多重集计算 Sørensen-Dice 系数（0.0 ~ 1.0）。

    任一方为 None 或空多重集时返回 None（不返回假 0% 或假 100%）。
    """
    if not counter_a or not counter_b:
        return None
    total_a = sum(counter_a.values())
    total_b = sum(counter_b.values())
    if total_a == 0 or total_b == 0:
        return None
    overlap = sum((counter_a & counter_b).values())
    dice = (2.0 * overlap) / float(total_a + total_b)
    return round(min(1.0, max(0.0, dice)), 6)


def compute_full_text_similarity(
    doc_a: DocumentData,
    doc_b: DocumentData,
    ignore_company_names: Optional[List[str]] = None,
    n: int = 5,
) -> Optional[float]:
    """计算两份文档之间的全文一致性（含招标原文部分，字符 n-gram 多重集 Dice 系数）。"""
    ca = build_full_text_ngram_multiset(doc_a, ignore_company_names=ignore_company_names, n=n)
    cb = build_full_text_ngram_multiset(doc_b, ignore_company_names=ignore_company_names, n=n)
    return compute_full_text_similarity_from_multisets(ca, cb)


def compute_pairwise_text_rates(
    doc_a: DocumentData,
    doc_b: DocumentData,
    matches: List[TextMatchPair],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """计算两份文档之间的文字重复率（双向覆盖率 + 对称综合文字重复率）。

    规则：
    - 任一方为扫描版 PDF 时返回 (None, None, None)，绝不伪造 0%；
    - 每个段落按其最佳命中相似度加权计入重复字数，不重复叠加。
    """
    if doc_a.is_scanned_pdf or doc_b.is_scanned_pdf:
        return None, None, None

    total_a = doc_a.active_char_count
    total_b = doc_b.active_char_count
    if total_a == 0 and total_b == 0:
        return 0.0, 0.0, 0.0

    best_a: Dict[str, float] = {}
    best_b: Dict[str, float] = {}
    for m in matches:
        aid = m.block_a.block_id
        bid = m.block_b.block_id
        if m.similarity > best_a.get(aid, 0.0):
            best_a[aid] = m.similarity
        if m.similarity > best_b.get(bid, 0.0):
            best_b[bid] = m.similarity

    matched_chars_a = sum(
        b.char_len * best_a[b.block_id]
        for b in doc_a.active_text_blocks
        if b.block_id in best_a
    )
    matched_chars_b = sum(
        b.char_len * best_b[b.block_id]
        for b in doc_b.active_text_blocks
        if b.block_id in best_b
    )

    cov_a = matched_chars_a / total_a if total_a > 0 else 0.0
    cov_b = matched_chars_b / total_b if total_b > 0 else 0.0
    sym_rate = (matched_chars_a + matched_chars_b) / (total_a + total_b) if (total_a + total_b) > 0 else 0.0
    return round(sym_rate, 4), round(cov_a, 4), round(cov_b, 4)


def group_text_matches(
    all_matches: List[TextMatchPair],
    doc_order: Dict[str, int],
) -> List[TextDuplicateGroup]:
    """将跨文档的段落重复关系按连通分量聚合为多方重复组（自动识别三方/N方共同重复）。"""
    if not all_matches:
        return []

    block_map: Dict[str, TextBlock] = {}
    adj: Dict[str, Set[str]] = defaultdict(set)
    for m in all_matches:
        block_map[m.block_a.block_id] = m.block_a
        block_map[m.block_b.block_id] = m.block_b
        adj[m.block_a.block_id].add(m.block_b.block_id)
        adj[m.block_b.block_id].add(m.block_a.block_id)

    visited: Set[str] = set()
    groups: List[TextDuplicateGroup] = []

    for start_id in block_map:
        if start_id in visited:
            continue
        comp: Set[str] = set()
        stack = [start_id]
        while stack:
            curr = stack.pop()
            if curr in visited:
                continue
            visited.add(curr)
            comp.add(curr)
            for nb in adj[curr]:
                if nb not in visited:
                    stack.append(nb)

        comp_blocks = sorted(
            [block_map[bid] for bid in comp],
            key=lambda b: (doc_order.get(b.doc_id, 999), b.index),
        )
        doc_ids = sorted(
            {b.doc_id for b in comp_blocks},
            key=lambda d: doc_order.get(d, 999),
        )
        if len(doc_ids) < 2:
            continue

        comp_pairs = [
            m for m in all_matches
            if m.block_a.block_id in comp and m.block_b.block_id in comp
        ]
        sims = [m.similarity for m in comp_pairs] or [1.0]
        match_types = {m.match_type for m in comp_pairs}
        if match_types == {"exact"}:
            g_type = "完全重复"
        elif match_types == {"near"}:
            g_type = "近似重复"
        else:
            g_type = "混合重复(含近似)"

        groups.append(
            TextDuplicateGroup(
                group_id="",
                match_type=g_type,
                doc_ids=doc_ids,
                blocks=comp_blocks,
                avg_similarity=round(sum(sims) / len(sims), 4),
                min_similarity=round(min(sims), 4),
                max_similarity=round(max(sims), 4),
                pair_matches=comp_pairs,
            )
        )

    # 优先按涉及文档数降序、相似度降序排列
    groups.sort(key=lambda g: (-len(g.doc_ids), -g.avg_similarity, g.blocks[0].index))
    for idx, g in enumerate(groups, start=1):
        g.group_id = f"TG-{idx:02d}"
    return groups


def highlight_common_spans(
    text_a: str,
    text_b: str,
    min_run: int = 3,
) -> Tuple[List[Tuple[str, bool]], List[Tuple[str, bool]]]:
    """计算两段原文中的重合片段，返回 `(片段文本, 是否高亮)` 列表，供 HTML 报告与桌面端对照高亮使用。"""
    if not text_a or not text_b:
        return ([(text_a, False)] if text_a else []), ([(text_b, False)] if text_b else [])

    matcher = difflib.SequenceMatcher(None, text_a, text_b, autojunk=False)
    blocks = [b for b in matcher.get_matching_blocks() if b.size >= min_run]

    def _build_segments(raw: str, spans: List[Tuple[int, int]]) -> List[Tuple[str, bool]]:
        segs: List[Tuple[str, bool]] = []
        cursor = 0
        for s, e in spans:
            if s > cursor:
                segs.append((raw[cursor:s], False))
            if e > s:
                segs.append((raw[s:e], True))
            cursor = max(cursor, e)
        if cursor < len(raw):
            segs.append((raw[cursor:], False))
        return segs

    spans_a = [(b.a, b.a + b.size) for b in blocks]
    spans_b = [(b.b, b.b + b.size) for b in blocks]
    return _build_segments(text_a, spans_a), _build_segments(text_b, spans_b)
