"""标书查重引擎核心数据结构定义。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class DocumentMetadata:
    """文档痕迹/元数据。"""

    author: str = ""
    last_modified_by: str = ""
    created: str = ""
    modified: str = ""
    template: str = ""
    application: str = ""
    company: str = ""
    producer: str = ""
    title: str = ""
    subject: str = ""
    revision: str = ""

    def as_dict(self) -> Dict[str, str]:
        return {
            "author": self.author,
            "last_modified_by": self.last_modified_by,
            "created": self.created,
            "modified": self.modified,
            "template": self.template,
            "application": self.application,
            "company": self.company,
            "producer": self.producer,
            "title": self.title,
            "subject": self.subject,
            "revision": self.revision,
        }


@dataclass
class TextBlock:
    """抽取出的段落级文本单元。"""

    block_id: str
    doc_id: str
    doc_name: str
    index: int
    raw_text: str
    normalized_text: str
    location: str
    section: str = ""
    page: Optional[int] = None
    is_heading: bool = False
    ignored_reason: Optional[str] = None
    remaining_raw_text: Optional[str] = None
    tender_excluded_chars: int = 0
    excluded_by_tender: bool = False

    @property
    def is_ignored(self) -> bool:
        return self.ignored_reason is not None

    @property
    def char_len(self) -> int:
        return len(self.normalized_text)

    @property
    def check_raw_text(self) -> str:
        """用于展示与复核的实际参与查重文本（混合段落排除招标片段后返回剩余部分）。"""
        return self.remaining_raw_text if self.remaining_raw_text is not None else self.raw_text


@dataclass
class ImageItem:
    """抽取出的图片单元。"""

    image_id: str
    doc_id: str
    doc_name: str
    index: int
    location: str
    section: str = ""
    page: Optional[int] = None
    width: int = 0
    height: int = 0
    img_format: str = ""
    sha256: str = ""
    phash: str = ""
    dhash: str = ""
    raw_bytes: bytes = field(default=b"", repr=False)
    ignored_reason: Optional[str] = None
    ocr_text: str = ""
    ocr_status: str = ""
    cert_numbers: List[str] = field(default_factory=list)
    cert_company: str = ""
    cert_expiry: str = ""

    @property
    def is_ignored(self) -> bool:
        return self.ignored_reason is not None


@dataclass
class DocumentData:
    """单个标书文档的解析结果。"""

    doc_id: str
    file_path: str
    file_name: str
    file_type: str  # "docx" or "pdf"
    page_count: Optional[int] = None
    is_scanned_pdf: bool = False
    warnings: List[str] = field(default_factory=list)
    metadata: DocumentMetadata = field(default_factory=DocumentMetadata)
    text_blocks: List[TextBlock] = field(default_factory=list)
    images: List[ImageItem] = field(default_factory=list)
    ignored_header_footer_count: int = 0

    @property
    def active_text_blocks(self) -> List[TextBlock]:
        return [b for b in self.text_blocks if not b.is_ignored]

    @property
    def active_images(self) -> List[ImageItem]:
        return [img for img in self.images if not img.is_ignored]

    @property
    def active_char_count(self) -> int:
        return sum(b.char_len for b in self.active_text_blocks)

    @property
    def total_paragraph_count(self) -> int:
        """全文段落数：抽取出的正文段落总数（不含章节标题与页眉页脚，含目录/短文本/招标排除/白名单等被忽略段）。"""
        return sum(1 for b in self.text_blocks if not b.is_heading)

    @property
    def active_paragraph_count(self) -> int:
        """参与查重段落数：实际进入两两文字查重及重复率分母的有效段落数（等于 len(active_text_blocks)）。"""
        return len(self.active_text_blocks)

    @property
    def tender_excluded_paragraph_count(self) -> int:
        """招标已排除段落数：因与招标基准一致而被整段排除的段落数（不含片段级保留查重的混合段及低覆盖整段保留段）。"""
        return sum(1 for b in self.text_blocks if b.excluded_by_tender)


@dataclass
class TextMatchPair:
    """两份文档之间的单条文本重复命中。"""

    doc_a: str
    doc_b: str
    block_a: TextBlock
    block_b: TextBlock
    match_type: str  # "exact" | "near"
    similarity: float
    jaccard: float
    containment: float
    detail: str = ""


@dataclass
class TextDuplicateGroup:
    """跨多份文档（>=2 份）聚合后的文本重复组。"""

    group_id: str
    match_type: str  # "完全重复" | "近似重复" | "混合(含近似)"
    doc_ids: List[str]
    blocks: List[TextBlock]
    avg_similarity: float
    min_similarity: float
    max_similarity: float
    pair_matches: List[TextMatchPair] = field(default_factory=list)


@dataclass
class ImageMatchPair:
    """两份文档之间的单对图片重复命中。"""

    doc_a: str
    doc_b: str
    image_a: ImageItem
    image_b: ImageItem
    match_type: str  # "exact" | "perceptual" | "cropped_or_partial" | "cert_number"
    similarity: float
    phash_distance: int
    dhash_distance: int
    gray_ncc: float
    feature_inliers: int = 0
    overlap_ncc: float = 0.0
    matched_cert_numbers: List[str] = field(default_factory=list)
    detail: str = ""


@dataclass
class ImageDuplicateGroup:
    """跨多份文档的图片重复组（可用于并排缩略图展示与风险标注）。"""

    group_id: str
    doc_ids: List[str]
    images: List[ImageItem]
    match_types: List[str]
    avg_similarity: float
    min_similarity: float
    max_similarity: float
    risk_level: str  # "高风险" | "中风险" | "提示核验"
    risk_reason: str
    matched_cert_numbers: List[str] = field(default_factory=list)
    pair_matches: List[ImageMatchPair] = field(default_factory=list)


@dataclass
class PairwiseSummary:
    """任意两份文档之间的分项查重统计（文字与图片严格分开计算）。"""

    doc_a_id: str
    doc_b_id: str
    doc_a_name: str
    doc_b_name: str
    text_dup_rate: Optional[float]  # 任一方为扫描版 PDF 时为 None
    text_coverage_a_in_b: Optional[float]
    text_coverage_b_in_a: Optional[float]
    exact_text_matches: int
    near_text_matches: int
    image_match_pairs: int
    image_match_groups: int
    text_matches: List[TextMatchPair] = field(default_factory=list)
    image_matches: List[ImageMatchPair] = field(default_factory=list)
    note: str = ""
    full_text_similarity: Optional[float] = None  # 全文一致性（含招标原文，字符 n-gram 多重集 Dice；扫描件/空文档为 None）


@dataclass
class MetadataFinding:
    """文档痕迹雷同项。"""

    field_name: str
    value: str
    doc_names: List[str]
    risk_level: str
    detail: str


@dataclass
class ExcludedTextItem:
    """因与招标基准文件一致而被排除的文字片段（供展开审计核对）。"""

    bid_doc_id: str
    bid_doc_name: str
    bid_block_id: str
    bid_location: str
    tender_doc_id: str
    tender_doc_name: str
    tender_location: str
    excluded_text: str
    excluded_char_len: int
    match_type: str  # "整段一致" | "片段一致" | "片段近似一致"
    similarity: float
    is_partial_paragraph: bool = False
    remaining_char_len: int = 0
    detail: str = ""
    retained_full_paragraph: bool = False  # 覆盖率不足门槛（<70%），整段保留参与查重
    coverage_ratio: float = 0.0  # 本段被招标片段覆盖的规范化字符比例（区间并集）


@dataclass
class ExcludedImageItem:
    """因与招标基准文件一致而被排除的单张图片（供展开审计核对）。"""

    bid_doc_id: str
    bid_doc_name: str
    bid_image_id: str
    bid_location: str
    bid_size: str
    bid_format: str
    bid_sha256: str
    bid_phash: str
    tender_doc_id: str
    tender_doc_name: str
    tender_image_id: str
    tender_location: str
    match_type: str
    similarity: float
    detail: str = ""


@dataclass
class TenderExclusionSummary:
    """招标基准文件排除汇总（独立基准，不计入投标方与两两矩阵）。"""

    tender_documents: List[DocumentData] = field(default_factory=list)
    excluded_text_items: List[ExcludedTextItem] = field(default_factory=list)
    excluded_image_items: List[ExcludedImageItem] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return len(self.tender_documents) > 0

    @property
    def excluded_text_segment_count(self) -> int:
        return len(self.excluded_text_items)

    @property
    def excluded_text_char_count(self) -> int:
        return sum(item.excluded_char_len for item in self.excluded_text_items)

    @property
    def excluded_image_count(self) -> int:
        return len(self.excluded_image_items)

    @property
    def partial_paragraph_count(self) -> int:
        return len({item.bid_block_id for item in self.excluded_text_items if item.is_partial_paragraph})

    @property
    def full_excluded_paragraph_count(self) -> int:
        """因与招标基准一致被整段排除的去重段落数（不含混合段落与低覆盖整段保留段落）。"""
        return len(
            {
                item.bid_block_id
                for item in self.excluded_text_items
                if not item.is_partial_paragraph and not item.retained_full_paragraph
            }
        )

    @property
    def retained_low_coverage_paragraph_count(self) -> int:
        """命中招标片段但因覆盖率不足门槛而整段保留参与查重的去重段落数。"""
        return len({item.bid_block_id for item in self.excluded_text_items if item.retained_full_paragraph})


@dataclass
class CheckReport:
    """完整查重报告数据对象（报告渲染与后续 PySide6 UI 共用）。"""

    mode: str  # "pair" | "multi"
    generated_at: str
    documents: List[DocumentData]
    pairwise_summaries: List[PairwiseSummary]
    text_matrix: Dict[Tuple[str, str], Optional[float]]
    image_pair_matrix: Dict[Tuple[str, str], int]
    all_text_groups: List[TextDuplicateGroup]
    common_text_groups: List[TextDuplicateGroup]  # >=3 方共同重复文字段落
    all_image_groups: List[ImageDuplicateGroup]
    common_image_groups: List[ImageDuplicateGroup]  # >=3 方共同重复图片组
    metadata_findings: List[MetadataFinding]
    ocr_enabled: bool
    ocr_engine_name: str
    ocr_status_message: str
    ignore_summary: Dict[str, object]
    warnings: List[str] = field(default_factory=list)
    tender_exclusion: TenderExclusionSummary = field(default_factory=TenderExclusionSummary)
    full_text_matrix: Dict[Tuple[str, str], Optional[float]] = field(default_factory=dict)
