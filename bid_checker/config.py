"""可配置的查重阈值与忽略规则。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Set


@dataclass
class IgnoreRules:
    """文本与图片的忽略规则配置。"""

    # 文本忽略项
    ignore_toc: bool = True
    ignore_headers_footers: bool = True
    ignore_tender_texts: List[str] = field(default_factory=list)
    ignore_company_names: List[str] = field(default_factory=list)
    ignore_boilerplate_patterns: List[str] = field(default_factory=list)
    ignore_text_fingerprints: Set[str] = field(default_factory=set)
    tender_match_threshold: float = 0.72
    # 招标基准文件片段级排除参数
    tender_min_segment_chars: int = 18
    tender_seed_ngram: int = 10
    tender_bridge_max_gap_chars: int = 4
    tender_sentence_containment_threshold: float = 0.80
    tender_sentence_trigram_threshold: float = 0.65
    # 整段排除最小招标覆盖率门槛（区间并集覆盖规范化字数 / 段落规范化总字数）
    # 低于该覆盖率时即使剔除后剩余不足 min_paragraph_chars 也不得整段排除，防止吞掉投标方自有/抄袭内容
    tender_full_exclude_min_coverage: float = 0.70

    # 图片忽略项
    min_image_width: int = 80
    min_image_height: int = 80
    min_image_area: int = 10000
    ignore_image_sha256: Set[str] = field(default_factory=set)
    ignore_image_phashes: Set[str] = field(default_factory=set)
    ignore_repeated_in_doc_min_count: int = 4


@dataclass
class CheckConfig:
    """查重引擎核心参数配置。"""

    # 文字查重参数（默认字符 2-gram 为主、3-gram 复核，兼顾改字/删句/调序且防同领域短语误报）
    min_paragraph_chars: int = 25
    ngram_size: int = 2
    near_jaccard_threshold: float = 0.24
    near_containment_threshold: float = 0.42
    near_min_common_ngrams: int = 18
    near_min_common_trigrams: int = 10
    near_min_score: float = 0.35

    # 全文一致性（含招标原文，字符 n-gram 多重集 Dice 系数）参数
    full_text_ngram_size: int = 5
    full_text_warn_threshold: float = 0.95

    # 图片查重参数（三级匹配：精确哈希 -> 感知哈希+结构相关性 -> 局部特征RANSAC+重叠NCC）
    phash_max_distance: int = 10
    dhash_max_distance: int = 12
    global_min_gray_ncc: float = 0.72

    # 裁剪/缩放/水印的局部特征匹配参数
    feature_ratio_test: float = 0.75
    feature_min_good_matches: int = 18
    feature_min_inliers: int = 14
    feature_min_inlier_ratio: float = 0.22
    feature_min_bbox_coverage: float = 0.14
    feature_min_overlap_ncc: float = 0.65
    feature_max_scale_ratio: float = 4.0
    feature_max_rotation_deg: float = 12.0

    # 文档痕迹雷同判定参数
    metadata_time_window_minutes: int = 60

    # 忽略规则
    ignore: IgnoreRules = field(default_factory=IgnoreRules)
