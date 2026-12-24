"""白名单本地持久化自动化测试。

覆盖场景：
1. 跨平台默认路径解析（Path.home() / ".bid-checker" / "whitelist.json"）与环境变量覆盖；
2. 隐私保护：落盘 JSON 仅存 SHA-256 / pHash 哈希指纹与短标识，绝不存储标书正文原文；
3. 保存 -> 重新加载 -> 仍生效（引擎层 + GUI 重启模拟）；
4. 清除全部持久化白名单后失效（含重启后仍保持为空、原重复项重新检出）；
5. 配置文件损坏时绝不崩溃（非法 JSON、空文件、类型错乱、坏条目、目录占位、GUI 安全启动与恢复）。

运行方式：
    QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest tests/test_whitelist_persistence.py -v
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from bid_checker.engine import BidCheckEngine, filter_report_with_whitelist
from bid_checker.gui.main_window import MainWindow
from bid_checker.gui.styles import APP_STYLESHEET, apply_app_font
from bid_checker.gui.widgets import WhitelistManagerDialog
from bid_checker.ocr import DisabledOCRBackend
from bid_checker.whitelist import (
    WHITELIST_ENV_VAR,
    WhitelistStore,
    default_whitelist_path,
    text_fingerprint,
)
from scripts.generate_samples import COMMON_EXACT_PARA, generate_all

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT_DIR, "samples")


def _wait_worker(window: MainWindow, timeout_ms: int = 30000) -> str:
    loop = QEventLoop()
    result = {"status": "timeout"}

    def _ok(_rep) -> None:
        result["status"] = "completed"
        loop.quit()

    def _fail(_err: str) -> None:
        result["status"] = "failed"
        loop.quit()

    window.check_completed.connect(_ok)
    window.check_failed.connect(_fail)

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    try:
        loop.exec()
    finally:
        timer.stop()
        try:
            window.check_completed.disconnect(_ok)
        except Exception:
            pass
        try:
            window.check_failed.disconnect(_fail)
        except Exception:
            pass
    return result["status"]


class TestWhitelistStorePersistence(unittest.TestCase):
    """白名单存储层单元测试：路径逻辑、隐私边界、保存重读、清除失效、损坏容错。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.path_a, cls.path_b, cls.path_c, cls.path_tender = generate_all(SAMPLES_DIR)
        # 复用一份无 OCR 基线报告加速白名单引擎重算断言
        cls.base_report = BidCheckEngine(ocr_backend=DisabledOCRBackend("单元测试快速模式")).check_files(
            [cls.path_a, cls.path_b, cls.path_c],
            tender_files=[cls.path_tender],
        )

    def test_default_path_uses_path_home_and_supports_env_override(self) -> None:
        """默认路径跨平台使用 Path.home() / '.bid-checker' / 'whitelist.json'，支持环境变量覆盖。"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(WHITELIST_ENV_VAR, None)
            expected = Path.home() / ".bid-checker" / "whitelist.json"
            self.assertEqual(default_whitelist_path(), expected)

        with tempfile.TemporaryDirectory() as tmpdir:
            custom = os.path.join(tmpdir, "custom_wl.json")
            with mock.patch.dict(os.environ, {WHITELIST_ENV_VAR: custom}, clear=False):
                self.assertEqual(default_whitelist_path(), Path(custom))

    def test_save_reload_effective_privacy_and_clear(self) -> None:
        """保存 -> 重新加载 -> 仍生效；不存标书原文；清除后重新加载失效。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            wl_path = Path(tmpdir) / ".bid-checker" / "whitelist.json"
            store = WhitelistStore.load(wl_path)
            self.assertEqual(store.total_count, 0)
            self.assertEqual(store.load_warning, "")

            # 选取一条三方共同重复段落与一组三方共同重复图片加入白名单
            common_blk = self.base_report.common_text_groups[0].blocks[0]
            cert_grp = self.base_report.common_image_groups[0]

            fp = store.add_text(
                common_blk.normalized_text,
                short_label=f"[段落] {common_blk.doc_name} · {common_blk.location} ({common_blk.char_len}字)",
                char_len=common_blk.char_len,
            )
            self.assertEqual(fp, text_fingerprint(common_blk.normalized_text))
            self.assertEqual(len(fp), 64)

            shas = [im.sha256 for im in cert_grp.images if im.sha256]
            phashes = [im.phash for im in cert_grp.images if im.phash]
            store.add_image("GRP:IG1", shas, phashes, short_label="[图片组 IG1] 3 份共同证书")
            saved_path = store.save()
            self.assertTrue(saved_path.is_file())

            # 隐私检查：落盘文件内容仅含哈希指纹与短标识，绝不含标书正文片段
            raw_json = saved_path.read_text(encoding="utf-8")
            self.assertIn(fp, raw_json)
            self.assertNotIn(COMMON_EXACT_PARA, raw_json)
            self.assertNotIn("双活容灾架构", raw_json)
            self.assertNotIn(common_blk.normalized_text, raw_json)

            # 模拟软件重启：从磁盘重新加载白名单并过滤基线报告 -> 仍生效
            reloaded = WhitelistStore.load(wl_path)
            self.assertEqual(reloaded.load_warning, "")
            self.assertEqual(reloaded.total_count, 2)
            self.assertIn(fp, reloaded.text_fingerprints())

            filtered = filter_report_with_whitelist(self.base_report, whitelist_store=reloaded)
            self.assertEqual(len(filtered.common_text_groups), 0)
            self.assertEqual(len(filtered.all_text_groups), len(self.base_report.all_text_groups) - 1)
            self.assertEqual(len(filtered.common_image_groups), 0)
            self.assertEqual(len(filtered.all_image_groups), len(self.base_report.all_image_groups) - 1)

            # 清除全部持久化白名单 -> 再次重新加载后失效，原重复项恢复检出
            reloaded.clear(persist=True)
            after_clear = WhitelistStore.load(wl_path)
            self.assertEqual(after_clear.total_count, 0)
            restored = filter_report_with_whitelist(self.base_report, whitelist_store=after_clear)
            self.assertEqual(len(restored.common_text_groups), len(self.base_report.common_text_groups))
            self.assertEqual(len(restored.all_text_groups), len(self.base_report.all_text_groups))
            self.assertEqual(len(restored.common_image_groups), len(self.base_report.common_image_groups))
            self.assertEqual(len(restored.all_image_groups), len(self.base_report.all_image_groups))

    def test_corrupted_config_files_never_crash(self) -> None:
        """配置文件为空、JSON 损坏、结构异常、坏条目或目录占位时均不崩溃并给出明确中文警告。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. 非法 JSON 语法
            p_bad_json = Path(tmpdir) / "bad_json.json"
            p_bad_json.write_text("{not valid json!!!", encoding="utf-8")
            s1 = WhitelistStore.load(p_bad_json)
            self.assertEqual(s1.total_count, 0)
            self.assertIn("损坏", s1.load_warning)

            # 2. 空文件
            p_empty = Path(tmpdir) / "empty.json"
            p_empty.write_text("   \n", encoding="utf-8")
            s2 = WhitelistStore.load(p_empty)
            self.assertEqual(s2.total_count, 0)
            self.assertTrue(bool(s2.load_warning))

            # 3. 根结构不是对象（JSON 数组）
            p_list = Path(tmpdir) / "list_root.json"
            p_list.write_text("[1, 2, 3]", encoding="utf-8")
            s3 = WhitelistStore.load(p_list)
            self.assertEqual(s3.total_count, 0)
            self.assertIn("无效", s3.load_warning)

            # 4. 非 UTF-8 二进制垃圾字节
            p_bin = Path(tmpdir) / "binary.json"
            p_bin.write_bytes(b"\xff\xfe\x00\x80\x81invalid")
            s4 = WhitelistStore.load(p_bin)
            self.assertEqual(s4.total_count, 0)
            self.assertTrue(bool(s4.load_warning))

            # 5. 部分条目损坏 + 部分条目合法：保留合法项、跳过坏条目不崩溃
            valid_fp = text_fingerprint("有效测试规范化文本内容示例")
            mixed_payload = {
                "version": 1,
                "texts": {
                    "not-a-sha256": {"fingerprint": "short_bad", "label": "坏指纹"},
                    "broken-entry": "should_be_dict",
                    valid_fp: {"fingerprint": valid_fp, "char_len": 12, "label": "[段落] 合法项"},
                },
                "images": {
                    "empty_hashes": {"rule_id": "empty_hashes", "sha256": [], "phash": []},
                    "valid_img": {
                        "rule_id": "IMG:123456",
                        "sha256": ["a" * 64],
                        "phash": ["0123456789abcdef"],
                        "label": "[图片] 合法项",
                    },
                },
            }
            p_mixed = Path(tmpdir) / "mixed.json"
            p_mixed.write_text(json.dumps(mixed_payload, ensure_ascii=False), encoding="utf-8")
            s5 = WhitelistStore.load(p_mixed)
            self.assertEqual(len(s5.texts), 1)
            self.assertIn(valid_fp, s5.texts)
            self.assertEqual(len(s5.images), 1)
            self.assertIn("IMG:123456", s5.images)
            self.assertIn("部分损坏", s5.load_warning)

            # 6. 路径本身是目录也不崩溃
            p_dir = Path(tmpdir) / "as_dir"
            p_dir.mkdir()
            s6 = WhitelistStore.load(p_dir)
            self.assertEqual(s6.total_count, 0)
            self.assertIn("目录", s6.load_warning)

            # 7. 损坏文件后续调用 clear(persist=True) 可恢复成合法空 JSON
            s1.clear(persist=True)
            repaired = WhitelistStore.load(p_bad_json)
            self.assertEqual(repaired.total_count, 0)
            self.assertEqual(repaired.load_warning, "")


@unittest.skipIf(
    os.environ.get("BID_CHECKER_SKIP_GUI_TESTS") == "1",
    "已通过环境变量 BID_CHECKER_SKIP_GUI_TESTS=1 跳过 GUI 测试",
)
class TestGuiWhitelistPersistence(unittest.TestCase):
    """GUI 端到端持久化验收：标记忽略 -> 重启窗口自动生效 -> 清除后重启失效 -> 损坏配置安全启动。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(sys.argv)
        apply_app_font(cls.app)  # type: ignore[arg-type]
        cls.app.setStyleSheet(APP_STYLESHEET)  # type: ignore[union-attr]
        cls.path_a, cls.path_b, cls.path_c, cls.path_tender = generate_all(SAMPLES_DIR)

    def test_gui_restart_persists_whitelist_and_clear_removes_it(self) -> None:
        """在界面标记忽略段落与图片 -> 关闭并重新构造 MainWindow（模拟重启）-> 仍生效 -> 清除后重启失效。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            wl_path = Path(tmpdir) / "gui_whitelist.json"

            # 第一次启动：跑查重并在界面忽略 1 个段落 + 1 组图片
            win1 = MainWindow(
                ocr_backend=DisabledOCRBackend("白名单持久化测试快速模式"),
                suppress_dialogs=True,
                whitelist_path=wl_path,
            )
            win1.set_bid_files([self.path_a, self.path_b, self.path_c])
            win1.set_tender_files([self.path_tender])
            win1.start_check()
            self.assertEqual(_wait_worker(win1), "completed")
            assert win1.current_report is not None

            orig_txt_groups = len(win1.current_report.all_text_groups)
            orig_img_groups = len(win1.current_report.all_image_groups)
            self.assertEqual(orig_txt_groups, 3)
            self.assertEqual(orig_img_groups, 2)

            # 通过界面选中三方共同重复段落并触发忽略按钮逻辑
            win1.text_match_list.setCurrentRow(0)
            win1._on_ignore_selected_text()
            win1.ignore_image_group(win1.current_report.all_image_groups[0])

            self.assertEqual(len(win1.current_report.common_text_groups), 0)
            self.assertEqual(len(win1.current_report.all_text_groups), 2)
            self.assertEqual(len(win1.current_report.all_image_groups), 1)
            self.assertTrue(wl_path.is_file())

            # 验证落盘文件不含标书正文
            disk_text = wl_path.read_text(encoding="utf-8")
            self.assertNotIn("双活容灾架构", disk_text)
            self.assertNotIn(COMMON_EXACT_PARA, disk_text)
            win1.close()

            # 第二次启动（模拟软件重启）：自动加载白名单，无需再次标记即生效
            win2 = MainWindow(
                ocr_backend=DisabledOCRBackend("白名单持久化测试快速模式"),
                suppress_dialogs=True,
                whitelist_path=wl_path,
            )
            self.assertEqual(win2.whitelist_store.total_count, 2)
            self.assertIn("白名单 (2)", win2.whitelist_btn.text())
            self.assertTrue(win2.whitelist_btn.isEnabled())

            win2.set_bid_files([self.path_a, self.path_b, self.path_c])
            win2.set_tender_files([self.path_tender])
            win2.start_check()
            self.assertEqual(_wait_worker(win2), "completed")
            assert win2.current_report is not None
            self.assertEqual(len(win2.current_report.common_text_groups), 0)
            self.assertEqual(len(win2.current_report.all_text_groups), 2)
            self.assertEqual(len(win2.current_report.all_image_groups), 1)

            # 通过白名单管理对话框触发「清除全部持久化白名单并重算」
            dlg = WhitelistManagerDialog(
                get_ignored_texts=win2.whitelist_store.text_labels,
                get_ignored_images=win2.whitelist_store.image_labels,
                on_restore_text=win2.restore_whitelist_text,
                on_restore_image=win2.restore_whitelist_image,
                on_clear_all=win2.clear_whitelist,
                config_path=str(win2.whitelist_store.path),
                parent=win2,
            )
            dlg.clear_all_btn.click()
            dlg.close()

            self.assertEqual(win2.whitelist_store.total_count, 0)
            self.assertEqual(len(win2.current_report.all_text_groups), orig_txt_groups)
            self.assertEqual(len(win2.current_report.all_image_groups), orig_img_groups)
            win2.close()

            # 第三次启动：确认清除已持久化生效，不再自动忽略
            win3 = MainWindow(
                ocr_backend=DisabledOCRBackend("白名单持久化测试快速模式"),
                suppress_dialogs=True,
                whitelist_path=wl_path,
            )
            self.assertEqual(win3.whitelist_store.total_count, 0)
            win3.set_bid_files([self.path_a, self.path_b, self.path_c])
            win3.set_tender_files([self.path_tender])
            win3.start_check()
            self.assertEqual(_wait_worker(win3), "completed")
            assert win3.current_report is not None
            self.assertEqual(len(win3.current_report.all_text_groups), orig_txt_groups)
            self.assertEqual(len(win3.current_report.all_image_groups), orig_img_groups)
            win3.close()

    def test_gui_starts_safely_with_corrupted_whitelist_file(self) -> None:
        """配置文件损坏时主窗口不崩溃，顶部给出温和警告提示，且清除后可恢复正常。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_wl = Path(tmpdir) / "corrupted_whitelist.json"
            bad_wl.write_text("{corrupted: [json", encoding="utf-8")

            win = MainWindow(
                ocr_backend=DisabledOCRBackend("损坏配置测试"),
                suppress_dialogs=True,
                whitelist_path=bad_wl,
            )
            self.assertEqual(win.whitelist_store.total_count, 0)
            self.assertIn("损坏", win.warning_banner_text)
            self.assertIn("白名单 (0)", win.whitelist_btn.text())

            # 清除后磁盘文件恢复为合法 JSON
            win.clear_whitelist()
            reloaded = WhitelistStore.load(bad_wl)
            self.assertEqual(reloaded.load_warning, "")
            self.assertEqual(reloaded.total_count, 0)
            win.close()


if __name__ == "__main__":
    unittest.main()
