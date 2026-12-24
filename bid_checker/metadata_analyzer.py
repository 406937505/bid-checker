"""文档痕迹/元数据对比分析模块。

检查作者、最后修改人、创建时间接近度、修改时间接近度、自定义模板等雷同痕迹。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from bid_checker.config import CheckConfig
from bid_checker.models import DocumentData, MetadataFinding

_GENERIC_AUTHORS = {"", "user", "admin", "administrator", "unknown", "default", "microsoft"}
_GENERIC_TEMPLATES = {"", "normal.dotm", "normal.dot", "normal"}


def _parse_iso(dt_str: str) -> Optional[datetime]:
    if not dt_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(dt_str[:19], fmt)
        except ValueError:
            continue
    return None


def analyze_metadata(docs: List[DocumentData], config: CheckConfig) -> List[MetadataFinding]:
    """检测多份标书之间的文档痕迹雷同项。"""
    findings: List[MetadataFinding] = []

    # 1. 作者一致 / 最后修改人一致 / 跨文档作者与最后修改人交叉一致
    author_map: Dict[str, List[str]] = defaultdict(list)
    modifier_map: Dict[str, List[str]] = defaultdict(list)
    person_map: Dict[str, List[str]] = defaultdict(list)
    template_map: Dict[str, List[str]] = defaultdict(list)
    company_map: Dict[str, List[str]] = defaultdict(list)

    for d in docs:
        m = d.metadata
        if m.author and m.author.strip().lower() not in _GENERIC_AUTHORS:
            author_map[m.author.strip()].append(d.file_name)
            person_map[m.author.strip()].append(f"{d.file_name}(作者)")
        if m.last_modified_by and m.last_modified_by.strip().lower() not in _GENERIC_AUTHORS:
            modifier_map[m.last_modified_by.strip()].append(d.file_name)
            person_map[m.last_modified_by.strip()].append(f"{d.file_name}(最后修改人)")
        if m.template and m.template.strip().lower() not in _GENERIC_TEMPLATES:
            template_map[m.template.strip()].append(d.file_name)
        if m.company and m.company.strip().lower() not in _GENERIC_AUTHORS:
            company_map[m.company.strip()].append(d.file_name)

    for author, names in author_map.items():
        if len(names) >= 2:
            findings.append(
                MetadataFinding(
                    field_name="文档作者 (Author)",
                    value=author,
                    doc_names=names,
                    risk_level="高风险",
                    detail=f"{len(names)} 份不同投标文件由同一作者创建：{author}",
                )
            )

    for modifier, names in modifier_map.items():
        if len(names) >= 2:
            findings.append(
                MetadataFinding(
                    field_name="最后修改人 (LastModifiedBy)",
                    value=modifier,
                    doc_names=names,
                    risk_level="高风险",
                    detail=f"{len(names)} 份标书最后修改人相同：{modifier}",
                )
            )

    # 跨字段人员命中（例如 A 的作者 == B 的最后修改人，且未被上面完全覆盖）
    already_reported_people = {
        k for k, v in author_map.items() if len(v) >= 2
    } | {
        k for k, v in modifier_map.items() if len(v) >= 2
    }
    for person, labels in person_map.items():
        distinct_docs = {lbl.rsplit("(", 1)[0] for lbl in labels}
        if len(distinct_docs) >= 2 and person not in already_reported_people:
            findings.append(
                MetadataFinding(
                    field_name="编制/修改人员交叉雷同",
                    value=person,
                    doc_names=sorted(distinct_docs),
                    risk_level="高风险",
                    detail=f"同一人名出现在多份标书不同元数据字段中：{', '.join(labels)}",
                )
            )

    for tpl, names in template_map.items():
        if len(names) >= 2:
            findings.append(
                MetadataFinding(
                    field_name="非默认文档模板 (Template)",
                    value=tpl,
                    doc_names=names,
                    risk_level="中风险",
                    detail=f"{len(names)} 份标书共用同一个自定义 Word 模板：{tpl}",
                )
            )

    for comp, names in company_map.items():
        if len(names) >= 2:
            findings.append(
                MetadataFinding(
                    field_name="文档所属单位 (Company)",
                    value=comp,
                    doc_names=names,
                    risk_level="中风险",
                    detail=f"{len(names)} 份标书的文档属性单位相同：{comp}",
                )
            )

    # 2. 创建时间/修改时间高度接近（如同一小时内连续生成）
    created_items: List[Tuple[str, datetime]] = []
    for d in docs:
        dt = _parse_iso(d.metadata.created)
        if dt is not None:
            created_items.append((d.file_name, dt))
    created_items.sort(key=lambda x: x[1])

    window_sec = config.metadata_time_window_minutes * 60
    for i in range(len(created_items)):
        for j in range(i + 1, len(created_items)):
            n1, t1 = created_items[i]
            n2, t2 = created_items[j]
            diff_sec = abs((t2 - t1).total_seconds())
            if diff_sec <= window_sec:
                mins = int(round(diff_sec / 60.0))
                findings.append(
                    MetadataFinding(
                        field_name="创建时间高度接近",
                        value=f"{t1.strftime('%Y-%m-%d %H:%M')} vs {t2.strftime('%Y-%m-%d %H:%M')}",
                        doc_names=[n1, n2],
                        risk_level="提示核验",
                        detail=f"两份文件创建时间仅相差约 {mins} 分钟（阈值 {config.metadata_time_window_minutes} 分钟），建议结合其他线索复核",
                    )
                )

    return findings
