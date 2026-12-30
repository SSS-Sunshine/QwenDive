"""General class-level regression tests (using synthetic unseen names to ensure zero overfitting):
  1. General phonetic/subsequence matching & Taskbar/Desktop hint ranking in AppCatalog
  2. Chained launch splitting (`打开A打开B`, `打开A启动B`, `打开A找到B`) & statement rejection (`打开的是A`)
  3. Messaging imperatives with embedded questions (`给某人发一个，你在干嘛？`) stay in actuator lane
  4. Structural `click_text` sanitizer (action-phrase stripping & skill digit -> hotkey)
  5. Desktop IM playbook (`chat_im`) & `shell:AppsFolder` namespace handling
"""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from client.app_catalog import AppCatalog, AppEntry
from client.launch_intent import parse_launch_goal
from client.win_os_interface import execute_system_op
from server.approval import sanitize_click_text_actions
from server.duplex_lanes import classify_duplex_intent
from server.utterance import parse_request
from server.windows_skills import build_windows_skill_hint, classify_windows_domain


class GeneralPhoneticCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cat = AppCatalog()
        entries = (
            AppEntry("WaveLauncher", r"C:\Apps\WaveLauncher.exe", source="taskbar"),
            AppEntry("北极星安全浏览器", r"C:\Apps\PolarBrowser.exe", source="desktop"),
            AppEntry("Vortex Studio", r"C:\Apps\Vortex.exe", source="start_menu"),
        )
        with patch("client.app_catalog._read_apps", return_value=entries):
            self.cat._refresh()

    def test_phonetic_and_abbreviation_candidates_generalize_to_unseen_apps(self) -> None:
        # Phonetic v/w confusion surfaces candidate without blindly launching wrong app
        r1 = self.cat.launch("vave launcher")
        self.assertEqual(r1.status, "ambiguous")
        self.assertIn("WaveLauncher", r1.candidates)

        # Chinese shortened browser name surfaces full installed browser name
        r2 = self.cat.launch("北极星浏览器")
        self.assertEqual(r2.status, "ambiguous")
        self.assertIn("北极星安全浏览器", r2.candidates)

        # Unrelated app remains clean not_found
        r3 = self.cat.launch("完全无关的软件")
        self.assertEqual(r3.status, "not_found")
        self.assertEqual(r3.candidates, ())

    def test_catalog_hints_prioritize_fuzzy_hits_then_taskbar_and_desktop(self) -> None:
        hints = self.cat.catalog_hints("vave", limit=10)
        self.assertEqual(hints[0], "WaveLauncher")
        self.assertIn("北极星安全浏览器", hints)
        # Taskbar/Desktop entries appear ahead of start_menu entries
        self.assertLess(hints.index("WaveLauncher"), hints.index("Vortex Studio"))
        self.assertLess(hints.index("北极星安全浏览器"), hints.index("Vortex Studio"))


class GeneralChainedLaunchGrammarTests(unittest.TestCase):
    def test_chained_verbs_and_descriptive_statements(self) -> None:
        self.assertEqual(parse_launch_goal("打开AppAlpha打开AppBeta"), ("AppAlpha", "打开AppBeta"))
        self.assertEqual(parse_launch_goal("打开AppAlpha启动AppBeta，开始任务"), ("AppAlpha", "启动AppBeta,开始任务"))
        self.assertEqual(parse_launch_goal("打开ChatTool找到某同学，给他发消息"), ("ChatTool", "找到某同学,给他发消息"))
        self.assertEqual(parse_launch_goal("打开我登录的ChatTool"), ("ChatTool", ""))
        self.assertEqual(parse_launch_goal("打开的是BrowserX"), ("", ""))


class GeneralImperativeWithQuestionRoutingTests(unittest.TestCase):
    def test_send_message_with_question_payload_routes_to_actuator(self) -> None:
        for utt in (
            "给张三发一个，你在干嘛？",
            "给李四发消息，什么时候开会？",
            "告诉他别忘了带文件",
            "跟王五说一下明天见",
        ):
            self.assertEqual(parse_request(utt).kind, "action", utt)
            self.assertEqual(classify_duplex_intent(utt, actuator_busy=False), "actuator", utt)

    def test_true_questions_still_route_to_qa(self) -> None:
        for utt in ("告诉我今天天气怎么样？", "为什么一直报错？", "这个按钮是什么作用？"):
            self.assertEqual(parse_request(utt).kind, "question", utt)
            self.assertEqual(classify_duplex_intent(utt, actuator_busy=False), "parallel_qa", utt)


class GeneralClickTextSanitizerAndSkillsTests(unittest.TestCase):
    def test_click_text_sanitizer_strips_action_wrappers_and_converts_skill_digits(self) -> None:
        acts = sanitize_click_text_actions([
            {"act": "click_text", "text": "点击确认提交按钮", "label": "确认提交"},
            {"act": "click_text", "text": "4", "label": "使用技能4"},
            {"act": "click_text", "text": "开始游戏", "label": "开始"},
        ])
        self.assertEqual(acts[0]["text"], "确认提交")
        self.assertEqual(acts[1], {"act": "hotkey", "keys": ["4"], "label": "使用技能4"})
        self.assertEqual(acts[2]["text"], "开始游戏")

    def test_chat_im_domain_playbook_selected(self) -> None:
        ctx = {"foreground_title": "QQ.exe | 好友聊天", "uia": [{"id": "1", "n": "聊天"}]}
        self.assertIn("chat_im", classify_windows_domain(ctx, "发消息"))
        hint = build_windows_skill_hint(ctx, "发消息")
        self.assertIn("WIN_SKILL:CHAT_IM", hint)
        self.assertIn("press_enter", hint)

    @unittest.skipUnless(sys.platform == "win32", "Windows shell:AppsFolder")
    def test_shell_appsfolder_launches_explorer(self) -> None:
        with patch("subprocess.Popen") as popen:
            ok, desc, _ = execute_system_op("explorer_path", value="shell:AppsFolder", hotkey_fn=lambda _: None)
            self.assertTrue(ok)
            self.assertIn("shell:AppsFolder", desc)
            popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
