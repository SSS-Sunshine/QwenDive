"""Regression tests for v0.7.2 / Gateway v5.7.2 foundational architectural fixes (Layers 1-7)."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from client.clause_coalescer import is_incomplete_clause
from client.gestures import Gestures
from client.launch_intent import parse_launch_goal
from client.version import APP_VERSION
from server.desktop_policy import bind_actions
from server.utterance import is_meaningless_noise, parse_self_control_intent


REPO_ROOT = Path(__file__).resolve().parents[1]


class Layer1WindowFocusTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows EnumWindows focus test")
    def test_focus_open_window_keeps_localized_uwp_title_alongside_aliases(self):
        """UWP apps like ApplicationFrameHost.exe | 计算器 MUST match focus_open_window('计算器')."""
        from client import qwendive_app as app

        class FakeUser32:
            def GetForegroundWindow(self):
                return 999

            def IsWindowVisible(self, hwnd):
                return True

            def GetWindowLongW(self, hwnd, idx):
                return 0

            def GetWindowTextLengthW(self, hwnd):
                return len("计算器")

            def IsIconic(self, hwnd):
                return False

            def GetWindowRect(self, hwnd, rect_ptr):
                rect_ptr._obj.left = 0
                rect_ptr._obj.top = 0
                rect_ptr._obj.right = 400
                rect_ptr._obj.bottom = 500
                return 1

            def GetWindowTextW(self, hwnd, buf, n):
                buf.value = "计算器"
                return len("计算器")

            def EnumWindows(self, cb, lp):
                cb(12345, lp)
                return 1

        with (
            patch.object(app, "user32", FakeUser32()),
            patch.object(app, "_get_proc_name_for_hwnd", return_value="ApplicationFrameHost.exe"),
            patch.object(app, "_activate_hwnd", return_value=True),
        ):
            ok, desc = app.focus_open_window("计算器")
            self.assertTrue(ok, desc)
            self.assertIn("计算器", desc)

    @unittest.skipUnless(sys.platform == "win32", "Windows batch focus miss")
    def test_focus_window_miss_returns_recoverable_with_context(self):
        from client import qwendive_app as app

        with (
            patch.object(app, "focus_open_window", return_value=(False, "未找到已打开窗口:不存在")),
            patch.object(app, "get_window_context", return_value={"open_windows": ["Notepad.exe | 无标题"]}),
        ):
            res = app.execute_action_batch([{"act": "focus_window", "app": "不存在"}], threading.Event())
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("recoverable"))
            self.assertEqual(res.get("miss_kind"), "window_not_found")
            self.assertEqual(res.get("win_ctx", {}).get("open_windows"), ["Notepad.exe | 无标题"])


class Layer2VerifyAndConsoleTests(unittest.TestCase):
    def test_verify_screen_prompt_includes_negative_goal_and_fg_context(self):
        from server import gateway

        captured = {}

        async def fake_post(url, messages, **kwargs):
            captured["messages"] = messages
            resp = Mock()
            resp.json.return_value = {
                "choices": [{"message": {"content": json.dumps({"confirmed": True, "visible_evidence": "目标窗口已关闭"})}}]
            }
            return resp

        with (
            patch.object(gateway._vllm_pool, "acquire", return_value="http://fake"),
            patch.object(gateway._vllm_pool, "release"),
            patch.object(gateway, "_post_chat_with_fallback", side_effect=fake_post),
        ):
            ok, msg = asyncio.run(
                gateway._verify_screen(
                    "AAAA",
                    "desktop",
                    "关闭这个记事本",
                    before_fg="Notepad.exe | 无标题",
                    after_fg="explorer.exe | 桌面",
                    executed_summary="hotkey:alt+f4",
                )
            )
        self.assertTrue(ok)
        self.assertIn("已关闭", msg)
        user_txt = captured["messages"][1]["content"][1]["text"]
        self.assertIn("操作前前台窗口=Notepad.exe | 无标题", user_txt)
        self.assertIn("操作后前台窗口=explorer.exe | 桌面", user_txt)
        self.assertIn("已执行动作=hotkey:alt+f4", user_txt)
        self.assertIn("QwenDive", user_txt)

    def test_windows_console_minimizes_before_dispatch(self):
        src = (REPO_ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertIn("self.console.showMinimized()", src)
        self.assertIn("QtCore.QTimer.singleShot(140", src)


class Layer3GestureAndHotkeyTests(unittest.TestCase):
    def test_cross_window_drag_acquires_focus_after_mouse_down(self):
        """Dragging from console onto another window/desktop must NOT abort on initial window switch."""
        fg = {"hwnd": 100}  # Started on Console (100)
        events = []

        def fake_mouse(btn, up):
            events.append(("mouse", btn, up))
            if not up:
                # Mouse-down activates Desktop (200)
                fg["hwnd"] = 200

        g = Gestures(
            threading.Event(),
            lambda: False,
            lambda: fg["hwnd"],
            {"w": 87},
            lambda *a: events.append(("key", *a)),
            fake_mouse,
            lambda *a: events.append(("move", *a)),
            lambda *a: events.append(("absolute", *a)),
        )
        g.run("drag", {"x": 80, "y": 90, "x2": 300, "y2": 400, "duration_ms": 20})
        self.assertEqual(g.window, 200)
        self.assertEqual(events[0], ("absolute", 80, 90))
        self.assertEqual(events[1], ("mouse", "left", False))
        self.assertEqual(events[-1], ("mouse", "left", True))

    def test_mid_drag_focus_hijack_still_aborts_safely(self):
        """Unexpected popup stealing focus AFTER drag grab must still abort & allow release."""
        fg = {"hwnd": 100}
        move_count = {"n": 0}

        def fake_mouse(btn, up):
            if not up:
                fg["hwnd"] = 200

        def fake_abs(x, y):
            move_count["n"] += 1
            if move_count["n"] == 2:
                fg["hwnd"] = 300  # Unexpected popup mid-drag!

        g = Gestures(
            threading.Event(),
            lambda: False,
            lambda: fg["hwnd"],
            {},
            lambda *a: None,
            fake_mouse,
            lambda *a: None,
            fake_abs,
        )
        with self.assertRaisesRegex(RuntimeError, "前台窗口已切换"):
            g.run("drag", {"x": 80, "y": 90, "x2": 300, "y2": 400, "duration_ms": 40})
        g.release_all()
        self.assertFalse(g.held)

    def test_policy_drops_invalid_hotkey_and_normalizes_aliases(self):
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        # Malformed hotkey mixing mouse action ("click") MUST be dropped!
        out_bad = bind_actions([{"act": "hotkey", "keys": ["ctrl", "click"]}], ctx, False)
        self.assertEqual(out_bad, [])
        # Valid aliases normalize cleanly
        out_ok = bind_actions([{"act": "hotkey", "keys": ["Control", "Return"]}], ctx, False)
        self.assertEqual(len(out_ok), 1)
        self.assertEqual(out_ok[0]["keys"], ["ctrl", "enter"])

    @unittest.skipUnless(sys.platform == "win32", "Windows VK_MAP & recoverable hotkey")
    def test_client_invalid_hotkey_returns_recoverable(self):
        from client import qwendive_app as app

        self.assertIn("insert", app.VK_MAP)
        self.assertIn("prtsc", app.VK_MAP)
        self.assertIn("arrowup", app.VK_MAP)
        with patch.object(app, "get_window_context", return_value={"foreground_title": "Test"}):
            res = app.execute_action_batch([{"act": "hotkey", "keys": ["ctrl", "click"]}], threading.Event())
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("recoverable"))
            self.assertEqual(res.get("miss_kind"), "invalid_hotkey")


class Layer4SelfControlAndLayer6NoiseTests(unittest.TestCase):
    def test_meaningless_punctuation_noise_filtered(self):
        for noise in ("", "   ", "、", "。", "...", "，！", "???"):
            self.assertTrue(is_meaningless_noise(noise), f"expected noise: {noise!r}")
        for valid in ("a", "1", "好", "停", "打开微信", "Ctrl+C"):
            self.assertFalse(is_meaningless_noise(valid), f"expected valid: {valid!r}")

    def test_self_control_intent_detection_and_external_audio_guard(self):
        for phrase in ("闭麦", "可以闭麦了", "不是闭麦了吗", "关麦", "切纯文本控制", "纯文本模式", "我可以不用语音，纯文本控制吗", "mute mic", "text-only mode"):
            self.assertEqual(parse_self_control_intent(phrase), "mute_mic", phrase)
        for phrase in ("开麦", "打开麦克风", "取消闭麦", "恢复语音", "unmute mic"):
            self.assertEqual(parse_self_control_intent(phrase), "unmute_mic", phrase)
        for phrase in ("休眠吧", "退下吧", "关闭你自己", "go to sleep"):
            self.assertEqual(parse_self_control_intent(phrase), "sleep", phrase)
        # External/system audio commands must NEVER be hijacked!
        for ext in ("把电脑静音", "把系统音量关了", "帮我把扬声器关掉", "腾讯会议里闭麦", "在游戏里关麦"):
            self.assertEqual(parse_self_control_intent(ext), "", ext)

    def test_gateway_dispatches_client_control_and_ignores_noise(self):
        from server import gateway

        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.send_json = AsyncMock()
        sess.speak = AsyncMock()
        # 1. Punctuation noise -> dropped with 0 outbound WS frames
        asyncio.run(sess.dispatch_utterance("、", force_direct=True))
        sess.send_json.assert_not_called()
        sess.speak.assert_not_called()
        # 2. Mute mic -> emits client_control op=mute_mic + honest reply
        asyncio.run(sess.dispatch_utterance("可以闭麦了", force_direct=True))
        sent_payloads = [c.args[0] for c in sess.send_json.call_args_list]
        self.assertTrue(any(p.get("type") == "client_control" and p.get("op") == "mute_mic" for p in sent_payloads))
        sess.speak.assert_awaited_once()
        self.assertIn("闭麦", sess.speak.call_args.args[1])


class Layer7AsyncLoopAndRecoverableTests(unittest.IsolatedAsyncioTestCase):
    async def test_window_not_found_recovers_with_live_open_windows_list(self):
        from server import gateway

        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.turn_id = 1
        sess.win_ctx = {"foreground_title": "explorer.exe | 桌面", "open_windows": ["ApplicationFrameHost.exe | 计算器"], "uia": []}
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", sess.win_ctx))
        sess.send_json = AsyncMock()
        sess.speak = AsyncMock()
        sess.execute_batch_on_client = AsyncMock(side_effect=[
            {
                "ok": False,
                "recoverable": True,
                "miss_kind": "window_not_found",
                "error": "未找到已打开窗口:Calc",
                "win_ctx": {"foreground_title": "explorer.exe | 桌面", "open_windows": ["ApplicationFrameHost.exe | 计算器"], "uia": []},
            },
            {
                "ok": True,
                "win_ctx": {"foreground_title": "ApplicationFrameHost.exe | 计算器", "open_windows": ["ApplicationFrameHost.exe | 计算器"], "uia": []},
                "detail": "focus:ApplicationFrameHost.exe | 计算器",
            },
        ])
        seen_hints: list[str] = []

        async def fake_plan(*args, addressee_ctx=None, **kwargs):
            seen_hints.append(str((addressee_ctx or {}).get("stuck_hint") or ""))
            if len(seen_hints) == 1:
                return ({"addressed": True, "done": False, "sensitive": False, "speak": "", "actions": [{"act": "focus_window", "app": "Calc"}]}, 10.0, "plan")
            return ({"addressed": True, "done": True, "sensitive": False, "speak": "已切到计算器", "actions": [{"act": "focus_window", "app": "计算器"}]}, 10.0, "plan")

        sess.plan_batch = fake_plan
        with patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            await sess.run_turn(turn_id=1, user_text="切到计算器", force_addressed=True, rms_peak=0.1)

        self.assertEqual(len(seen_hints), 2)
        self.assertIn("WINDOW_NOT_FOUND", seen_hints[1])
        self.assertIn("ApplicationFrameHost.exe | 计算器", seen_hints[1])
        sess.speak.assert_awaited_once()
        self.assertIn("已切到计算器", sess.speak.call_args.args[1])

    async def test_ping_pong_oscillation_triggers_loop_breaker(self):
        from server import gateway

        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.turn_id = 1
        ctx_a = {"foreground_title": "explorer.exe | 桌面", "uia": []}
        ctx_b = {"foreground_title": "Notepad.exe | 无标题", "uia": []}
        sess.win_ctx = ctx_a
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", ctx_a))
        sess.send_json = AsyncMock()
        sess.speak = AsyncMock()
        call_idx = {"n": 0}

        async def fake_exec(actions, mode="fast"):
            call_idx["n"] += 1
            return {"ok": True, "win_ctx": ctx_b if call_idx["n"] % 2 == 1 else ctx_a, "detail": "ok"}

        async def fake_plan(*args, addressee_ctx=None, **kwargs):
            # Alternates A -> B -> A -> B -> A -> B endlessly
            if call_idx["n"] % 2 == 0:
                return ({"addressed": True, "done": False, "sensitive": False, "speak": "", "actions": [{"act": "click", "x": 100, "y": 100, "label": "点A"}]}, 5.0, "plan")
            return ({"addressed": True, "done": False, "sensitive": False, "speak": "", "actions": [{"act": "click", "x": 200, "y": 200, "label": "点B"}]}, 5.0, "plan")

        sess.execute_batch_on_client = fake_exec
        sess.plan_batch = fake_plan
        with patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            await sess.run_turn(turn_id=1, user_text="整理桌面", force_addressed=True, rms_peak=0.1)

        # Must break cleanly after 6 steps (A,B,A,B[strike1],A[strike2],B[strike3]) instead of burning max_steps!
        self.assertLessEqual(call_idx["n"], 6)
        sess.speak.assert_awaited_once()
        self.assertIn("已自动暂停", sess.speak.call_args.args[1])


class Layer5LaunchGrammarAndLayer6CoalesceTests(unittest.TestCase):
    def test_launch_intent_rejects_spatial_file_and_splits_compound_web_goals(self):
        # Spatial/deictic/file targets must pass to visual planner (NOT local Start Menu shortcut)
        for non_app in (
            "打开我桌面右侧这个txt文档",
            "打开桌面左侧那个文件",
            "打开1个表格",
            "打开1个WPS表格",
            "打开桌面右边的幻灯片",
            "打开这个csv",
        ):
            self.assertEqual(parse_launch_goal(non_app), ("", ""), non_app)

        # Compound app + action transition verb splits cleanly
        self.assertEqual(parse_launch_goal("打开谷歌浏览器进入管理后台"), ("谷歌浏览器", "进入管理后台"))
        self.assertEqual(parse_launch_goal("打开浏览器登录官网"), ("浏览器", "登录官网"))
        # Existing nominal compounds remain intact!
        self.assertEqual(parse_launch_goal("打开时间管理器"), ("时间管理器", ""))
        self.assertEqual(parse_launch_goal("打开文档搜索助手"), ("文档搜索助手", ""))

    def test_dangling_spoken_clauses_coalesce_without_delaying_complete_commands(self):
        for incomplete in ("我说的是", "给我百度一下", "把桌面上的", "帮我把电脑里的"):
            self.assertTrue(is_incomplete_clause(incomplete), incomplete)
        for complete in ("点那个蓝色的", "保存", "关闭", "打开计算器"):
            self.assertFalse(is_incomplete_clause(complete), complete)


class Layer7LoopBreakerAndVersionTests(unittest.TestCase):
    def test_version_and_loop_breaker_wired(self):
        self.assertRegex(APP_VERSION, r"^0\.(?:7\.[2-9]\d*|[89]\.\d+)$")
        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version": "5\.(?:7\.[2-9]\d*|[89]\.\d+)"')
        self.assertTrue("detect_action_loop" in gw_src or "is_ping_pong" in gw_src)
        self.assertIn("loop_breaker", gw_src)
        self.assertIn("WINDOW_NOT_FOUND", gw_src)
        self.assertIn("INVALID_HOTKEY", gw_src)

        android_gw = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "GatewayClient.kt").read_text(encoding="utf-8")
        self.assertIn('"client_control"', android_gw)
        android_orb = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "FloatingOrbService.kt").read_text(encoding="utf-8")
        self.assertIn("override fun onClientControl", android_orb)


if __name__ == "__main__":
    unittest.main()
