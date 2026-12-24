"""标书查重引擎原型自动化测试（基于 Python 标准库 unittest）。

运行方式：
    .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest

import docx
import fitz
from docx.shared import Inches
from PIL import Image, ImageDraw

from bid_checker.cli import main as cli_main
from bid_checker.config import CheckConfig, IgnoreRules
from bid_checker.engine import BidCheckEngine
from bid_checker.ocr import OCRBackend, OCRResult
from bid_checker.reporter import render_markdown_report
from scripts.generate_samples import (
    COMMON_EXACT_PARA,
    MIXED_PLAGIARIZED_SUFFIX,
    TENDER_MIXED_PREFIX,
    TENDER_QUOTED_PARA,
    _img_to_bytes,
    _make_architecture_diagram,
    generate_all,
    generate_round1_baseline,
)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT_DIR, "samples")


class _MockCertOCRBackend(OCRBackend):
    """测试专用模拟离线 OCR，用于验证可插拔接口与证书编号高风险匹配。"""

    @property
    def name(self) -> str:
        return "mock-ocr"

    def is_available(self) -> bool:
        return True

    @property
    def status_message(self) -> str:
        return "已启用测试用 Mock OCR"

    def recognize(self, image_bytes: bytes) -> OCRResult:
        # 仅在图片尺寸宽高比近似证书图（960x680 / 624x442）时返回模拟证书文字
        with Image.open(io.BytesIO(image_bytes)) as im:
            w, h = im.size
        ratio = w / max(1, h)
        if 1.38 <= ratio <= 1.44 and w in (960, 624):
            return OCRResult(
                enabled=True,
                engine_name=self.name,
                text=(
                    "质量管理体系认证证书\n"
                    "证书编号：ISO9001-2024-CN-88912\n"
                    "获证组织：华科建设工程集团有限公司\n"
                    "有效期至：2027-06-14"
                ),
                status="已识别",
            )
        return OCRResult(enabled=True, engine_name=self.name, text="", status="无证书编号")


class TestBidCheckerPrototype(unittest.TestCase):
    """第一轮 7 项核心回归测试（不传招标基准，验证向后兼容与零回归）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.path_a, cls.path_b, cls.path_c = generate_round1_baseline(cls._tmpdir.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def test_three_party_full_detection_and_zero_false_positives(self) -> None:
        """三份混合格式（docx + pdf + docx）：全埋入项检出、定位准确、干扰图不误报、矩阵合理。"""
        engine = BidCheckEngine()
        report = engine.check_files([self.path_a, self.path_b, self.path_c])

        # 1. 自动切换为多份模式
        self.assertEqual(report.mode, "multi")
        self.assertEqual(len(report.documents), 3)

        # 2. 三方共同完全重复段落被检出（跨 docx 与 pdf）
        self.assertEqual(len(report.common_text_groups), 1)
        tg_common = report.common_text_groups[0]
        self.assertEqual(tg_common.doc_ids, ["D1", "D2", "D3"])
        self.assertEqual(tg_common.match_type, "完全重复")
        self.assertAlmostEqual(tg_common.avg_similarity, 1.0, places=3)
        # 检查定位：Word 含章节名、PDF 含页码
        loc_by_doc = {b.doc_id: b.location for b in tg_common.blocks}
        self.assertIn("第二章", loc_by_doc["D1"])
        self.assertIn("第2页", loc_by_doc["D2"])
        self.assertIn("第二章", loc_by_doc["D3"])

        # 3. 两份之间改字/删句/调序近似重复段落被检出（仅 A↔B，不误匹配 C）
        self.assertEqual(len(report.all_text_groups), 2)
        near_groups = [g for g in report.all_text_groups if len(g.doc_ids) == 2]
        self.assertEqual(len(near_groups), 1)
        tg_near = near_groups[0]
        self.assertEqual(tg_near.doc_ids, ["D1", "D2"])
        self.assertEqual(tg_near.match_type, "近似重复")
        self.assertGreaterEqual(tg_near.avg_similarity, 0.50)
        near_loc = {b.doc_id: b.location for b in tg_near.blocks}
        self.assertIn("第三章", near_loc["D1"])
        self.assertIn("第3页", near_loc["D2"])

        # 4. 图片查重：精确检出 2 组（三方证书组 + A/B 裁剪方案图组），干扰图与独有图零误报
        self.assertEqual(len(report.all_image_groups), 2)
        self.assertEqual(len(report.common_image_groups), 1)

        # 4a. 三方共同证书图片（含 C 的缩放+JPEG 压缩版）
        ig_cert = report.common_image_groups[0]
        self.assertEqual(ig_cert.doc_ids, ["D1", "D2", "D3"])
        self.assertEqual(ig_cert.risk_level, "高风险")
        self.assertGreaterEqual(ig_cert.min_similarity, 0.90)
        cert_locs = {im.doc_id: im.location for im in ig_cert.images}
        self.assertIn("第四章", cert_locs["D1"])
        self.assertIn("第4页", cert_locs["D2"])
        self.assertIn("第四章", cert_locs["D3"])

        # 4b. 两份裁剪方案图（A 原图 vs B 裁边 JPEG）
        cropped_groups = [g for g in report.all_image_groups if len(g.doc_ids) == 2]
        self.assertEqual(len(cropped_groups), 1)
        ig_crop = cropped_groups[0]
        self.assertEqual(ig_crop.doc_ids, ["D1", "D2"])
        self.assertIn("裁剪/局部复用", ig_crop.match_types)
        self.assertGreaterEqual(ig_crop.avg_similarity, 0.75)
        crop_locs = {im.doc_id: im.location for im in ig_crop.images}
        self.assertIn("第二章", crop_locs["D1"])
        self.assertIn("第2页", crop_locs["D2"])

        # 5. 小图标 Logo（48x48）三份均被自动忽略
        for d in report.documents:
            self.assertEqual(len(d.active_images), 3)
            self.assertEqual(len(d.images) - len(d.active_images), 1)

        # 6. 两两矩阵数值合理性：埋入重复最多的 A↔B 显著高于 A↔C 和 B↔C
        rate_ab = report.text_matrix[("D1", "D2")]
        rate_ac = report.text_matrix[("D1", "D3")]
        rate_bc = report.text_matrix[("D2", "D3")]
        self.assertIsNotNone(rate_ab)
        self.assertIsNotNone(rate_ac)
        self.assertIsNotNone(rate_bc)
        assert rate_ab is not None and rate_ac is not None and rate_bc is not None
        self.assertGreater(rate_ab, rate_ac)
        self.assertGreater(rate_ab, rate_bc)
        self.assertEqual(report.image_pair_matrix[("D1", "D2")], 2)
        self.assertEqual(report.image_pair_matrix[("D1", "D3")], 1)
        self.assertEqual(report.image_pair_matrix[("D2", "D3")], 1)

        # 7. 文档痕迹：检出 A 与 B 作者同为“张伟”且创建时间相近
        fields = [f.field_name for f in report.metadata_findings]
        self.assertTrue(any("作者" in f for f in fields))
        self.assertTrue(any("创建时间" in f for f in fields))

        # 8. OCR 状态诚实披露（本机若无 tesseract，则明确标注“OCR 未启用”）
        if not report.ocr_enabled:
            self.assertIn("OCR 未启用", report.ocr_status_message)
            md = render_markdown_report(report)
            self.assertIn("OCR 未启用", md)

    def test_two_document_pair_mode(self) -> None:
        """两份核对模式：自动切换为 pair，分别验证 A↔B（高重复）与 A↔C（仅单段+证书）。"""
        engine = BidCheckEngine()

        rep_ab = engine.check_files([self.path_a, self.path_b])
        self.assertEqual(rep_ab.mode, "pair")
        self.assertEqual(len(rep_ab.pairwise_summaries), 1)
        ps_ab = rep_ab.pairwise_summaries[0]
        self.assertEqual(ps_ab.exact_text_matches, 1)
        self.assertEqual(ps_ab.near_text_matches, 1)
        self.assertEqual(ps_ab.image_match_groups, 2)
        self.assertEqual(len(rep_ab.common_text_groups), 0)
        md_ab = render_markdown_report(rep_ab)
        self.assertIn("双份核对模式", md_ab)

        rep_ac = engine.check_files([self.path_a, self.path_c])
        self.assertEqual(rep_ac.mode, "pair")
        ps_ac = rep_ac.pairwise_summaries[0]
        self.assertEqual(ps_ac.exact_text_matches, 1)
        self.assertEqual(ps_ac.near_text_matches, 0)
        self.assertEqual(ps_ac.image_match_groups, 1)

    def test_four_documents_no_upper_limit(self) -> None:
        """验证支持 3 份以上（4 份）查重，无份数上限。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path_d = os.path.join(tmpdir, "bid_D_第四方.docx")
            d = docx.Document()
            d.add_heading("第一章 技术方案", level=1)
            d.add_paragraph(COMMON_EXACT_PARA)
            d.add_paragraph(
                "第四方投标人独立编制的专有售后服务章节，覆盖全国十六个区域备件中心与远程智能诊断平台，"
                "确保在任何极端天气条件下四小时内抵达现场完成应急抢修任务。"
            )
            d.save(path_d)

            engine = BidCheckEngine()
            report = engine.check_files([self.path_a, self.path_b, self.path_c, path_d])
            self.assertEqual(report.mode, "multi")
            self.assertEqual(len(report.documents), 4)
            self.assertEqual(len(report.pairwise_summaries), 6)  # C(4,2)=6
            # 三方共同重复段落现在应覆盖全部 4 份
            self.assertEqual(len(report.common_text_groups), 1)
            self.assertEqual(report.common_text_groups[0].doc_ids, ["D1", "D2", "D3", "D4"])

    def test_ignore_tender_text_and_watermarked_image(self) -> None:
        """验证忽略招标原文生效，以及加水印图片仍能被稳定检出。"""
        # 1. 把三方共同段落配置为“招标原文”，验证三方共同文本重复归零
        cfg = CheckConfig(ignore=IgnoreRules(ignore_tender_texts=[COMMON_EXACT_PARA]))
        engine = BidCheckEngine(config=cfg)
        report = engine.check_files([self.path_a, self.path_b, self.path_c])
        self.assertEqual(len(report.common_text_groups), 0)
        self.assertEqual(report.text_matrix[("D1", "D3")], 0.0)
        self.assertGreater(report.text_matrix[("D1", "D2")] or 0.0, 0.0)

        # 2. 在方案图上叠加斜向水印文字后，仍应与原图匹配
        with tempfile.TemporaryDirectory() as tmpdir:
            orig = _make_architecture_diagram()
            wm = orig.copy().convert("RGBA")
            overlay = Image.new("RGBA", wm.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            for y in range(60, wm.height, 140):
                for x in range(40, wm.width, 260):
                    draw.text((x, y), "CONFIDENTIAL BID", fill=(180, 30, 30, 110))
            watermarked = Image.alpha_composite(wm, overlay).convert("RGB")

            p1 = os.path.join(tmpdir, "orig.docx")
            p2 = os.path.join(tmpdir, "wm.docx")
            for p, im_bytes in (
                (p1, _img_to_bytes(orig, "PNG")),
                (p2, _img_to_bytes(watermarked, "JPEG", quality=78)),
            ):
                doc = docx.Document()
                doc.add_heading("第一章 方案图", level=1)
                doc.add_paragraph().add_run().add_picture(io.BytesIO(im_bytes), width=Inches(5.0))
                doc.save(p)

            rep_wm = BidCheckEngine().check_files([p1, p2])
            self.assertEqual(len(rep_wm.all_image_groups), 1)
            self.assertGreaterEqual(rep_wm.all_image_groups[0].avg_similarity, 0.80)

    def test_scanned_pdf_detection_and_explicit_warning(self) -> None:
        """无文字层的扫描版 PDF 必须明确提示文字无法查（N/A），不得伪造 0%，且图片仍可查。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            scanned_pdf = os.path.join(tmpdir, "scanned_bid.pdf")
            img_bytes = _img_to_bytes(_make_architecture_diagram(), "JPEG", quality=85)
            pdf = fitz.open()
            page = pdf.new_page(width=595, height=842)
            page.insert_image(fitz.Rect(30, 80, 565, 455), stream=img_bytes)
            pdf.save(scanned_pdf)
            pdf.close()

            engine = BidCheckEngine()
            report = engine.check_files([self.path_a, scanned_pdf])
            scanned_doc = report.documents[1]
            self.assertTrue(scanned_doc.is_scanned_pdf)
            self.assertTrue(any("扫描版 PDF" in w for w in report.warnings))
            # 文字重复率必须为 None（不可查），绝不能假装 0.0
            self.assertIsNone(report.text_matrix[("D1", "D2")])
            # 图片查重依然能检出扫描页里的方案图
            self.assertEqual(len(report.all_image_groups), 1)

            md = render_markdown_report(report)
            self.assertIn("扫描版 PDF", md)
            self.assertIn("N/A（扫描件）", md)

    def test_pluggable_ocr_certificate_number_matching(self) -> None:
        """注入可插拔 OCR 后，证书编号精确命中应触发高风险标记。"""
        engine = BidCheckEngine(ocr_backend=_MockCertOCRBackend())
        report = engine.check_files([self.path_a, self.path_b, self.path_c])

        self.assertTrue(report.ocr_enabled)
        self.assertEqual(len(report.common_image_groups), 1)
        ig_cert = report.common_image_groups[0]
        self.assertIn("ISO9001-2024-CN-88912", ig_cert.matched_cert_numbers)
        self.assertEqual(ig_cert.risk_level, "高风险")
        self.assertIn("证书编号一致", ig_cert.risk_reason)

    def test_cli_end_to_end(self) -> None:
        """命令行入口端到端生成 Markdown 报告与 JSON 导出。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            md_out = os.path.join(tmpdir, "out_report.md")
            json_out = os.path.join(tmpdir, "out_report.json")
            rc = cli_main([self.path_a, self.path_b, self.path_c, "-o", md_out, "--json-out", json_out])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(md_out))
            self.assertTrue(os.path.exists(json_out))
            with open(json_out, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["mode"], "multi")
            self.assertEqual(len(data["common_text_groups"]), 1)
            self.assertEqual(len(data["image_groups"]), 2)


class TestTenderBaselineExclusion(unittest.TestCase):
    """招标基准文件排除专项测试（片段级文字排除、单图排除、混合段落、多份招标、向后兼容对比）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.path_a, cls.path_b, cls.path_c, cls.path_tender = generate_all(SAMPLES_DIR)

    def test_with_tender_excludes_quoted_text_and_image_and_keeps_matrix_clean(self) -> None:
        """(a)(d) 传入招标基准时：三方共同引用的招标文字/图片仅进已排除清单，不入命中与矩阵，招标文件不入矩阵。"""
        engine = BidCheckEngine()
        report = engine.check_files(
            [self.path_a, self.path_b, self.path_c],
            tender_files=[self.path_tender],
        )

        # (d) 招标文件不算投标方、不进入两两矩阵与参检文件清单
        self.assertEqual(report.mode, "multi")
        self.assertEqual(len(report.documents), 3)
        bid_names = [d.file_name for d in report.documents]
        self.assertNotIn("tender_招标文件.docx", bid_names)
        self.assertEqual(len(report.pairwise_summaries), 3)  # C(3,2)=3
        for pair_key in report.text_matrix:
            self.assertNotIn("T1", pair_key)
        for pair_key in report.image_pair_matrix:
            self.assertNotIn("T1", pair_key)
        for mf in report.metadata_findings:
            self.assertNotIn("tender_招标文件.docx", mf.doc_names)

        # (a) 三方共同重复文字只剩原有 P1（招标原文 T1 已排除）
        self.assertEqual(len(report.common_text_groups), 1)
        self.assertIn("双活容灾架构", report.common_text_groups[0].blocks[0].check_raw_text)
        for g in report.all_text_groups:
            for blk in g.blocks:
                self.assertNotIn("综合楼三至五层", blk.check_raw_text)
                self.assertNotIn("原厂授权书", blk.check_raw_text)

        # (a) 图片重复组只剩原有 P3（三方证书）与 P4（A/B 裁剪方案图），招标红线图 T2（含 C 缩放版）全部排除
        self.assertEqual(len(report.all_image_groups), 2)
        self.assertEqual(len(report.common_image_groups), 1)
        self.assertEqual(report.image_pair_matrix[("D1", "D2")], 2)
        self.assertEqual(report.image_pair_matrix[("D1", "D3")], 1)
        self.assertEqual(report.image_pair_matrix[("D2", "D3")], 1)

        # (a) 被排除内容完整记录在 tender_exclusion 审计清单中
        te = report.tender_exclusion
        self.assertTrue(te.enabled)
        self.assertEqual(len(te.tender_documents), 1)
        self.assertEqual(te.tender_documents[0].file_name, "tender_招标文件.docx")
        # 3 份共同引用的整段招标文字(A/B/C) + 2 份混合段落前半段(B/C) = 5 处排除文字片段
        self.assertEqual(te.excluded_text_segment_count, 5)
        self.assertGreater(te.excluded_text_char_count, 500)
        self.assertEqual(te.partial_paragraph_count, 2)
        # 3 份共同引用的招标红线图(A原图 / B PDF嵌入图 / C 70%缩放JPEG) = 3 张排除图片
        self.assertEqual(te.excluded_image_count, 3)
        excluded_img_docs = sorted(x.bid_doc_id for x in te.excluded_image_items)
        self.assertEqual(excluded_img_docs, ["D1", "D2", "D3"])
        for item in te.excluded_image_items:
            self.assertEqual(item.tender_doc_name, "tender_招标文件.docx")
            self.assertIn("第三章", item.tender_location)

        # 确认 Markdown 报告中矩阵仅含 3 份投标文件，且已排除清单默认折叠(<details>)
        md = render_markdown_report(report)
        self.assertIn("<details>", md)
        self.assertIn("</details>", md)
        self.assertIn("与招标文件一致，已排除", md)
        # 提取 3.1 矩阵区块，验证 tender_招标文件.docx 不在矩阵表内
        mat_start = md.index("### 3.1 两两文字重复率矩阵")
        mat_end = md.index("## 四、")
        matrix_section = md[mat_start:mat_end]
        self.assertNotIn("tender_招标文件.docx", matrix_section)

    def test_mixed_paragraph_detects_plagiarized_tail_and_excludes_tender_head(self) -> None:
        """(b) 混合段落片段级排除：前半段招标原文进已排除清单，后半段 B↔C 抄袭内容仍被准确检出。"""
        engine = BidCheckEngine()
        report = engine.check_files(
            [self.path_a, self.path_b, self.path_c],
            tender_files=[self.path_tender],
        )

        # 文本重复组共 3 组：P1(A/B/C) + P2(A/B近似) + T3后半段(B/C完全重复)
        self.assertEqual(len(report.all_text_groups), 3)
        bc_groups = [g for g in report.all_text_groups if g.doc_ids == ["D2", "D3"]]
        self.assertEqual(len(bc_groups), 1)
        tg_mixed = bc_groups[0]
        self.assertEqual(tg_mixed.match_type, "完全重复")
        self.assertAlmostEqual(tg_mixed.avg_similarity, 1.0, places=3)

        # 定位准确（B 在第3页，C 在第三章）且参与查重的文本是抄袭后半段、不含招标前半段
        loc_by_doc = {b.doc_id: b.location for b in tg_mixed.blocks}
        self.assertIn("第3页", loc_by_doc["D2"])
        self.assertIn("第三章", loc_by_doc["D3"])
        for blk in tg_mixed.blocks:
            self.assertGreater(blk.tender_excluded_chars, 70)
            self.assertIn("区块链存证监理平台", blk.check_raw_text)
            self.assertNotIn("原厂授权书", blk.check_raw_text)

        # 核对已排除清单中该两处混合段落标记为 is_partial_paragraph=True 且指向招标文件第四章
        partial_items = [x for x in report.tender_exclusion.excluded_text_items if x.is_partial_paragraph]
        self.assertEqual(len(partial_items), 2)
        self.assertEqual(sorted(x.bid_doc_id for x in partial_items), ["D2", "D3"])
        for item in partial_items:
            self.assertIn("第四章", item.tender_location)
            self.assertIn("原厂授权书", item.excluded_text)
            self.assertGreater(item.remaining_char_len, 80)

        # 反例对照：若两份投标文件共享招标前半段，但后半段各自独立编写，排除招标片段后不应报重复
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, "clean_1.docx")
            p2 = os.path.join(tmpdir, "clean_2.docx")
            for p, unique_tail in (
                (
                    p1,
                    "为此我司采用自主研发的低温无尘施工工艺，配备十二名持证电工分区域倒班作业，并在每日收工前完成粉尘浓度与噪声分贝双项自检。",
                ),
                (
                    p2,
                    "基于多年医疗洁净室建设经验，本公司将设立独立的物料溯源码与二维码电子交底看板，确保每批次铜缆线径与阻燃等级可随时扫码复核。",
                ),
            ):
                d = docx.Document()
                d.add_heading("第一章 履约承诺", level=1)
                d.add_paragraph(TENDER_MIXED_PREFIX + unique_tail)
                d.save(p)

            rep_clean = engine.check_files([p1, p2], tender_files=[self.path_tender])
            self.assertEqual(len(rep_clean.all_text_groups), 0)
            self.assertEqual(rep_clean.text_matrix[("D1", "D2")], 0.0)
            self.assertEqual(rep_clean.tender_exclusion.excluded_text_segment_count, 2)

    def test_without_tender_baseline_quoted_items_are_detected_as_duplicates(self) -> None:
        """(c) 不传招标基准时：三方共同引用的招标文字与图片会被正常检出，证明排除确实来自基准。"""
        engine = BidCheckEngine()
        rep_without = engine.check_files([self.path_a, self.path_b, self.path_c])
        rep_with = engine.check_files(
            [self.path_a, self.path_b, self.path_c],
            tender_files=[self.path_tender],
        )

        # 不传基准时，三方共同文字应为 2 组（原 P1 + 招标原文 T1）
        self.assertFalse(rep_without.tender_exclusion.enabled)
        self.assertEqual(len(rep_without.common_text_groups), 2)
        self.assertEqual(len(rep_without.all_text_groups), 4)

        # 不传基准时，三方共同图片应为 2 组（原 P3 证书 + 招标红线图 T2），总图片重复组 3 组
        self.assertEqual(len(rep_without.common_image_groups), 2)
        self.assertEqual(len(rep_without.all_image_groups), 3)
        self.assertEqual(rep_without.image_pair_matrix[("D1", "D2")], 3)
        self.assertEqual(rep_without.image_pair_matrix[("D1", "D3")], 2)
        self.assertEqual(rep_without.image_pair_matrix[("D2", "D3")], 2)

        # 传入基准后，两两文字重复率均严格低于不传基准（因为排除了招标原文）
        for pair in (("D1", "D2"), ("D1", "D3"), ("D2", "D3")):
            r_wo = rep_without.text_matrix[pair]
            r_w = rep_with.text_matrix[pair]
            self.assertIsNotNone(r_wo)
            self.assertIsNotNone(r_w)
            assert r_wo is not None and r_w is not None
            self.assertGreater(r_wo, r_w)

    def test_multiple_tender_files_including_addendum_and_cli(self) -> None:
        """验证多份招标基准（主招标文件 + 答疑补遗）与 CLI --tender 端到端输出。"""
        addendum_para = (
            "【答疑补遗第一条】经采购人确认，本项目政务大厅自助终端接入端口数量由原六十个调整为八十四套，"
            "所有弱电桥架须采用厚度不小于一点五毫米的热镀锌防火槽式桥架并做好跨接等电位接地。"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            addendum_path = os.path.join(tmpdir, "tender_答疑补遗01.docx")
            td = docx.Document()
            td.add_heading("第一章 答疑澄清补遗", level=1)
            td.add_paragraph(addendum_para)
            td.save(addendum_path)

            bid1 = os.path.join(tmpdir, "b1.docx")
            bid2 = os.path.join(tmpdir, "b2.docx")
            for bp, unique_p in (
                (
                    bid1,
                    "投标人甲针对大厅高峰期人流特点制定错峰施工方案，所有噪声作业统一安排在晚间十九时至次日凌晨六时完成。",
                ),
                (
                    bid2,
                    "投标人乙在本地设有专业弱电线缆测试实验室，进场前可对六类非屏蔽双绞线逐箱开展福禄克信道认证抽测。",
                ),
            ):
                bd = docx.Document()
                bd.add_heading("第一章 技术响应", level=1)
                bd.add_paragraph(TENDER_QUOTED_PARA)
                bd.add_paragraph(addendum_para)
                bd.add_paragraph(unique_p)
                bd.save(bp)

            md_out = os.path.join(tmpdir, "multi_tender_report.md")
            json_out = os.path.join(tmpdir, "multi_tender_report.json")
            rc = cli_main(
                [
                    bid1,
                    bid2,
                    "--tender",
                    self.path_tender,
                    addendum_path,
                    "-o",
                    md_out,
                    "--json-out",
                    json_out,
                ]
            )
            self.assertEqual(rc, 0)
            with open(json_out, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(len(data["documents"]), 2)
            self.assertTrue(data["tender_exclusion"]["enabled"])
            self.assertEqual(len(data["tender_exclusion"]["tender_documents"]), 2)
            # 两份投标书分别命中主招标文件 + 答疑补遗共 4 处，全部排除后两两文字重复率归零
            self.assertEqual(data["tender_exclusion"]["stats"]["excluded_text_segments"], 4)
            self.assertEqual(data["pairwise"][0]["text_dup_rate"], 0.0)
            tender_sources = {x["tender_doc_name"] for x in data["tender_exclusion"]["excluded_text_items"]}
            self.assertEqual(tender_sources, {"tender_招标文件.docx", "tender_答疑补遗01.docx"})

            with open(md_out, "r", encoding="utf-8") as fh:
                md_text = fh.read()
            self.assertIn("tender_答疑补遗01.docx", md_text)
            self.assertIn("<details>", md_text)


if __name__ == "__main__":
    unittest.main()
