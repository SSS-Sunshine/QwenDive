"""Tests for Windows Power-User OS Interface, OCR word-span grounding, and Dynamic Skill Playbooks."""
from __future__ import annotations

import sys
import threading
import unittest
from unittest.mock import Mock, patch

from client.win_ocr import find_text_center, group_ocr_tokens
from client.win_os_interface import (
    execute_browser_op,
    execute_system_op,
    execute_window_op,
    resolve_settings_uri,
)
from server.windows_skills import build_windows_skill_hint, classify_windows_domain


class WinOCRMatchingTests(unittest.TestCase):
    def setUp(self):
        # Simulated WinRT OCR output of a navigation bar with Chinese words separated by spaces/gaps
        self.lines = [
            {
                "text": "首 页   自 定 义 游 戏   天 梯   观 战",
                "words": [
                    {"t": "首", "x": 100, "y": 40, "w": 20, "h": 24},
                    {"t": "页", "x": 122, "y": 40, "w": 20, "h": 24},
                    # Large horizontal gap (>1.45*24=35px) separates next button!
                    {"t": "自", "x": 240, "y": 40, "w": 20, "h": 24},
                    {"t": "定", "x": 262, "y": 40, "w": 20, "h": 24},
                    {"t": "义", "x": 284, "y": 40, "w": 20, "h": 24},
                    {"t": "游", "x": 306, "y": 40, "w": 20, "h": 24},
                    {"t": "戏", "x": 328, "y": 40, "w": 20, "h": 24},
                    # Next tab
                    {"t": "天", "x": 450, "y": 40, "w": 20, "h": 24},
                    {"t": "梯", "x": 472, "y": 40, "w": 20, "h": 24},
                ],
            },
            {
                "text": "Start Match",
                "words": [
                    {"t": "Start", "x": 800, "y": 500, "w": 60, "h": 28},
                    {"t": "Match", "x": 868, "y": 500, "w": 70, "h": 28},
                ],
            },
        ]

    def test_gap_aware_grouping_splits_nav_buttons(self):
        anchors = group_ocr_tokens(self.lines, 1920, 1080)
        labels = [a["n"] for a in anchors]
        self.assertEqual(labels, ["首页", "自定义游戏", "天梯", "Start Match"])
        # Exact center of "自定义游戏" span [240..348] = 294 -> round(294*1000/1920) = 153
        custom = anchors[1]
        self.assertEqual(custom["x"], round(294 * 1000 / 1920))
        self.assertEqual(custom["y"], round(52 * 1000 / 1080))

    def test_find_text_center_hits_exact_word_span_not_whole_line(self):
        hit = find_text_center(self.lines, "自定义游戏", 1920, 1080)
        self.assertIsNotNone(hit)
        px, py, matched = hit
        self.assertEqual(matched, "自定义游戏")
        self.assertEqual((px, py), (294, 52))

    def test_find_text_center_handles_english_case_insensitive(self):
        hit = find_text_center(self.lines, "start match", 1920, 1080)
        self.assertIsNotNone(hit)
        self.assertEqual((hit[0], hit[1]), (869, 514))


class WinOSInterfaceTests(unittest.TestCase):
    def test_settings_uri_resolution(self):
        self.assertEqual(resolve_settings_uri("蓝牙"), "ms-settings:bluetooth")
        self.assertEqual(resolve_settings_uri("Wi-Fi"), "ms-settings:network-wifi")
        self.assertEqual(resolve_settings_uri("显示分辨率"), "ms-settings:display")
        self.assertEqual(resolve_settings_uri("ms-settings:sound"), "ms-settings:sound")

    def test_window_op_dispatches_semantic_shortcuts(self):
        hk = Mock()
        ok, desc = execute_window_op("snap_left", hotkey_fn=hk)
        self.assertTrue(ok)
        self.assertEqual(desc, "window:snap_left")
        hk.assert_called_once_with(["win", "left"])

    def test_browser_op_find_and_switch_tab(self):
        hk = Mock()
        typer = Mock()
        ok1, _ = execute_browser_op("find", query="Qwen4", hotkey_fn=hk, type_fn=typer)
        self.assertTrue(ok1)
        typer.assert_called_once_with("Qwen4")
        hk.reset_mock()
        ok2, _ = execute_browser_op("switch_tab", tab_index=3, hotkey_fn=hk, type_fn=typer)
        self.assertTrue(ok2)
        hk.assert_called_once_with(["ctrl", "3"])

    def test_system_op_settings_and_volume(self):
        started = []
        vks = []
        ok1, desc1, _ = execute_system_op(
            "settings", value="蓝牙", hotkey_fn=Mock(), startfile_fn=started.append
        )
        self.assertTrue(ok1)
        self.assertEqual(started, ["ms-settings:bluetooth"])
        self.assertIn("ms-settings:bluetooth", desc1)

        ok2, _, _ = execute_system_op(
            "volume_mute", hotkey_fn=Mock(), send_vk_fn=lambda vk, up: vks.append((vk, up))
        )
        self.assertTrue(ok2)
        self.assertEqual(vks, [(0xAD, False), (0xAD, True)])


class WindowsSkillsPlaybookTests(unittest.TestCase):
    def test_visual_only_domain_recommends_click_text(self):
        ctx = {"foreground_title": "GameLauncher.exe | 平台大厅", "uia": [], "uipi_blocked": False}
        domains = classify_windows_domain(ctx, "点自定义游戏")
        self.assertIn("visual_only", domains)
        hint = build_windows_skill_hint(ctx, "点自定义游戏")
        self.assertIn("click_text", hint)

    def test_browser_and_settings_domains(self):
        ctx = {"foreground_title": "msedge.exe | bilibili", "uia": [{"id": "u1"}]}
        self.assertEqual(classify_windows_domain(ctx, "关闭当前标签页"), ["browser"])
        hint = build_windows_skill_hint(ctx, "关闭当前标签页")
        self.assertIn("browser_op", hint)

        ctx_sys = {"foreground_title": "Program Manager", "uia": []}
        self.assertIn("system_settings", classify_windows_domain(ctx_sys, "帮我打开蓝牙设置"))
        self.assertIn("system_op", build_windows_skill_hint(ctx_sys, "帮我打开蓝牙设置"))

    def test_uipi_elevated_domain_takes_top_priority(self):
        ctx = {"foreground_title": "Taskmgr.exe | 任务管理器", "uia": [], "uipi_blocked": True}
        self.assertEqual(classify_windows_domain(ctx, "点结束任务")[0], "uipi_elevated")
        self.assertIn("[WIN_SKILL:UIPI]", build_windows_skill_hint(ctx, "点结束任务"))

    def test_scroll_and_find_box_with_casual_kankan_is_not_misrouted_to_qa(self):
        from server.duplex_lanes import classify_duplex_intent

        utterance = "你这个好像是弹幕功能，你再往下滑一滑呢，你看看能不能找到评论框呢"
        self.assertEqual(classify_duplex_intent(utterance, actuator_busy=True), "steering")
        self.assertEqual(classify_duplex_intent(utterance, actuator_busy=False), "actuator")


@unittest.skipUnless(sys.platform == "win32", "Windows executor")
class WindowsExecutorSemanticTests(unittest.TestCase):
    def test_execute_click_text_uses_ocr_center(self):
        from client import qwendive_app as app

        moved = []
        clicked = []
        with patch.multiple(
            app,
            get_screen_size=lambda: (1920, 1080),
            get_window_context=lambda **kw: {},
            is_failsafe_corner=lambda: False,
            extract_foreground_uia=lambda **kw: [],
            ImageGrab=Mock(grab=lambda **kw: object()),
            WIN_OCR=Mock(find_text=lambda im, q, **kw: (300, 60, q)),
            _target_hwnd_for_point=lambda x, y: 1234,
            is_uipi_blocked=lambda hwnd: False,
            move_cursor_smooth=lambda x, y: moved.append((x, y)),
            _click_mouse=lambda btn, **kw: clicked.append(btn),
        ):
            res = app.execute_action_batch(
                [{"act": "click_text", "text": "自定义游戏"}],
                threading.Event(),
            )
        self.assertTrue(res["ok"])
        self.assertEqual(moved, [(300, 60)])
        self.assertEqual(clicked, ["left"])


if __name__ == "__main__":
    unittest.main()
