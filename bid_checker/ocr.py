"""可插拔的离线证书 OCR 接口、RapidOCR 离线实现与证书编号解析器。

设计原则：
- 全程离线运行，不调用任何云端 API，不联网下载模型；
- 首选内置 `rapidocr-onnxruntime`（基于 PP-OCRv4 ONNX，模型文件随 Python 包/程序分发，适配 Windows 免安装）；
- 若 RapidOCR 与 Tesseract 均不可用，明确返回 `DisabledOCRBackend`，并在界面与报告中如实标注
  「OCR 未启用」，绝不伪造识别结果。
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image


@dataclass
class OCRResult:
    """单张图片的 OCR 识别结果。"""

    enabled: bool
    engine_name: str
    text: str = ""
    status: str = ""


@dataclass
class CertificateInfo:
    """从证书文本中提取的结构化关键信息。"""

    cert_numbers: List[str] = field(default_factory=list)
    company_name: str = ""
    expiry_date: str = ""


class OCRBackend(ABC):
    """离线 OCR 引擎抽象基类。"""

    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def is_available(self) -> bool:
        raise NotImplementedError

    @property
    @abstractmethod
    def status_message(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def recognize(self, image_bytes: bytes) -> OCRResult:
        raise NotImplementedError


class DisabledOCRBackend(OCRBackend):
    """无可用离线 OCR 引擎时的显式降级实现（绝不伪造结果）。"""

    def __init__(
        self,
        reason: str = "未检测到可用离线 OCR 引擎（rapidocr-onnxruntime 与 tesseract 均不可用）",
    ) -> None:
        self._reason = reason

    @property
    def name(self) -> str:
        return "disabled"

    def is_available(self) -> bool:
        return False

    @property
    def status_message(self) -> str:
        return f"OCR 未启用（{self._reason}）"

    def recognize(self, image_bytes: bytes) -> OCRResult:
        return OCRResult(
            enabled=False,
            engine_name=self.name,
            text="",
            status=self.status_message,
        )


def _decode_bgr_for_ocr(image_bytes: bytes) -> Optional[np.ndarray]:
    """将图片原始字节解码为白底 BGR numpy 数组，兼容 PNG 透明通道与 JPEG。"""
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg.convert("RGB")
            else:
                rgb = im.convert("RGB")
            arr = np.asarray(rgb, dtype=np.uint8)
            return arr[:, :, ::-1].copy()
    except Exception:
        return None


def _resolve_bundled_rapidocr_models(models_dir: Optional[str] = None) -> Dict[str, str]:
    """定位随程序或包分发的 RapidOCR ONNX 模型文件（兼容 Windows PyInstaller 打包）。"""
    candidate_dirs: List[str] = []
    if models_dir is not None:
        # 显式指定模型目录时严格只在该目录查找，便于验证模型缺失降级行为与指定离线目录
        candidate_dirs.append(models_dir)
    else:
        # PyInstaller 冻结运行环境优先查找 _MEIPASS 下随包分发的模型目录
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate_dirs.append(os.path.join(meipass, "rapidocr_onnxruntime", "models"))
            candidate_dirs.append(os.path.join(meipass, "models"))
        try:
            import rapidocr_onnxruntime  # type: ignore

            pkg_dir = os.path.dirname(os.path.abspath(rapidocr_onnxruntime.__file__))
            candidate_dirs.append(os.path.join(pkg_dir, "models"))
        except Exception:
            pass

    expected = {
        "det_model_path": "ch_PP-OCRv4_det_infer.onnx",
        "rec_model_path": "ch_PP-OCRv4_rec_infer.onnx",
        "cls_model_path": "ch_ppocr_mobile_v2.0_cls_infer.onnx",
    }
    for d in candidate_dirs:
        if not d or not os.path.isdir(d):
            continue
        resolved = {k: os.path.join(d, fname) for k, fname in expected.items()}
        if all(os.path.isfile(p) for p in resolved.values()):
            return resolved
    return {}


_RAPIDOCR_SESSION_CACHE: Dict[Tuple[str, str, str], object] = {}
_RAPIDOCR_LOCK = threading.Lock()


class RapidOCRBackend(OCRBackend):
    """基于 rapidocr-onnxruntime (PP-OCRv4 ONNX) 的纯离线 OCR 后端。

    特点：
    - 模型文件随 Python 包/可执行目录分发（约 15.4 MB），零外部软件安装、零联网下载；
    - 支持 Windows 免安装打包（自动识别 PyInstaller `_MEIPASS` 或自定义 `models_dir`）；
    - 当依赖缺失、模型损坏或目录不存在时显式降级为不可用，绝不伪造识别结果。
    """

    def __init__(
        self,
        models_dir: Optional[str] = None,
        min_score: float = 0.50,
        use_cache: bool = True,
    ) -> None:
        self._models_dir = models_dir
        self._min_score = min_score
        self._use_cache = use_cache
        self._cache: "OrderedDict[str, OCRResult]" = OrderedDict()
        self._max_cache_items = 256
        self._available = False
        self._init_error = ""
        self._model_paths: Dict[str, str] = {}
        self._engine: Optional[object] = None

        self._probe_availability()

    def _probe_availability(self) -> None:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception as exc:
            self._available = False
            self._init_error = f"未安装 rapidocr-onnxruntime（{exc}）"
            return

        if self._models_dir is not None:
            resolved = _resolve_bundled_rapidocr_models(self._models_dir)
            if not resolved:
                self._available = False
                self._init_error = f"指定模型目录缺少 RapidOCR ONNX 模型文件（{self._models_dir}）"
                return
            self._model_paths = resolved
        else:
            resolved = _resolve_bundled_rapidocr_models(None)
            if not resolved:
                self._available = False
                self._init_error = "未找到随包分发的 RapidOCR ONNX 模型文件"
                return
            self._model_paths = resolved

        self._available = True

    def _get_engine(self):
        if not self._available:
            return None
        if self._engine is not None:
            return self._engine
        key = (
            self._model_paths.get("det_model_path", ""),
            self._model_paths.get("rec_model_path", ""),
            self._model_paths.get("cls_model_path", ""),
        )
        with _RAPIDOCR_LOCK:
            cached = _RAPIDOCR_SESSION_CACHE.get(key)
            if cached is not None:
                self._engine = cached
                return self._engine
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                engine = RapidOCR(
                    det_model_path=key[0],
                    rec_model_path=key[1],
                    cls_model_path=key[2],
                )
                _RAPIDOCR_SESSION_CACHE[key] = engine
                self._engine = engine
                return self._engine
            except Exception as exc:
                self._available = False
                self._init_error = f"RapidOCR 初始化失败（{exc}）"
                return None

    @property
    def name(self) -> str:
        return "rapidocr-onnxruntime"

    def is_available(self) -> bool:
        return self._available

    @property
    def status_message(self) -> str:
        if self._available:
            model_dir = os.path.dirname(self._model_paths.get("rec_model_path", ""))
            return f"已启用本地 RapidOCR（PP-OCRv4 ONNX 离线模型，目录：{model_dir}）"
        return f"OCR 未启用（{self._init_error or 'RapidOCR 不可用'}）"

    def recognize(self, image_bytes: bytes) -> OCRResult:
        if not self._available:
            return OCRResult(
                enabled=False,
                engine_name=self.name,
                text="",
                status=self.status_message,
            )

        sha = hashlib.sha256(image_bytes).hexdigest() if self._use_cache else ""
        if self._use_cache and sha in self._cache:
            self._cache.move_to_end(sha)
            return self._cache[sha]

        engine = self._get_engine()
        if engine is None:
            return OCRResult(
                enabled=False,
                engine_name=self.name,
                text="",
                status=self.status_message,
            )

        img_bgr = _decode_bgr_for_ocr(image_bytes)
        if img_bgr is None:
            return OCRResult(
                enabled=True,
                engine_name=self.name,
                text="",
                status="图片无法解码，跳过 OCR",
            )

        try:
            with _RAPIDOCR_LOCK:
                raw_res, _ = engine(img_bgr)
            lines: List[str] = []
            if raw_res:
                for item in raw_res:
                    if not item or len(item) < 3:
                        continue
                    txt = str(item[1]).strip()
                    try:
                        score = float(item[2])
                    except Exception:
                        score = 1.0
                    if txt and score >= self._min_score:
                        lines.append(txt)
            full_text = "\n".join(lines).strip()
            result = OCRResult(
                enabled=True,
                engine_name=self.name,
                text=full_text,
                status="已识别" if full_text else "未识别到有效文字",
            )
        except Exception as exc:
            result = OCRResult(
                enabled=False,
                engine_name=self.name,
                text="",
                status=f"OCR 执行失败（{exc}）",
            )

        if self._use_cache and sha and result.enabled:
            self._cache[sha] = result
            if len(self._cache) > self._max_cache_items:
                self._cache.popitem(last=False)
        return result


class TesseractCLIOCRBackend(OCRBackend):
    """基于本地 tesseract 命令行的离线 OCR 实现（作为备选离线后端）。"""

    def __init__(self, binary_path: Optional[str] = None, lang: str = "chi_sim+eng") -> None:
        self._binary = binary_path or shutil.which("tesseract")
        self._lang = lang

    @property
    def name(self) -> str:
        return "tesseract-cli"

    def is_available(self) -> bool:
        return bool(self._binary and os.path.exists(self._binary))

    @property
    def status_message(self) -> str:
        if self.is_available():
            return f"已启用本地 Tesseract OCR（{self._binary}，语言：{self._lang}）"
        return "OCR 未启用（未找到 tesseract 可执行文件）"

    def recognize(self, image_bytes: bytes) -> OCRResult:
        if not self.is_available() or not self._binary:
            return OCRResult(
                enabled=False,
                engine_name=self.name,
                text="",
                status="OCR 未启用（未找到 tesseract）",
            )
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                tmp.write(image_bytes)
                tmp_path = tmp.name
            proc = subprocess.run(
                [self._binary, tmp_path, "stdout", "-l", self._lang, "--psm", "6"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=15,
                check=False,
            )
            if proc.returncode != 0:
                proc_eng = subprocess.run(
                    [self._binary, tmp_path, "stdout", "-l", "eng", "--psm", "6"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=15,
                    check=False,
                )
                text = proc_eng.stdout.decode("utf-8", errors="ignore").strip()
                return OCRResult(
                    enabled=True,
                    engine_name=self.name,
                    text=text,
                    status="已识别（降级为英文数字模式 eng）",
                )
            text = proc.stdout.decode("utf-8", errors="ignore").strip()
            return OCRResult(
                enabled=True,
                engine_name=self.name,
                text=text,
                status="已识别",
            )
        except Exception as exc:
            return OCRResult(
                enabled=False,
                engine_name=self.name,
                text="",
                status=f"OCR 执行失败（{exc}）",
            )
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


def detect_default_ocr_backend(models_dir: Optional[str] = None) -> OCRBackend:
    """自动检测本机可用的离线 OCR 引擎：优先 RapidOCR，其次 Tesseract，否则显式降级。"""
    rapid = RapidOCRBackend(models_dir=models_dir)
    if rapid.is_available():
        return rapid
    tesseract = TesseractCLIOCRBackend()
    if tesseract.is_available():
        return tesseract
    return DisabledOCRBackend(
        reason=f"RapidOCR 不可用（{rapid._init_error or '未就绪'}），且未检测到本地 tesseract"
    )


# 常见资质/认证证书编号、统一社会信用代码、有效期与公司名称正则
_CERT_NO_PATTERNS = [
    # 明确带标签的证书编号，如 证书编号：ISO9001-2024-CN-88912 / 编号: GR202311004521
    re.compile(
        r"(?:证书编号|注册号|资质编号|许可证号|登记号|证书号|编号|No\.?|Certificate\s*No\.?)\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9\-_/\.]{5,34})",
        re.IGNORECASE,
    ),
    # 18 位统一社会信用代码
    re.compile(r"(?<![A-Za-z0-9])([0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10})(?![A-Za-z0-9])"),
    # 常见体系/高企/建筑资质证书编号格式
    re.compile(
        r"(?<![A-Za-z0-9])((?:ISO\d{3,5}-[0-9A-Za-z\-]{4,24}|CNAS[A-Za-z0-9\-]{5,24}|CMA[A-Za-z0-9\-]{5,24}|GR\d{8,16}|(?:D[123]|JZ|AQ|B[12])[A-Za-z0-9\-]{6,22}))(?![A-Za-z0-9])",
        re.IGNORECASE,
    ),
]

# 排除单纯的标准号（如 ISO9001-2015 / GB/T19001-2016），防止不同公司同一标准证书误报
_STANDARD_ONLY_RE = re.compile(
    r"^(?:ISO\d{4,5}[-:]\d{4}|GB/?T?\d{4,6}[-:]\d{4})$",
    re.IGNORECASE,
)

_COMPANY_PATTERN = re.compile(
    r"(?:企业名称|获证组织|单位名称|公司名称|名称)\s*[:：]?\s*([\u4e00-\u9fa5A-Za-z0-9（）()]{4,40}(?:有限公司|有限责任公司|集团|研究院|中心|事务所))"
)

_EXPIRY_PATTERN = re.compile(
    r"(?:有效期至|有效日期|截止日期|Valid\s*Until)\s*[:：]?\s*(\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)",
    re.IGNORECASE,
)


def extract_certificate_info(ocr_text: str) -> CertificateInfo:
    """从 OCR 文本中抽取证书编号、企业名和有效期。"""
    if not ocr_text or not ocr_text.strip():
        return CertificateInfo()

    found_numbers: List[str] = []
    seen = set()
    for pattern in _CERT_NO_PATTERNS:
        for match in pattern.findall(ocr_text):
            token = match.strip().upper().rstrip(".,;:")
            if len(token) < 6 or not any(ch.isdigit() for ch in token):
                continue
            if _STANDARD_ONLY_RE.match(token):
                continue
            if token not in seen:
                seen.add(token)
                found_numbers.append(token)

    company = ""
    m_comp = _COMPANY_PATTERN.search(ocr_text)
    if m_comp:
        company = m_comp.group(1).strip()

    expiry = ""
    m_exp = _EXPIRY_PATTERN.search(ocr_text)
    if m_exp:
        expiry = m_exp.group(1).strip()

    return CertificateInfo(
        cert_numbers=found_numbers,
        company_name=company,
        expiry_date=expiry,
    )
