"""PySide6 中文桌面端无头（offscreen）冒烟与功能验收测试。

运行方式：
    QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest tests/test_gui_smoke.py -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import fitz
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QLabel

from bid_checker.gui.main_window import MainWindow
from bid_checker.gui.styles import APP_STYLESHEET, apply_app_font
from bid_checker.ocr import RapidOCRBackend
from scripts.generate_samples import _img_to_bytes, _make_architecture_diagram, generate_all

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT_DIR, "samples")


def _wait_for_worker(window: MainWindow, timeout_ms: int = 45000) -> str:
    """使用 QEventLoop 等待后台查重线程结束，返回 'completed' / 'failed' / 'timeout'。"""
    loop = QEventLoop()
    outcome = {"status": "timeout"}

    def _on_ok(_report) -> None:
        outcome["status"] = "completed"
        loop.quit()

    def _on_fail(_err: str) -> None:
        outcome["status"] = "failed"
        loop.quit()

    window.check_completed.connect(_on_ok)
    window.check_failed.connect(_on_fail)

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)

    try:
        loop.exec()
    finally:
        timer.stop()
        try:
            window.check_completed.disconnect(_on_ok)
        except Exception:
            pass
        try:
            window.check_failed.disconnect(_on_fail)
        except Exception:
            pass
    return outcome["status"]


@unittest.skipIf(
    os.environ.get("BID_CHECKER_SKIP_GUI_TESTS") == "1",
    "已通过环境变量 BID_CHECKER_SKIP_GUI_TESTS=1 跳过 GUI 测试",
)
class TestGuiHeadlessSmoke(unittest.TestCase):
    """在 QT_QPA_PLATFORM=offscreen 下完整验证主窗口构造、后台查重、白名单重算、导出与异常提示。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(sys.argv)
        apply_app_font(cls.app)  # type: ignore[arg-type]
        cls.app.setStyleSheet(APP_STYLESHEET)  # type: ignore[union-attr]
        cls._wl_tmpdir = tempfile.TemporaryDirectory()
        cls.path_a, cls.path_b, cls.path_c, cls.path_tender = generate_all(SAMPLES_DIR)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._wl_tmpdir.cleanup()

    def _temp_wl_path(self, name: str) -> str:
        return os.path.join(self._wl_tmpdir.name, name)

    def test_gui_multi_mode_samples_ocr_whitelist_and_export(self) -> None:
        """主窗口载入 3 份样本 + 1 份招标基准跑通查重，断言矩阵/三方共同/证书编号/折叠审计/白名单/导出均生效。"""
        win = MainWindow(
            ocr_backend=RapidOCRBackend(),
            suppress_dialogs=True,
            whitelist_path=self._temp_wl_path("smoke_multi_wl.json"),
        )
        win.show()
        self.assertEqual(win.windowTitle(), "宁波联通标书本地离线查重系统")
        app_title_lbl = win.findChild(QLabel, "AppTitle")
        self.assertIsNotNone(app_title_lbl)
        assert app_title_lbl is not None
        self.assertEqual(app_title_lbl.text(), "宁波联通标书本地离线查重系统")
        win.set_bid_files([self.path_a, self.path_b, self.path_c])
        win.set_tender_files([self.path_tender])

        # 自动模式切换（无需用户手工选择模式）
        self.assertIn("多份矩阵", win.mode_pill.text())
        self.assertEqual(len(win.bid_drop_zone.files()), 3)
        self.assertEqual(len(win.tender_drop_zone.files()), 1)

        # 后台线程执行查重
        win.start_check()
        status = _wait_for_worker(win)
        self.assertEqual(status, "completed")
        self.assertIsNotNone(win.current_report)
        assert win.current_report is not None

        # 1. 核心结果出现在界面数据与控件中
        self.assertEqual(win.current_report.mode, "multi")
        self.assertEqual(win.result_stack.currentIndex(), 1)
        self.assertEqual(win.text_matrix_table.rowCount(), 3)
        self.assertEqual(win.image_matrix_table.rowCount(), 3)
        # 招标文件不得出现在两两矩阵表头中
        for c in range(win.text_matrix_table.columnCount()):
            hdr = win.text_matrix_table.horizontalHeaderItem(c).text()
            self.assertNotIn("tender_招标文件", hdr)

        # 三方共同文字重复出现在文字重复对照列表中
        self.assertGreaterEqual(win.text_match_list.count(), 1)
        first_text_item = win.text_match_list.item(0).text()
        self.assertIn("3方共同", first_text_item)

        # 证书编号 ISO9001-2024-CN-88912 出现在图片重复组界面控件文本中
        img_labels = [
            lbl.text() for lbl in win.image_groups_container.findChildren(QLabel)
        ]
        joined_img_ui = "\n".join(img_labels)
        self.assertIn("ISO9001-2024-CN-88912", joined_img_ui)
        self.assertIn("高风险", joined_img_ui)
        self.assertIn("3方共同重复", joined_img_ui)

        # 文档痕迹线索出现在界面中
        meta_items = [
            win.metadata_findings_list.item(i).text()
            for i in range(win.metadata_findings_list.count())
        ]
        self.assertTrue(any("张伟" in s for s in meta_items))

        # 「与招标文件一致，已排除」默认折叠且数据完整，可展开审计
        self.assertFalse(win.tender_collapse_overview.is_expanded())
        self.assertFalse(win.tender_text_collapse.is_expanded())
        self.assertFalse(win.tender_img_collapse.is_expanded())
        self.assertEqual(win.tender_text_table.rowCount(), 5)
        self.assertEqual(win.tender_img_table.rowCount(), 3)
        win.tender_collapse_overview.set_expanded(True)
        self.assertTrue(win.tender_collapse_overview.is_expanded())

        # 2. 白名单标记忽略（图片 + 段落）后即时重算更新界面统计，清空后还原
        orig_img_groups = len(win.current_report.all_image_groups)
        orig_txt_groups = len(win.current_report.all_text_groups)
        self.assertEqual(orig_img_groups, 2)
        self.assertEqual(orig_txt_groups, 3)

        win.ignore_image_group(win.current_report.all_image_groups[0])
        self.assertEqual(len(win.current_report.all_image_groups), 1)
        self.assertIn("图片重复组 (1)", win.tabs.tabText(2))

        common_blk = win.current_report.common_text_groups[0].blocks[0]
        win.ignore_text_norm(common_blk.normalized_text, "忽略测试段落")
        self.assertEqual(len(win.current_report.common_text_groups), 0)
        self.assertEqual(len(win.current_report.all_text_groups), 2)

        win.clear_whitelist()
        self.assertEqual(len(win.current_report.all_image_groups), orig_img_groups)
        self.assertEqual(len(win.current_report.all_text_groups), orig_txt_groups)

        # 3. HTML（含缩略图）与 Markdown 导出验证
        with tempfile.TemporaryDirectory() as tmpdir:
            html_path = os.path.join(tmpdir, "gui_report.html")
            md_path = os.path.join(tmpdir, "gui_report.md")
            win.export_html_to(html_path)
            win.export_markdown_to(md_path)

            self.assertTrue(os.path.isfile(html_path))
            self.assertTrue(os.path.isfile(md_path))
            with open(html_path, "r", encoding="utf-8") as fh:
                html_text = fh.read()
            self.assertIn("<title>宁波联通标书本地离线查重系统 -", html_text)
            self.assertIn("<h1>宁波联通标书本地离线查重系统</h1>", html_text)
            self.assertIn("data:image/jpeg;base64,", html_text)
            self.assertIn("ISO9001-2024-CN-88912", html_text)
            with open(md_path, "r", encoding="utf-8") as fh:
                md_text = fh.read()
            self.assertTrue(md_text.startswith("# 宁波联通标书本地离线查重系统\n"))
            self.assertIn("ISO9001-2024-CN-88912", md_text)

        win.close()

    def test_gui_pair_mode_auto_switch(self) -> None:
        """导入 2 份投标文件时自动切换为双份核对模式。"""
        win = MainWindow(
            ocr_backend=RapidOCRBackend(),
            suppress_dialogs=True,
            whitelist_path=self._temp_wl_path("smoke_pair_wl.json"),
        )
        win.set_bid_files([self.path_a, self.path_b])
        self.assertIn("双份左右核对模式", win.mode_pill.text())

        win.start_check()
        self.assertEqual(_wait_for_worker(win), "completed")
        assert win.current_report is not None
        self.assertEqual(win.current_report.mode, "pair")
        self.assertEqual(win.text_matrix_table.rowCount(), 2)
        win.close()

    def test_gui_corrupted_file_and_scanned_pdf_chinese_alerts(self) -> None:
        """损坏文件与扫描版 PDF 须给出明确中文提示，界面不崩溃。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            corrupt_docx = os.path.join(tmpdir, "corrupted_file.docx")
            with open(corrupt_docx, "wb") as fh:
                fh.write(b"this is not a valid zip docx file")

            win = MainWindow(
                ocr_backend=RapidOCRBackend(),
                suppress_dialogs=True,
                whitelist_path=os.path.join(tmpdir, "corrupt_wl.json"),
            )
            win.set_bid_files([self.path_a, corrupt_docx])
            win.start_check()
            self.assertEqual(_wait_for_worker(win), "failed")
            self.assertIn("无法解析 Word 文件", win.last_error_message)
            self.assertIn("corrupted_file.docx", win.warning_banner_text)
            win.close()

            # 扫描版 PDF 告警提示
            scanned_pdf = os.path.join(tmpdir, "scanned_only.pdf")
            img_bytes = _img_to_bytes(_make_architecture_diagram(), "JPEG", quality=85)
            pdf = fitz.open()
            page = pdf.new_page(width=595, height=842)
            page.insert_image(fitz.Rect(30, 80, 565, 455), stream=img_bytes)
            pdf.save(scanned_pdf)
            pdf.close()

            win2 = MainWindow(
                ocr_backend=RapidOCRBackend(),
                suppress_dialogs=True,
                whitelist_path=os.path.join(tmpdir, "scanned_wl.json"),
            )
            win2.set_bid_files([self.path_a, scanned_pdf])
            win2.start_check()
            self.assertEqual(_wait_for_worker(win2), "completed")
            self.assertIn("扫描版 PDF", win2.warning_banner_text)
            self.assertEqual(win2.text_matrix_table.item(0, 1).text(), "N/A（扫描件）")
            win2.close()


if __name__ == "__main__":
    unittest.main()
