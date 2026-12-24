"""用户白名单本地持久化模块（跨平台用户目录，隐私优先）。

隐私与安全原则：
- 默认存储于用户主目录下 `~/.bid-checker/whitelist.json`（Windows 对应 `%USERPROFILE%\\.bid-checker\\whitelist.json`），
  通过 `pathlib.Path.home()` 实现跨平台路径解析；
- 段落白名单仅存储规范化文本的 SHA-256 指纹、字数与必要的短标识（不含标书正文全文）；
- 图片白名单仅存储图片 SHA-256 / pHash 指纹与必要的短标识（不含图片二进制内容与 OCR 全文）；
- 配置文件缺失、空文件、JSON 损坏或结构异常时均安全降级为空白名单并记录中文警告，绝不崩溃。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple, Union

WHITELIST_SCHEMA_VERSION = 1
WHITELIST_ENV_VAR = "BID_CHECKER_WHITELIST_PATH"
_MAX_LABEL_LEN = 120


def text_fingerprint(normalized_text: str) -> str:
    """对规范化后的段落文本计算稳定 SHA-256 哈希指纹（64 位小写十六进制）。"""
    if not normalized_text:
        return ""
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


def is_sha256_hex(value: str) -> bool:
    """判断字符串是否为合法的 64 位十六进制 SHA-256 摘要。"""
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
        return True
    except ValueError:
        return False


def default_whitelist_path() -> Path:
    """返回默认白名单配置文件路径（支持环境变量覆盖，默认 `~/.bid-checker/whitelist.json`）。"""
    env_override = os.environ.get(WHITELIST_ENV_VAR, "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return Path.home() / ".bid-checker" / "whitelist.json"


def _sanitize_short_label(label: str, fallback: str) -> str:
    """将展示标识裁剪为安全短文本，防止意外写入长段标书正文。"""
    cleaned = " ".join((label or "").split()).strip()
    if not cleaned:
        return fallback
    if len(cleaned) > _MAX_LABEL_LEN:
        return cleaned[: _MAX_LABEL_LEN - 1] + "…"
    return cleaned


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class TextWhitelistEntry:
    """单条持久化段落白名单记录（仅存哈希指纹与短标识，不存原文）。"""

    fingerprint: str
    label: str
    char_len: int = 0
    added_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, object]:
        return {
            "fingerprint": self.fingerprint,
            "char_len": int(self.char_len),
            "label": self.label,
            "added_at": self.added_at,
        }


@dataclass
class ImageWhitelistEntry:
    """单条持久化图片/图片组白名单记录（仅存哈希与短标识，不存图片数据）。"""

    rule_id: str
    sha256: List[str] = field(default_factory=list)
    phash: List[str] = field(default_factory=list)
    label: str = ""
    added_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, object]:
        return {
            "rule_id": self.rule_id,
            "sha256": sorted(set(self.sha256)),
            "phash": sorted(set(self.phash)),
            "label": self.label,
            "added_at": self.added_at,
        }


class WhitelistStore:
    """跨平台用户白名单持久化仓库。"""

    def __init__(
        self,
        path: Optional[Union[str, Path]] = None,
        texts: Optional[Dict[str, TextWhitelistEntry]] = None,
        images: Optional[Dict[str, ImageWhitelistEntry]] = None,
        load_warning: str = "",
    ) -> None:
        self.path: Path = Path(path).expanduser() if path is not None else default_whitelist_path()
        self.texts: Dict[str, TextWhitelistEntry] = dict(texts or {})
        self.images: Dict[str, ImageWhitelistEntry] = dict(images or {})
        self.load_warning: str = load_warning

    @classmethod
    def load(cls, path: Optional[Union[str, Path]] = None) -> "WhitelistStore":
        """从本地 JSON 配置文件加载白名单；文件不存在或损坏时绝不崩溃。"""
        target = Path(path).expanduser() if path is not None else default_whitelist_path()
        if not target.exists():
            return cls(path=target)

        if target.is_dir():
            return cls(
                path=target,
                load_warning=f"白名单配置路径是目录而非文件（{target}），已以空白名单启动。",
            )

        try:
            raw_text = target.read_text(encoding="utf-8")
        except Exception as exc:
            return cls(
                path=target,
                load_warning=f"无法读取白名单配置文件（{exc}），已忽略损坏配置并以空白名单启动。",
            )

        if not raw_text.strip():
            return cls(
                path=target,
                load_warning="白名单配置文件为空，已以空白名单启动。",
            )

        try:
            data = json.loads(raw_text)
        except Exception as exc:
            return cls(
                path=target,
                load_warning=f"白名单配置文件 JSON 格式损坏（{exc}），已忽略损坏配置并以空白名单启动。",
            )

        if not isinstance(data, dict):
            return cls(
                path=target,
                load_warning="白名单配置文件根结构无效（非 JSON 对象），已忽略损坏配置并以空白名单启动。",
            )

        warnings: List[str] = []
        texts: Dict[str, TextWhitelistEntry] = {}
        images: Dict[str, ImageWhitelistEntry] = {}

        raw_texts = data.get("texts", {})
        if isinstance(raw_texts, dict):
            for key, entry in raw_texts.items():
                if not isinstance(entry, dict):
                    warnings.append("跳过格式损坏的段落白名单项")
                    continue
                fp = str(entry.get("fingerprint") or key or "").strip().lower()
                if not is_sha256_hex(fp):
                    warnings.append("跳过无效指纹的段落白名单项")
                    continue
                raw_len = entry.get("char_len", 0)
                try:
                    char_len = max(0, int(raw_len))
                except (TypeError, ValueError):
                    char_len = 0
                label = _sanitize_short_label(
                    str(entry.get("label") or ""),
                    fallback=f"[段落] 指纹 #{fp[:10]}",
                )
                added_at = str(entry.get("added_at") or _now_iso())
                texts[fp] = TextWhitelistEntry(
                    fingerprint=fp,
                    label=label,
                    char_len=char_len,
                    added_at=added_at,
                )
        elif raw_texts is not None:
            warnings.append("段落白名单字段格式损坏，已跳过")

        raw_images = data.get("images", {})
        if isinstance(raw_images, dict):
            for key, entry in raw_images.items():
                if not isinstance(entry, dict):
                    warnings.append("跳过格式损坏的图片白名单项")
                    continue
                rule_id = str(entry.get("rule_id") or key or "").strip()
                if not rule_id:
                    warnings.append("跳过缺少标识的图片白名单项")
                    continue
                shas_raw = entry.get("sha256", [])
                phashes_raw = entry.get("phash", [])
                shas = (
                    sorted({str(x).strip().lower() for x in shas_raw if isinstance(x, str) and x.strip()})
                    if isinstance(shas_raw, list)
                    else []
                )
                phashes = (
                    sorted({str(x).strip().lower() for x in phashes_raw if isinstance(x, str) and x.strip()})
                    if isinstance(phashes_raw, list)
                    else []
                )
                if not shas and not phashes:
                    warnings.append("跳过缺少哈希值的图片白名单项")
                    continue
                label = _sanitize_short_label(
                    str(entry.get("label") or ""),
                    fallback=f"[图片] {rule_id}",
                )
                added_at = str(entry.get("added_at") or _now_iso())
                images[rule_id] = ImageWhitelistEntry(
                    rule_id=rule_id,
                    sha256=shas,
                    phash=phashes,
                    label=label,
                    added_at=added_at,
                )
        elif raw_images is not None:
            warnings.append("图片白名单字段格式损坏，已跳过")

        warn_msg = "；".join(dict.fromkeys(warnings))
        if warn_msg:
            warn_msg = f"白名单配置文件存在部分损坏内容（{warn_msg}），其余有效项已加载。"
        return cls(path=target, texts=texts, images=images, load_warning=warn_msg)

    def save(self) -> Path:
        """原子写回 JSON 配置文件（自动创建父目录）。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": WHITELIST_SCHEMA_VERSION,
            "updated_at": _now_iso(),
            "privacy_note": "仅保存段落/图片哈希指纹与短标识，不保存标书正文或图片原数据。",
            "texts": {fp: entry.to_dict() for fp, entry in self.texts.items()},
            "images": {rid: entry.to_dict() for rid, entry in self.images.items()},
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)

        fd, tmp_name = tempfile.mkstemp(
            prefix=".whitelist_",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                if os.path.exists(tmp_name):
                    os.remove(tmp_name)
            except OSError:
                pass
            raise
        self.load_warning = ""
        return self.path

    def add_text(
        self,
        normalized_text: str,
        short_label: str = "",
        char_len: Optional[int] = None,
    ) -> str:
        """按规范化文本添加段落白名单（内部立即哈希，绝不落盘原文），返回 SHA-256 指纹。"""
        fp = text_fingerprint(normalized_text)
        if not fp:
            return ""
        length = char_len if char_len is not None else len(normalized_text)
        fallback = f"[段落] 指纹 #{fp[:10]}（{length} 字）"
        label = _sanitize_short_label(short_label, fallback=fallback)
        self.texts[fp] = TextWhitelistEntry(
            fingerprint=fp,
            label=label,
            char_len=length,
        )
        return fp

    def add_image(
        self,
        rule_id: str,
        sha256_values: Iterable[str],
        phash_values: Iterable[str],
        short_label: str = "",
    ) -> str:
        """添加图片或图片组白名单（仅存 SHA-256 / pHash 与短标识）。"""
        shas = sorted({str(x).strip().lower() for x in sha256_values if x and str(x).strip()})
        phashes = sorted({str(x).strip().lower() for x in phash_values if x and str(x).strip()})
        if not shas and not phashes:
            return ""
        rid = (rule_id or "").strip()
        if not rid:
            seed = shas[0][:16] if shas else phashes[0][:16]
            rid = f"IMG:{seed}"
        label = _sanitize_short_label(short_label, fallback=f"[图片] {rid}")
        self.images[rid] = ImageWhitelistEntry(
            rule_id=rid,
            sha256=shas,
            phash=phashes,
            label=label,
        )
        return rid

    def remove_text(self, fingerprint: str) -> bool:
        return self.texts.pop(fingerprint, None) is not None

    def remove_image(self, rule_id: str) -> bool:
        return self.images.pop(rule_id, None) is not None

    def clear(self, persist: bool = True) -> None:
        """清除全部白名单；若 persist=True 则同步写回空配置文件以使磁盘状态一并清空。"""
        self.texts.clear()
        self.images.clear()
        self.load_warning = ""
        if persist:
            self.save()

    @property
    def total_count(self) -> int:
        return len(self.texts) + len(self.images)

    def text_fingerprints(self) -> Set[str]:
        return set(self.texts.keys())

    def image_hashes(self) -> Tuple[Set[str], Set[str]]:
        shas: Set[str] = set()
        phashes: Set[str] = set()
        for entry in self.images.values():
            shas.update(entry.sha256)
            phashes.update(entry.phash)
        return shas, phashes

    def text_labels(self) -> Dict[str, str]:
        return {fp: entry.label for fp, entry in self.texts.items()}

    def image_labels(self) -> Dict[str, str]:
        return {rid: entry.label for rid, entry in self.images.items()}
