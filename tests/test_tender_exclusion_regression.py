"""招标排除覆盖率门槛、全文一致性指标与总览段落计数回归测试。

覆盖需求：
(a) 两份完全相同标书 + 覆盖其大部分内容的招标文件 -> 全文一致性 == 100%（容差 1e-6），
    warnings 含「两份文件几乎完全相同（含招标原文部分）」，白名单重算后全文一致性不变；
(b) 段落仅小部分命中招标片段、剔除后剩余略低于 min_paragraph_chars（min=18、剩余 10-17 字、覆盖率 <70%）
    -> 不得整段排除，仍在 active_text_blocks、normalized_text 非空且为整段、ignored_reason 非招标排除；
(c) 覆盖率 >=70% 且剩余 < min_paragraph_chars 时仍整段排除；
(d) 混合段落片段级排除原有行为不回归，且混合段落不计入整段排除数；
(e) Markdown / HTML 导出报告与 GUI 总览（offscreen）均展示「全文一致性」与三项段落计数文案；
(f) 近似句排除收紧验证：长招标段分散共用词不误触发整句排除，且 matched_chars 不虚高；空文档/扫描件返回 None。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import docx
import fitz

from bid_checker.config import CheckConfig, IgnoreRules
from bid_checker.engine import BidCheckEngine, filter_report_with_whitelist
from bid_checker.ocr import DisabledOCRBackend
from bid_checker.reporter import render_html_report, render_markdown_report
from bid_checker.text_matcher import normalize_text
from bid_checker.whitelist import WhitelistStore


def _write_docx(path: str, heading: str, paragraphs: list[str]) -> str:
    doc = docx.Document()
    if heading:
        doc.add_heading(heading, level=1)
    for p in paragraphs:
        doc.add_paragraph(p)
    doc.save(path)
    return path


class TestTenderExclusionAndFullTextSimilarity(unittest.TestCase):
    """针对「两份完全相同标书因招标排除过激仅查出几条重复」问题的核心回归测试。"""

    def test_a_identical_bids_with_heavy_tender_overlap_full_text_100_and_warning(self) -> None:
        """(a) 两份完全相同标书 + 覆盖其大部分内容的招标文件 -> 全文一致性==100%，触发高度雷同警告。"""
        tender_paras = [
            f"第{i}条 采购人要求投标人严格按照国家及行业现行通信建设工程施工规范执行本项目第{i}分项交付任务，"
            f"并提供完整的出厂合格证、第三方权威检测报告及现场加电调测原始记录表归档备查。"
            for i in range(1, 13)
        ]
        # 两份完全相同的商务技术标书：12 段完全来自招标模板 + 1 段仅 16 字短答复（低于默认 25 字阈值）
        # 剔除招标后 active_text_blocks 为 0，剔除后重复率为 0%，但全文一致性必须为 100% 且给出醒目警告！
        bid_paras = tender_paras + ["我司完全响应上述十二项商务及技术条款。"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tender_path = _write_docx(os.path.join(tmpdir, "tender_模板.docx"), "第一章 商务及技术要求", tender_paras)
            bid_1 = _write_docx(os.path.join(tmpdir, "bid_甲公司商务文件.docx"), "第一章 商务及技术响应", bid_paras)
            bid_2 = _write_docx(os.path.join(tmpdir, "bid_乙公司商务文件.docx"), "第一章 商务及技术响应", bid_paras)

            engine = BidCheckEngine(ocr_backend=DisabledOCRBackend("单元测试快速模式"))
            report = engine.check_files([bid_1, bid_2], tender_files=[tender_path])

            self.assertEqual(report.mode, "pair")
            self.assertEqual(len(report.pairwise_summaries), 1)
            ps = report.pairwise_summaries[0]

            # 全文一致性 == 100%（容差 1e-6）
            self.assertIsNotNone(ps.full_text_similarity)
            assert ps.full_text_similarity is not None
            self.assertAlmostEqual(ps.full_text_similarity, 1.0, delta=1e-6)
            self.assertAlmostEqual(report.full_text_matrix[("D1", "D2")] or 0.0, 1.0, delta=1e-6)

            # 剔除招标后重复率确实低（此处 0.0），但 warnings 必须包含明确警告、百分比与文件名
            self.assertEqual(ps.text_dup_rate, 0.0)
            matching_warnings = [
                w for w in report.warnings if "两份文件几乎完全相同（含招标原文部分）" in w
            ]
            self.assertEqual(len(matching_warnings), 1)
            warn_msg = matching_warnings[0]
            self.assertIn("100.0%", warn_msg)
            self.assertIn("bid_甲公司商务文件.docx", warn_msg)
            self.assertIn("bid_乙公司商务文件.docx", warn_msg)

            # 段落计数准确：全文 13 段，参与查重 0 段，招标整段排除 12 段
            for d in report.documents:
                self.assertEqual(d.total_paragraph_count, 13)
                self.assertEqual(d.active_paragraph_count, 0)
                self.assertEqual(d.tender_excluded_paragraph_count, 12)

            # 白名单过滤重算时必须保留全文一致性与全文矩阵
            wl = WhitelistStore(path=os.path.join(tmpdir, "wl.json"))
            wl.add_text("任意白名单测试文本内容用于触发重算", short_label="测试")
            filtered = filter_report_with_whitelist(report, whitelist_store=wl)
            self.assertAlmostEqual(
                filtered.pairwise_summaries[0].full_text_similarity or 0.0, 1.0, delta=1e-6
            )
            self.assertAlmostEqual(
                filtered.full_text_matrix[("D1", "D2")] or 0.0, 1.0, delta=1e-6
            )

    def test_b_low_coverage_paragraph_retained_when_remaining_below_min(self) -> None:
        """(b) 段落小部分命中招标片段、剩余 10-17 字低于 min=18 且覆盖率 <70% -> 不得整段排除。"""
        tender_frag = "本项目设备质保期不少于三十六个月且免费维护"  # 21 规范化字
        bidder_own = "我司额外赠送五年驻场巡检与备件库"  # 16 规范化字（< min=18）
        # 段落总规范化长度 37 字：覆盖率 = 21 / 37 ≈ 56.76% < 70%，剩余 16 字 < 18
        combined_para = f"{tender_frag}，{bidder_own}。"

        cfg = CheckConfig(
            min_paragraph_chars=18,
            ignore=IgnoreRules(
                tender_min_segment_chars=18,
                tender_full_exclude_min_coverage=0.70,
            ),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            tender_path = _write_docx(
                os.path.join(tmpdir, "tender.docx"),
                "第一章 质保条款",
                [f"通用要求：{tender_frag}，并按季度提交巡检报告。"],
            )
            bid_1 = _write_docx(os.path.join(tmpdir, "b1.docx"), "第一章 服务承诺", [combined_para])
            bid_2 = _write_docx(os.path.join(tmpdir, "b2.docx"), "第一章 服务承诺", [combined_para])

            engine = BidCheckEngine(config=cfg, ocr_backend=DisabledOCRBackend("单元测试快速模式"))
            report = engine.check_files([bid_1, bid_2], tender_files=[tender_path])

            expected_full_norm = normalize_text(combined_para)
            tender_frag_len = len(normalize_text(tender_frag))
            bidder_own_len = len(normalize_text(bidder_own))
            self.assertEqual(tender_frag_len, 21)
            self.assertEqual(bidder_own_len, 16)
            self.assertEqual(len(expected_full_norm), 37)

            for d in report.documents:
                # 必须仍在 active_text_blocks 中，不得整段排除
                self.assertEqual(len(d.active_text_blocks), 1)
                self.assertEqual(d.tender_excluded_paragraph_count, 0)
                blk = d.active_text_blocks[0]
                self.assertEqual(blk.normalized_text, expected_full_norm)
                self.assertIsNone(blk.remaining_raw_text)
                self.assertEqual(blk.check_raw_text, blk.raw_text)
                self.assertNotEqual(blk.ignored_reason, "与招标文件一致，已排除")
                self.assertIsNone(blk.ignored_reason)
                self.assertFalse(blk.excluded_by_tender)

            # 因为保留了整段参与查重，两份标书之间的抄袭/一致段落必须被检出
            self.assertEqual(len(report.all_text_groups), 1)
            self.assertEqual(report.pairwise_summaries[0].exact_text_matches, 1)

            # 审计清单仍记录招标命中片段，但明确区分其为「覆盖率不足，整段保留查重」
            te = report.tender_exclusion
            self.assertEqual(te.full_excluded_paragraph_count, 0)
            self.assertEqual(te.retained_low_coverage_paragraph_count, 2)
            self.assertEqual(len(te.excluded_text_items), 2)
            for item in te.excluded_text_items:
                self.assertTrue(item.retained_full_paragraph)
                self.assertFalse(item.is_partial_paragraph)
                self.assertLess(item.coverage_ratio, 0.70)
                self.assertAlmostEqual(
                    item.coverage_ratio, tender_frag_len / len(expected_full_norm), places=3
                )
                self.assertIn("覆盖率不足", item.detail)
                self.assertIn("整段保留查重", item.detail)
            t_counts = report.ignore_summary["text_ignored_counts"]
            assert isinstance(t_counts, dict)
            self.assertEqual(t_counts.get("招标片段覆盖率不足(整段保留查重)"), 2)

    def test_c_high_coverage_paragraph_still_excluded_when_remaining_below_min(self) -> None:
        """(c) 覆盖率 >=70% 且剔除后剩余 < min_paragraph_chars 时，仍允许整段排除。"""
        tender_long = "中标人须在合同签订后十五个工作日内完成全部核心交换机与防火墙硬件设备的到货验收工作"  # 40 字
        bid_para = f"{tender_long}并提交签收单据。"  # 40 + 7 = 47 字 -> 覆盖率 40/47 ≈ 85.1% >= 70%，剩余 7 < 18

        cfg = CheckConfig(
            min_paragraph_chars=18,
            ignore=IgnoreRules(
                tender_min_segment_chars=18,
                tender_full_exclude_min_coverage=0.70,
            ),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            tender_path = _write_docx(os.path.join(tmpdir, "tender.docx"), "第一章 交付要求", [tender_long])
            bid_1 = _write_docx(os.path.join(tmpdir, "b1.docx"), "第一章 交付响应", [bid_para])
            bid_2 = _write_docx(os.path.join(tmpdir, "b2.docx"), "第一章 交付响应", [bid_para])

            engine = BidCheckEngine(config=cfg, ocr_backend=DisabledOCRBackend("单元测试快速模式"))
            report = engine.check_files([bid_1, bid_2], tender_files=[tender_path])

            for d in report.documents:
                self.assertEqual(d.active_paragraph_count, 0)
                self.assertEqual(d.tender_excluded_paragraph_count, 1)
                body_blks = [b for b in d.text_blocks if not b.is_heading]
                self.assertEqual(len(body_blks), 1)
                self.assertEqual(body_blks[0].normalized_text, "")
                self.assertEqual(body_blks[0].ignored_reason, "与招标文件一致，已排除")
                self.assertTrue(body_blks[0].excluded_by_tender)

            self.assertEqual(report.tender_exclusion.full_excluded_paragraph_count, 2)
            self.assertEqual(report.tender_exclusion.retained_low_coverage_paragraph_count, 0)

    def test_d_mixed_paragraph_fragment_exclusion_no_regression(self) -> None:
        """(d) 混合段落片段级排除（剩余 >= min_paragraph_chars）原有行为不回归且不计为整段排除。"""
        tender_prefix = "投标人应具备完善的项目管理制度并配备专职项目经理负责现场协调与安全文明施工管理。"
        plagiarized_suffix = (
            "我司拟部署自主研发的智慧工地物联网监测终端并每两小时自动向监理平台推送温湿度与人员考勤数据。"
        )
        mixed_para = tender_prefix + plagiarized_suffix

        with tempfile.TemporaryDirectory() as tmpdir:
            tender_path = _write_docx(os.path.join(tmpdir, "tender.docx"), "第一章 管理要求", [tender_prefix])
            bid_1 = _write_docx(os.path.join(tmpdir, "b1.docx"), "第一章 实施方案", [mixed_para])
            bid_2 = _write_docx(os.path.join(tmpdir, "b2.docx"), "第一章 实施方案", [mixed_para])

            engine = BidCheckEngine(ocr_backend=DisabledOCRBackend("单元测试快速模式"))
            report = engine.check_files([bid_1, bid_2], tender_files=[tender_path])

            for d in report.documents:
                self.assertEqual(d.total_paragraph_count, 1)
                self.assertEqual(d.active_paragraph_count, 1)
                # 混合段落不算整段排除
                self.assertEqual(d.tender_excluded_paragraph_count, 0)
                blk = d.active_text_blocks[0]
                self.assertIn("智慧工地物联网监测终端", blk.check_raw_text)
                self.assertNotIn("专职项目经理", blk.check_raw_text)

            self.assertEqual(len(report.all_text_groups), 1)
            self.assertEqual(report.tender_exclusion.partial_paragraph_count, 2)
            self.assertEqual(report.tender_exclusion.full_excluded_paragraph_count, 0)

    def test_e_reports_and_gui_show_full_text_similarity_and_paragraph_counts(self) -> None:
        """(e) Markdown、HTML 导出报告与 GUI 总览均展示全文一致性、>=95% 警告与三项段落计数。"""
        tender_paras = [
            f"第{i}项 招标人要求中标供应商提供原厂五年质保服务及七乘二十四小时备件先行响应保障机制，"
            f"并在项目终验前移交完整竣工图纸、操作手册及培训签到记录材料。"
            for i in range(1, 7)
        ]
        bidder_extra = (
            "本公司针对宁波本地核心机房部署双路UPS不间断电源冗余切换方案并安排资深架构师驻场值守三个月。"
        )
        bid_paras = tender_paras + [bidder_extra]

        with tempfile.TemporaryDirectory() as tmpdir:
            tender_path = _write_docx(os.path.join(tmpdir, "tender_req.docx"), "第一章 招标条款", tender_paras)
            bid_1 = _write_docx(os.path.join(tmpdir, "bid_one.docx"), "第一章 投标响应", bid_paras)
            bid_2 = _write_docx(os.path.join(tmpdir, "bid_two.docx"), "第一章 投标响应", bid_paras)

            engine = BidCheckEngine(ocr_backend=DisabledOCRBackend("单元测试快速模式"))
            report = engine.check_files([bid_1, bid_2], tender_files=[tender_path])

            md_text = render_markdown_report(report)
            html_text = render_html_report(report)

            for content in (md_text, html_text):
                self.assertIn("全文一致性", content)
                self.assertIn("100.0%", content)
                self.assertIn("两份文件几乎完全相同（含招标原文部分）", content)
                self.assertIn("全文段落数", content)
                self.assertIn("参与查重段落数", content)
                self.assertIn("招标已排除段落数", content)

            # GUI offscreen 验证（若环境未跳过 GUI 测试）
            if os.environ.get("BID_CHECKER_SKIP_GUI_TESTS") != "1":
                from PySide6.QtCore import QEventLoop, QTimer
                from PySide6.QtWidgets import QApplication, QLabel

                from bid_checker.gui.main_window import MainWindow
                from bid_checker.gui.styles import APP_STYLESHEET, apply_app_font

                app = QApplication.instance() or QApplication(sys.argv)
                apply_app_font(app)  # type: ignore[arg-type]
                app.setStyleSheet(APP_STYLESHEET)  # type: ignore[union-attr]

                win = MainWindow(
                    ocr_backend=DisabledOCRBackend("GUI 回归快速模式"),
                    suppress_dialogs=True,
                    whitelist_path=os.path.join(tmpdir, "gui_reg_wl.json"),
                )
                win.set_bid_files([bid_1, bid_2])
                win.set_tender_files([tender_path])

                loop = QEventLoop()
                outcome = {"status": "timeout"}

                def _ok(_r) -> None:
                    outcome["status"] = "completed"
                    loop.quit()

                def _fail(_e: str) -> None:
                    outcome["status"] = "failed"
                    loop.quit()

                win.check_completed.connect(_ok)
                win.check_failed.connect(_fail)
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(loop.quit)
                timer.start(30000)
                win.start_check()
                loop.exec()
                timer.stop()

                self.assertEqual(outcome["status"], "completed")
                self.assertIn("两份文件几乎完全相同（含招标原文部分）", win.warning_banner_text)
                self.assertEqual(win.alert_frame.objectName(), "ErrorBanner")

                # KPI 区展示「全文一致性」
                kpi_texts = "\n".join(lbl.text() for lbl in win.kpi_container.findChildren(QLabel))
                self.assertIn("全文一致性", kpi_texts)
                self.assertIn("100.0%", kpi_texts)

                # 全文一致性矩阵展示 100.0%
                self.assertIn("100.0%", win.full_text_matrix_table.item(0, 1).text())

                # 参检文件表展示三项段落计数且数值与模型属性一致
                headers = [
                    win.docs_table.horizontalHeaderItem(c).text()
                    for c in range(win.docs_table.columnCount())
                ]
                self.assertIn("全文段落数", headers)
                self.assertIn("参与查重段落数", headers)
                self.assertIn("招标已排除段落数", headers)
                c_total = headers.index("全文段落数")
                c_active = headers.index("参与查重段落数")
                c_excluded = headers.index("招标已排除段落数")
                self.assertEqual(win.docs_table.item(0, c_total).text(), "7 段")
                self.assertEqual(win.docs_table.item(0, c_active).text(), "1 段")
                self.assertEqual(win.docs_table.item(0, c_excluded).text(), "6 段")
                win.close()

    def test_f_full_text_similarity_edge_cases_and_near_sentence_tightening(self) -> None:
        """(f) 验证：少量改字接近 100%、重复段落按多重集计数、扫描件/空文档返回 None、近似句不误吞。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. 空文档与扫描件返回 None（不返回假 0 或假 100）
            empty_docx = _write_docx(os.path.join(tmpdir, "empty.docx"), "", [])
            normal_docx = _write_docx(
                os.path.join(tmpdir, "normal.docx"),
                "第一章",
                ["本公司具备完整通信系统集成资质并承诺按期高质量完成本次工程全部交付目标。"],
            )
            scanned_pdf = os.path.join(tmpdir, "scanned.pdf")
            pdf = fitz.open()
            pdf.new_page(width=595, height=842)
            pdf.save(scanned_pdf)
            pdf.close()

            engine = BidCheckEngine(ocr_backend=DisabledOCRBackend("边缘测试"))
            rep_empty = engine.check_files([empty_docx, normal_docx])
            self.assertIsNone(rep_empty.pairwise_summaries[0].full_text_similarity)

            rep_scan = engine.check_files([normal_docx, scanned_pdf])
            self.assertIsNone(rep_scan.pairwise_summaries[0].full_text_similarity)

            # 2. 少量改字仍接近 100%；重复段落通过多重集计数区分（不为 100%）
            base_paras = [
                f"第{i}章实施方案详述：我司采用分级分域安全架构建设本次政务云灾备中心，确保业务连续性指标达到百分之九十九点九九。"
                for i in range(1, 6)
            ]
            minor_edit_paras = list(base_paras)
            minor_edit_paras[0] = minor_edit_paras[0].replace("政务云", "智慧云")
            dup_para_doc_paras = base_paras + base_paras  # 重复一遍相同段落

            p_base = _write_docx(os.path.join(tmpdir, "base.docx"), "方案", base_paras)
            p_minor = _write_docx(os.path.join(tmpdir, "minor.docx"), "方案", minor_edit_paras)
            p_dup = _write_docx(os.path.join(tmpdir, "dup.docx"), "方案", dup_para_doc_paras)

            rep_edge = engine.check_files([p_base, p_minor, p_dup])
            sim_minor = rep_edge.full_text_matrix[("D1", "D2")]
            sim_dup = rep_edge.full_text_matrix[("D1", "D3")]
            self.assertIsNotNone(sim_minor)
            self.assertIsNotNone(sim_dup)
            assert sim_minor is not None and sim_dup is not None
            self.assertGreater(sim_minor, 0.95)
            self.assertLess(sim_minor, 1.0)
            # 重复一遍所有段落 -> 多重集 Dice 应接近 2/3 (~0.67)，绝不能因为集合去重误算成 100%
            self.assertLess(sim_dup, 0.75)
            self.assertGreater(sim_dup, 0.60)

            # 3. 近似句排除收紧验证：长招标段里零散出现的常用 2/3-gram 不得误吞独立句子
            huge_tender_para = (
                "投标人必须严格遵守国家法律法规及采购文件规定，在项目实施周期内做好进度控制与质量管理，"
                "建立完善的安全文明施工保障制度；所有隐蔽工程验收前应向监理提交书面申请，"
                "核心设备到货时须查验原厂序列号与出厂检验报告；运维阶段提供热线电话支持与季度巡检报告，"
                "出现重大故障时四小时内抵达现场完成应急抢修并形成故障复盘文档归档保存。"
            )
            # 由招标段里零散词组拼成的完全不同语义句（局部顺序重合极低，不应被近似句排除误吞）
            scattered_bid_para = (
                "本项目应急抢修方案结合季度巡检报告和原厂序列号核验，专门面向质量管理与隐蔽工程实施周期设计。"
            )
            t_big = _write_docx(os.path.join(tmpdir, "t_big.docx"), "招标要求", [huge_tender_para])
            b_sc1 = _write_docx(os.path.join(tmpdir, "b_sc1.docx"), "自编方案", [scattered_bid_para])
            b_sc2 = _write_docx(os.path.join(tmpdir, "b_sc2.docx"), "自编方案", [scattered_bid_para])

            rep_sc = engine.check_files([b_sc1, b_sc2], tender_files=[t_big])
            for d in rep_sc.documents:
                self.assertEqual(d.active_paragraph_count, 1)
                self.assertEqual(d.tender_excluded_paragraph_count, 0)
            self.assertEqual(len(rep_sc.all_text_groups), 1)


if __name__ == "__main__":
    unittest.main()
