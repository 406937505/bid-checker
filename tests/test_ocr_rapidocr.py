"""真实 RapidOCR 离线证书编号识别与跨文件匹配测试（非 Mock）。

运行方式：
    .venv/bin/python -m unittest tests/test_ocr_rapidocr.py -v
"""

from __future__ import annotations

import io
import os
import tempfile
import unittest

import docx
from docx.shared import Inches
from PIL import Image, ImageDraw

from bid_checker.engine import BidCheckEngine
from bid_checker.ocr import (
    DisabledOCRBackend,
    RapidOCRBackend,
    detect_default_ocr_backend,
    extract_certificate_info,
)
from bid_checker.reporter import render_html_report, render_markdown_report
from scripts.generate_samples import (
    _img_to_bytes,
    _load_pil_font,
    _make_certificate_image,
    generate_all,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT_DIR, "samples")


@unittest.skipIf(
    os.environ.get("BID_CHECKER_SKIP_OCR_TESTS") == "1",
    "已通过环境变量 BID_CHECKER_SKIP_OCR_TESTS=1 跳过 OCR 测试",
)
class TestRapidOCRCertificateMatching(unittest.TestCase):
    """验证 rapidocr-onnxruntime 真实离线识别证书编号、缩放压缩鲁棒性与降级行为。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.path_a, cls.path_b, cls.path_c, cls.path_tender = generate_all(SAMPLES_DIR)

    def test_default_backend_uses_rapidocr(self) -> None:
        """默认离线 OCR 应自动选中 rapidocr-onnxruntime 且可用。"""
        backend = detect_default_ocr_backend()
        self.assertIsInstance(backend, RapidOCRBackend)
        self.assertTrue(backend.is_available())
        self.assertEqual(backend.name, "rapidocr-onnxruntime")
        self.assertIn("RapidOCR", backend.status_message)

    def test_real_rapidocr_recognizes_original_and_compressed_certificate(self) -> None:
        """真实运行 RapidOCR：原图（960x680 PNG）与 65% 缩放有损 JPEG（q=55）均能准确提取同一证书编号。"""
        backend = RapidOCRBackend(use_cache=False)
        self.assertTrue(backend.is_available())

        cert_orig = _make_certificate_image()
        orig_bytes = _img_to_bytes(cert_orig, "PNG")
        cert_scaled = cert_orig.resize(
            (int(cert_orig.width * 0.65), int(cert_orig.height * 0.65)),
            Image.LANCZOS,
        )
        comp_bytes = _img_to_bytes(cert_scaled, "JPEG", quality=55)

        res_orig = backend.recognize(orig_bytes)
        res_comp = backend.recognize(comp_bytes)

        self.assertTrue(res_orig.enabled)
        self.assertTrue(res_comp.enabled)

        info_orig = extract_certificate_info(res_orig.text)
        info_comp = extract_certificate_info(res_comp.text)

        self.assertIn("ISO9001-2024-CN-88912", info_orig.cert_numbers)
        self.assertIn("ISO9001-2024-CN-88912", info_comp.cert_numbers)
        self.assertIn("91110108MA0198245K", info_orig.cert_numbers)
        self.assertIn("91110108MA0198245K", info_comp.cert_numbers)
        self.assertEqual(info_orig.company_name, "华科建设工程集团有限公司")
        self.assertEqual(info_comp.company_name, "华科建设工程集团有限公司")
        self.assertEqual(info_orig.expiry_date, "2027-06-14")
        self.assertEqual(info_comp.expiry_date, "2027-06-14")

    def test_real_rapidocr_full_engine_cross_file_cert_matching(self) -> None:
        """全量查重（3 份混合标书 + 1 份招标基准）：真实 RapidOCR 跨文件匹配证书编号并标高风险，报告完整呈现。"""
        engine = BidCheckEngine(ocr_backend=RapidOCRBackend())
        report = engine.check_files(
            [self.path_a, self.path_b, self.path_c],
            tender_files=[self.path_tender],
        )

        self.assertTrue(report.ocr_enabled)
        self.assertEqual(report.ocr_engine_name, "rapidocr-onnxruntime")
        self.assertEqual(len(report.all_image_groups), 2)
        self.assertEqual(len(report.common_image_groups), 1)

        cert_group = report.common_image_groups[0]
        self.assertEqual(cert_group.doc_ids, ["D1", "D2", "D3"])
        self.assertEqual(cert_group.risk_level, "高风险")
        self.assertIn("ISO9001-2024-CN-88912", cert_group.matched_cert_numbers)
        self.assertIn("证书编号一致", cert_group.risk_reason)

        # 三份标书的证书图（含 C 的缩放有损 JPEG）均须独立识别出该证书编号
        self.assertEqual(len(cert_group.images), 3)
        for im in cert_group.images:
            self.assertIn("ISO9001-2024-CN-88912", im.cert_numbers)

        # Markdown 与 HTML 报告均应出现识别出的证书编号，HTML 含 Base64 缩略图
        md = render_markdown_report(report)
        self.assertIn("ISO9001-2024-CN-88912", md)
        html_out = render_html_report(report)
        self.assertIn("ISO9001-2024-CN-88912", html_out)
        self.assertIn("data:image/jpeg;base64,", html_out)
        self.assertIn("<details>", html_out)

    def test_cert_number_only_matching_across_different_visual_layouts(self) -> None:
        """视觉布局完全不同的两张证书图片，只要 OCR 提取出同一证书编号，仍须命中并标高风险。"""
        f_title = _load_pil_font(34)
        f_body = _load_pil_font(26)

        # 证书样式 1：横版暖黄底蓝框
        im1 = Image.new("RGB", (820, 480), (255, 250, 232))
        d1 = ImageDraw.Draw(im1)
        d1.rectangle([16, 16, 804, 464], outline=(24, 62, 130), width=6)
        d1.text((190, 58), "高新技术企业证书（正本）", fill=(20, 48, 108), font=f_title)
        d1.text((90, 170), "证书编号：GR202511009988", fill=(20, 20, 20), font=f_body)
        d1.text((90, 240), "企业名称：星河智能科技有限公司", fill=(30, 30, 30), font=f_body)
        d1.text((90, 310), "有效期至：2028-11-30", fill=(30, 30, 30), font=f_body)

        # 证书样式 2：竖版灰绿底圆角暗边框（视觉上与样式 1 完全不同）
        im2 = Image.new("RGB", (540, 760), (234, 244, 238))
        d2 = ImageDraw.Draw(im2)
        d2.rounded_rectangle([24, 24, 516, 736], radius=24, outline=(36, 98, 66), width=8)
        d2.rectangle([24, 24, 516, 118], fill=(36, 98, 66))
        d2.text((95, 52), "资质副本核验单", fill=(255, 255, 255), font=f_title)
        d2.text((54, 220), "单位名称：宏远系统集成有限公司", fill=(25, 25, 25), font=f_body)
        d2.text((54, 340), "证书编号：GR202511009988", fill=(160, 20, 20), font=f_body)
        d2.text((54, 460), "发证机关：市科技评审委员会", fill=(40, 40, 40), font=f_body)

        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, "c1.docx")
            p2 = os.path.join(tmpdir, "c2.docx")
            for path, im_bytes in (
                (p1, _img_to_bytes(im1, "PNG")),
                (p2, _img_to_bytes(im2, "JPEG", quality=85)),
            ):
                doc = docx.Document()
                doc.add_heading("第一章 资质证书", level=1)
                doc.add_paragraph().add_run().add_picture(io.BytesIO(im_bytes), width=Inches(4.5))
                doc.save(path)

            report = BidCheckEngine(ocr_backend=RapidOCRBackend()).check_files([p1, p2])
            self.assertEqual(len(report.all_image_groups), 1)
            grp = report.all_image_groups[0]
            self.assertIn("GR202511009988", grp.matched_cert_numbers)
            self.assertEqual(grp.risk_level, "高风险")
            self.assertIn("证书编号一致", grp.match_types)

    def test_ocr_degradation_when_unavailable_never_fabricates(self) -> None:
        """模型目录缺失或 OCR 不可用时，必须显式降级提示且绝不伪造任何识别结果。"""
        missing_backend = RapidOCRBackend(models_dir="/nonexistent_rapidocr_models_dir")
        self.assertFalse(missing_backend.is_available())
        self.assertIn("OCR 未启用", missing_backend.status_message)

        cert_bytes = _img_to_bytes(_make_certificate_image(), "PNG")
        res = missing_backend.recognize(cert_bytes)
        self.assertFalse(res.enabled)
        self.assertEqual(res.text, "")
        self.assertIn("OCR 未启用", res.status)

        engine = BidCheckEngine(ocr_backend=DisabledOCRBackend("离线模型未部署"))
        report = engine.check_files([self.path_a, self.path_b, self.path_c])
        self.assertFalse(report.ocr_enabled)
        self.assertTrue(any("OCR 未启用" in w for w in report.warnings))
        for g in report.all_image_groups:
            self.assertEqual(g.matched_cert_numbers, [])
            for im in g.images:
                self.assertEqual(im.cert_numbers, [])
                self.assertEqual(im.ocr_text, "")
        md = render_markdown_report(report)
        self.assertIn("OCR 未启用", md)
        self.assertNotIn("ISO9001-2024-CN-88912", md)


if __name__ == "__main__":
    unittest.main()
