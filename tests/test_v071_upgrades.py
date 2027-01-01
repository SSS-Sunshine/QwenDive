"""Regression tests for QwenDive v0.7.1 general class-level customer pain-point fixes."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from client import win_ocr
from server import desktop_policy, gateway, windows_skills


class TestV071GeneralPolicyFixes(unittest.TestCase):
    # 1. Foreground app matching & duplicate open_app prevention
    def test_app_matches_foreground_bilingual_and_generic(self) -> None:
        self.assertTrue(desktop_policy.app_matches_foreground("notepad", "Notepad.exe | 无标题 - 记事本"))
        self.assertTrue(desktop_policy.app_matches_foreground("记事本", "Notepad.exe | Notepad"))
        self.assertTrue(desktop_policy.app_matches_foreground("WPS", "wps.exe | WPS Office"))
        self.assertTrue(desktop_policy.app_matches_foreground("MyStudio", "MyStudio.exe | Main"))
        self.assertFalse(desktop_policy.app_matches_foreground("notepad", "msedge.exe | Edge"))
        self.assertFalse(desktop_policy.app_matches_foreground("https://example.com", "msedge.exe | example.com"))

    # 2. Batch tab-close coordinate drift guard (pure geometric UI physics)
    def test_batch_tab_close_clicks_truncated_to_single_click(self) -> None:
        ctx = {"platform": "Windows", "screen_w": 1920, "screen_h": 1080, "uia": []}
        actions = [
            {"act": "click", "x": 320, "y": 24, "label": "关闭标签页1"},
            {"act": "click", "x": 450, "y": 24, "label": "关闭标签页2"},
            {"act": "click", "x": 580, "y": 24, "label": "关闭标签页3"},
        ]
        bound = desktop_policy.bind_actions(actions, ctx, scoped=False)
        self.assertEqual(len(bound), 1)
        self.assertEqual(bound[0]["x"], 320)

    def test_normal_content_clicks_not_truncated(self) -> None:
        ctx = {"platform": "Windows", "screen_w": 1920, "screen_h": 1080, "uia": []}
        actions = [
            {"act": "click", "x": 320, "y": 400, "label": "点击按钮1"},
            {"act": "click", "x": 450, "y": 500, "label": "点击按钮2"},
        ]
        bound = desktop_policy.bind_actions(actions, ctx, scoped=False)
        self.assertEqual(len(bound), 2)

    # 3. Foreground-scoped OCR click_text never hijacks Windows Taskbar "搜索"
    def test_win_ocr_prefers_active_window_over_taskbar_and_blocks_taskbar_hijack(self) -> None:
        # Simulated 1920x1080 screen: app search box at (420, 95), taskbar "搜索" at (260, 1055)
        raw_lines = [
            {"text": "搜索", "words": [{"x": 240, "y": 1045, "w": 40, "h": 20, "t": "搜索"}]},
            {"text": "搜索", "words": [{"x": 400, "y": 85, "w": 40, "h": 20, "t": "搜索"}]},
        ]
        fg_rect = (100, 40, 1400, 900)
        hit = win_ocr.find_text_center(raw_lines, "搜索", 1920, 1080, fg_rect=fg_rect, hint_xy=(410, 90))
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual((hit[0], hit[1]), (420, 95))

        # When ONLY taskbar "搜索" exists outside active app window, must return None instead of clicking taskbar
        taskbar_only = [
            {"text": "搜索", "words": [{"x": 240, "y": 1045, "w": 40, "h": 20, "t": "搜索"}]},
        ]
        hit2 = win_ocr.find_text_center(taskbar_only, "搜索", 1920, 1080, fg_rect=fg_rect, hint_xy=(410, 90))
        self.assertIsNone(hit2)

    # 4. General playbooks cover office hub escape + clipboard paste + browser tab drift + media verification
    def test_upgraded_general_playbooks(self) -> None:
        off = windows_skills.build_windows_skill_hint({"foreground_title": "wps.exe | 新建文档 - WPS Office"}, "新建文档")
        self.assertIn("clipboard_paste", off)
        self.assertIn("ctrl", off)
        br = windows_skills.build_windows_skill_hint({"foreground_title": "msedge.exe | Edge"}, "关闭所有标签页")
        self.assertIn("动态左移", br)
        med = windows_skills.build_windows_skill_hint({"foreground_title": "cloudmusic.exe | 音乐"}, "播放歌曲")
        self.assertIn("尚未播放", med)

    # 5. Gateway version bumped & key guards present
    def test_gateway_v571_guards_present(self) -> None:
        src = (ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(src, r'"version": "5\.(?:7\.[1-9]\d*|[89]\.\d+)"')
        self.assertIn("APP_ALREADY_OPEN", src)
        self.assertIn("mutated_this_turn", src)
        self.assertIn("严禁自作主张改开毫不相干的替代软件", src)
        app_src = (ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertIn("searchhost.exe", app_src)


class TestV071GatewayAsyncGuards(unittest.IsolatedAsyncioTestCase):
    async def test_wait_only_final_step_still_triggers_self_verify_after_mutation(self) -> None:
        """Regression for #7624/#7625: step 1 mutates (click+type), step 2 emits [wait]+done=True -> MUST verify!"""
        ws = mock.AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.win_ctx = {"foreground_title": "player.exe | OldSong", "uia": []}
        sess.turn_id = 1
        sess.request_fresh_frame = mock.AsyncMock(return_value=("ZmFrZQ==", sess.win_ctx))
        sess.send_json = mock.AsyncMock()
        sess.speak = mock.AsyncMock()
        sess.execute_batch_on_client = mock.AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx, "detail": "ok"})

        plans = [
            # Step 1: click + type, done=False
            ({"addressed": True, "done": False, "sensitive": False, "speak": "", "actions": [
                {"act": "click", "x": 300, "y": 100, "label": "点击搜索框"},
                {"act": "type", "x": 300, "y": 100, "text": "TargetSong", "press_enter": True, "label": "输入"},
            ]}, 10.0, "fast"),
            # Step 2: wait-only with done=True (used to bypass self-verify!)
            ({"addressed": True, "done": True, "sensitive": False, "speak": "已播放TargetSong", "actions": [
                {"act": "wait", "ms": 300, "label": "等待加载"},
            ]}, 10.0, "plan"),
            # Step 3: after SELF_VERIFY_FAILED retry, click result and succeed
            ({"addressed": True, "done": True, "sensitive": False, "speak": "已切换播放TargetSong", "actions": [
                {"act": "double_click", "x": 350, "y": 280, "label": "双击播放目标歌曲"},
            ]}, 10.0, "plan"),
        ]
        sess.plan_batch = mock.AsyncMock(side_effect=plans)
        verify_calls = [
            (False, "当前仍在播放 OldSong，未切换到 TargetSong"),
            (True, "已切换为 TargetSong"),
        ]
        with mock.patch.object(gateway, "SELF_VERIFY_ENABLED", True), \
             mock.patch.object(gateway, "_verify_screen", new=mock.AsyncMock(side_effect=verify_calls)) as m_ver:
            await sess.run_turn(
                turn_id=1, user_text="帮我播放TargetSong", force_addressed=True, rms_peak=0.1,
            )
            self.assertEqual(m_ver.await_count, 2, "Wait-only final step after mutation must trigger self-verify!")
            self.assertEqual(sess.plan_batch.await_count, 3, "Failed verify on wait step must force a real retry!")

    async def test_duplicate_open_app_in_step2_is_blocked_when_already_foreground(self) -> None:
        """Regression for #7605/#7606: step 1 opens Notepad, step 2 tries open_app(notepad) again -> blocked!"""
        ws = mock.AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.win_ctx = {"foreground_title": "explorer.exe | 桌面", "uia": []}
        sess.turn_id = 1
        notepad_ctx = {"foreground_title": "Notepad.exe | 无标题 - 记事本", "uia": []}
        sess.request_fresh_frame = mock.AsyncMock(return_value=("ZmFrZQ==", notepad_ctx))
        sess.send_json = mock.AsyncMock()
        sess.speak = mock.AsyncMock()
        sess.execute_batch_on_client = mock.AsyncMock(return_value={"ok": True, "win_ctx": notepad_ctx, "detail": "launch:记事本"})

        plans = [
            # Step 2 (after local step 1 opened 记事本): model mistakenly emits duplicate open_app("notepad")
            ({"addressed": True, "done": False, "sensitive": False, "speak": "", "actions": [
                {"act": "open_app", "app": "notepad", "label": "打开记事本"},
            ]}, 10.0, "plan"),
            # Step 3 (after APP_ALREADY_OPEN guard): model types directly into Notepad
            ({"addressed": True, "done": True, "sensitive": False, "speak": "已写好文字", "actions": [
                {"act": "type", "x": 450, "y": 400, "text": "你好世界", "label": "输入文字"},
            ]}, 10.0, "plan"),
        ]
        sess.plan_batch = mock.AsyncMock(side_effect=plans)
        with mock.patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            await sess.run_turn(
                turn_id=1, user_text="打开记事本吧，然后写你好世界", force_addressed=True, rms_peak=0.1,
            )
        # execute_batch called TWICE total (step 1 open_app + step 3 type), NEVER a second open_app!
        executed_acts = [
            [a.get("act") for a in (call.args[0] if call.args else call.kwargs.get("actions", []))]
            for call in sess.execute_batch_on_client.await_args_list
        ]
        open_app_calls = sum(1 for batch in executed_acts if "open_app" in batch)
        self.assertEqual(open_app_calls, 1, f"Expected exactly 1 open_app, got batches: {executed_acts}")
        self.assertTrue(any("type" in batch for batch in executed_acts))


if __name__ == "__main__":
    unittest.main()
