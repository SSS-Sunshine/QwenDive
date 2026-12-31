"""Comprehensive regression tests for QwenDive v0.7.5 / Gateway v5.7.5 (6 class-level architectural upgrades)."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from client.app_catalog import AppCatalog, AppEntry
from client.launch_intent import parse_launch_goal
from client.stop_intent import is_stop_intent
from client.version import APP_VERSION
from client.win_os_interface import execute_window_op
from server import gateway
from server.utterance import parse_request, parse_self_control_intent
from server.voice_pipeline import adaptive_rms_floor, fast_addressee_screen


class Cat1VoiceStopAndSelfControlTests(unittest.TestCase):
    def test_multi_clause_and_action_prohibition_stops(self):
        for phrase in (
            "不要再发布评论了，停止停止",
            "把评论区往上滚动，不要再发送评论了",
            "不要再发布评论了，停止，停止当前的操作",
            "不对，停下来",
            "往回滚，别再发评论了",
            "不要再刷新了",
            "停止停止",
        ):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_stop_intent(phrase))

        # Preserve strict literal, quoted, colon-dictation, negation, and partial deferral safety!
        for safe in (
            "请在当前页面搜索“停一下”",
            "帮我输入“别再点了”",
            "把下面的字打出来：取消。",
            "Please type: stop now",
            "不要停",
            "不用暂停，接着来",
            "暂停，什么意思？",
            "帮我搜索，停止服务是什么意思？",
        ):
            with self.subTest(safe=safe):
                self.assertFalse(is_stop_intent(safe))
        self.assertFalse(is_stop_intent("停", partial=True))
        self.assertFalse(is_stop_intent("停止", partial=True))

    def test_self_control_continuous_and_filler_stripping(self):
        self.assertEqual(parse_self_control_intent("喂喂喂，休眠"), "sleep")
        self.assertEqual(parse_self_control_intent("千跃，去休眠吧"), "sleep")
        self.assertEqual(parse_self_control_intent("开启持续模式"), "continuous_on")
        self.assertEqual(parse_self_control_intent("帮我打开持续模式吧"), "continuous_on")
        self.assertEqual(parse_self_control_intent("关闭持续模式"), "continuous_off")
        self.assertEqual(parse_self_control_intent("退出持续模式"), "continuous_off")
        self.assertEqual(parse_self_control_intent("turn on continuous mode"), "continuous_on")
        self.assertEqual(parse_self_control_intent("turn off continuous mode"), "continuous_off")
        # External OS audio commands remain untouched
        self.assertEqual(parse_self_control_intent("把电脑静音"), "")
        self.assertEqual(parse_self_control_intent("把系统音量关了"), "")

    def test_meta_clarification_prefixes_route_cleanly(self):
        self.assertEqual(parse_request("新问题，帮我打开计算器").kind, "action")
        self.assertEqual(parse_request("这是新问题，关闭当前窗口").kind, "action")
        self.assertEqual(parse_request("调整刚才的操作，点左边那个").kind, "correction")


class Cat1AsyncSelfControlAndReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_voice_continuous_mode_self_control_syncs_ui_in_0ms(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.speak = AsyncMock()
        self.assertFalse(sess.continuous_mode)

        await sess.dispatch_utterance("开启持续模式", force_direct=True)
        self.assertTrue(sess.continuous_mode)
        sent = [c.args[0] for c in sess.ws.send_json.await_args_list]
        self.assertIn({"type": "continuous_mode", "on": True}, sent)

        await sess.dispatch_utterance("关闭持续模式", force_direct=True)
        self.assertFalse(sess.continuous_mode)
        sent2 = [c.args[0] for c in sess.ws.send_json.await_args_list]
        self.assertIn({"type": "continuous_mode", "on": False}, sent2)

    async def test_review_interruption_gives_reasoning_budget_and_timeout(self):
        resp = Mock()
        resp.json.return_value = {"choices": [{"message": {"content": json.dumps({"intent": "abort"})}}]}
        with patch.object(gateway._http, "post", AsyncMock(return_value=resp)) as post:
            out = await gateway._review_interruption("先这样吧")
        self.assertEqual(out, "abort")
        kw = post.await_args.kwargs
        self.assertGreaterEqual(kw["json"]["max_tokens"], 128)
        self.assertGreaterEqual(kw["timeout"], 5.0)


@unittest.skipUnless(sys.platform == "win32", "Windows desktop executor tests")
class Cat2AndCat3WindowsExecutorTests(unittest.TestCase):
    def test_console_auto_minimizes_before_mutating_voice_batch(self):
        from client import qwendive_app as app

        fake_u32 = MagicMock()
        fake_u32.IsWindow.side_effect = lambda h: int(h.value if hasattr(h, "value") else h) == 77777
        fake_u32.IsWindowVisible.return_value = True
        fake_u32.IsIconic.return_value = False
        fake_u32.GetForegroundWindow.return_value = 55555

        saved_console = set(app._CONSOLE_HWNDS)
        try:
            app._CONSOLE_HWNDS.clear()
            app._CONSOLE_HWNDS.add(77777)
            with patch.multiple(
                app,
                user32=fake_u32,
                get_screen_size=lambda: (1920, 1080),
                get_window_context=lambda **kw: {},
                is_failsafe_corner=lambda: False,
                _target_hwnd_for_point=lambda px, py: 55555,
                is_uipi_blocked=lambda hwnd: False,
                _ensure_target_window_active=lambda hwnd: False,
                move_cursor_smooth=Mock(),
                _click_mouse=Mock(),
            ), patch.object(app.time, "sleep"):
                res = app.execute_action_batch([{"act": "click", "x": 500, "y": 500}], threading.Event())
            self.assertTrue(res["ok"])
            fake_u32.ShowWindow.assert_called()
            # SW_MINIMIZE == 6
            self.assertEqual(fake_u32.ShowWindow.call_args.args[1], 6)
        finally:
            app._CONSOLE_HWNDS.clear()
            app._CONSOLE_HWNDS.update(saved_console)

    def test_ensure_target_window_active_activates_background_and_skips_desktop(self):
        from client import qwendive_app as app

        fake_u32 = MagicMock()
        fake_u32.IsWindow.return_value = True

        def _fake_pid(_h, ptr):
            ptr._obj.value = os.getpid() + 999
            return 1

        fake_u32.GetWindowThreadProcessId.side_effect = _fake_pid

        with patch.multiple(
            app,
            user32=fake_u32,
            is_desktop_or_shell_hwnd=lambda h, u: (False, ""),
            _same_process_foreground=lambda h: False,
            _activate_hwnd=Mock(return_value=True),
        ), patch.object(app.time, "sleep"):
            self.assertTrue(app._ensure_target_window_active(88888))
            app._activate_hwnd.assert_called_once_with(88888)

        # Desktop/Shell HWND must NEVER be activated
        with patch.multiple(
            app,
            user32=fake_u32,
            is_desktop_or_shell_hwnd=lambda h, u: (True, "Shell_TrayWnd"),
            _same_process_foreground=lambda h: False,
            _activate_hwnd=Mock(return_value=True),
        ):
            self.assertFalse(app._ensure_target_window_active(88888))
            app._activate_hwnd.assert_not_called()

    def test_type_unicode_uses_clipboard_paste_for_cjk_and_restores_clipboard(self):
        from client import qwendive_app as app

        clip_state = {"val": "原来的剪贴板"}
        hotkeys: list[list[str]] = []

        def _fake_get(max_chars=800):
            return clip_state["val"]

        def _fake_set(val):
            clip_state["val"] = val
            return True

        with patch.multiple(
            app,
            _is_terminal_foreground=lambda: False,
            _has_clipboard_unicode_text=lambda: True,
            _get_clipboard_text=_fake_get,
            _set_clipboard_text=_fake_set,
            press_hotkey=lambda ks: hotkeys.append(list(ks)),
            _inject=Mock(),
        ), patch.object(app.time, "sleep"):
            app.type_unicode_direct("我可以")

        self.assertEqual(hotkeys, [["ctrl", "v"]])
        self.assertEqual(clip_state["val"], "原来的剪贴板")

        # Terminal foreground MUST bypass clipboard paste and use KEYEVENTF_UNICODE directly
        hotkeys.clear()
        inject_mock = Mock()
        with patch.multiple(
            app,
            _is_terminal_foreground=lambda: True,
            press_hotkey=lambda ks: hotkeys.append(list(ks)),
            _inject=inject_mock,
        ), patch.object(app.time, "sleep"):
            app.type_unicode_direct("我可以")
        self.assertEqual(hotkeys, [])
        self.assertTrue(inject_mock.called)

    def test_uipi_blocks_window_op_on_elevated_window(self):
        from client import qwendive_app as app

        fake_u32 = MagicMock()
        fake_u32.GetForegroundWindow.return_value = 90909
        with patch.multiple(
            app,
            user32=fake_u32,
            get_screen_size=lambda: (1920, 1080),
            get_window_context=lambda **kw: {},
            is_failsafe_corner=lambda: False,
            is_uipi_blocked=lambda hwnd: hwnd == 90909,
            press_hotkey=Mock(),
        ):
            res = app.execute_action_batch([{"act": "window_op", "op": "close"}], threading.Event())
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("uipi_blocked"))
        self.assertIn("高完整性级别", res.get("error", ""))

        # Named `window_op(app=...)` also checks UIPI via execute_window_op
        ok, desc = execute_window_op(
            "close",
            app="AdminTool",
            focus_window_fn=lambda _a: (True, "AdminTool.exe | Admin"),
            hotkey_fn=Mock(),
            user32=fake_u32,
            uipi_check_fn=lambda hwnd: hwnd == 90909,
        )
        self.assertFalse(ok)
        self.assertIn("高完整性级别", desc)


class Cat3LaunchAndElevationTests(unittest.TestCase):
    def test_launch_intent_strips_spoken_fillers_and_browser_instrument(self):
        self.assertEqual(parse_launch_goal("打开哎WPS"), ("WPS", ""))
        self.assertEqual(parse_launch_goal("启动呃微信"), ("微信", ""))
        self.assertEqual(parse_launch_goal("打开B站用浏览器"), ("B站", ""))
        self.assertEqual(parse_launch_goal("打开浏览器"), ("浏览器", ""))
        self.assertEqual(parse_launch_goal("打开浏览器去网上找教程"), ("", ""))

    @unittest.skipUnless(sys.platform == "win32", "Windows WinError 740 fallback")
    @patch("os.startfile", create=True)
    @patch("subprocess.Popen")
    def test_winerror_740_falls_back_to_startfile(self, popen_mock, startfile_mock):
        catalog = AppCatalog()
        elevated = AppEntry("测试对战平台", r"C:\Apps\Platform.exe")
        with patch("client.app_catalog._read_apps", return_value=(elevated,)):
            catalog._refresh()

        err740 = OSError("elevation required")
        err740.winerror = 740
        popen_mock.side_effect = err740
        res = catalog.launch("测试对战平台")
        self.assertEqual(res.status, "launched")
        startfile_mock.assert_called_once_with(elevated.target)

        # Other OSError (not 740) does NOT fall back to startfile
        startfile_mock.reset_mock()
        err2 = OSError("file not found")
        err2.winerror = 2
        popen_mock.side_effect = err2
        res2 = catalog.launch("测试对战平台")
        self.assertEqual(res2.status, "failed")
        startfile_mock.assert_not_called()


class Cat4AndCat5GatewayGuardsTests(unittest.IsolatedAsyncioTestCase):
    def test_coarse_loop_signature_collapses_jitter_and_drops_wait(self):
        sig_a = gateway._action_loop_signature([{"act": "click", "x": 512, "y": 340}, {"act": "wait", "ms": 400}])
        sig_b = gateway._action_loop_signature([{"act": "click", "x": 525, "y": 348}])
        self.assertEqual(sig_a, sig_b)

        scroll_1 = gateway._action_loop_signature([{"act": "scroll", "x": 400, "y": 500, "dy": -400}])
        scroll_2 = gateway._action_loop_signature([{"act": "scroll", "x": 620, "y": 520, "dy": -550}])
        self.assertEqual(scroll_1, scroll_2)

    def test_rescue_plain_text_plan_rescues_prose_and_rejects_broken_json(self):
        rescued = gateway._rescue_plain_text_plan("当前正在使用 Muse-Glimmer-1.5-30B-FP8 模型，未开启持续模式。")
        self.assertIsNotNone(rescued)
        self.assertTrue(rescued["done"])
        self.assertTrue(rescued["addressed"])
        self.assertEqual(rescued["actions"], [])
        self.assertIn("Muse-Glimmer", rescued["speak"])

        self.assertIsNone(gateway._rescue_plain_text_plan('{"addressed": true, "actions": ['))
        self.assertIsNone(gateway._rescue_plain_text_plan("```json\n{\"done\": true"))
        self.assertIsNone(gateway._rescue_plain_text_plan(""))

    async def test_wait_padded_ping_pong_and_excessive_scroll_break_cleanly(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 1
        sess.request_fresh_frame = AsyncMock(return_value=("", {"foreground_title": "Browser", "uia": []}))
        sess.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "win_ctx": {"foreground_title": "Browser", "uia": []}}
        )
        sess.speak = AsyncMock()

        # 1. Wait-padded A<->B ping-pong breaks via loop_breaker
        step_i = {"n": 0}
        async def _ping_pong_plan(**kw):
            step_i["n"] += 1
            x = 200 if step_i["n"] % 2 == 1 else 700
            return (
                {
                    "addressed": True,
                    "done": False,
                    "sensitive": False,
                    "actions": [{"act": "click", "x": x + (step_i["n"] % 3), "y": 300}, {"act": "wait", "ms": 300}],
                },
                5.0,
                "plan",
            )

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_ping_pong_plan), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            await sess.run_turn(1, "帮我找到按钮", force_addressed=True)
        self.assertLessEqual(step_i["n"], 8)
        self.assertTrue(any("重复或来回切窗" in str(c.args[1]) for c in sess.speak.await_args_list))

        # 2. Excessive blind scrolling gets SCROLL_LIMIT hint at 5 and breaks at 7
        sess2 = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess2.turn_id = 2
        sess2.request_fresh_frame = AsyncMock(return_value=("", {"foreground_title": "Feed", "uia": []}))
        sess2.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "win_ctx": {"foreground_title": "Feed", "uia": []}}
        )
        sess2.speak = AsyncMock()
        hints_seen: list[str] = []
        s_cnt = {"n": 0}

        async def _scroll_plan(**kw):
            s_cnt["n"] += 1
            hints_seen.append(str(kw["addressee_ctx"].get("stuck_hint") or ""))
            return (
                {
                    "addressed": True,
                    "done": False,
                    "sensitive": False,
                    "actions": [{"act": "scroll", "x": 500 + s_cnt["n"] * 7, "y": 500, "dy": -400}],
                },
                5.0,
                "plan",
            )

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_scroll_plan), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            await sess2.run_turn(2, "往下翻找一下", force_addressed=True)
        self.assertEqual(s_cnt["n"], 7)
        self.assertTrue(any("SCROLL_LIMIT" in h for h in hints_seen))
        self.assertTrue(any("连续滚动多次" in str(c.args[1]) for c in sess2.speak.await_args_list))

    async def test_bg_subtask_cap_and_failed_click_text_ban(self):
        # 1. bg_subtask capped at 1 per turn
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 3
        sess.request_fresh_frame = AsyncMock(return_value=("", {"foreground_title": "Desktop", "uia": []}))
        sess.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "win_ctx": {"foreground_title": "Desktop", "uia": []}}
        )
        sess.speak = AsyncMock()
        hints: list[str] = []
        n = {"c": 0}

        async def _bg_plan(**kw):
            n["c"] += 1
            hints.append(str(kw["addressee_ctx"].get("stuck_hint") or ""))
            if n["c"] <= 2:
                return (
                    {
                        "addressed": True,
                        "done": False,
                        "sensitive": False,
                        "actions": [{"act": "bg_subtask", "title": "check", "cmd": "Get-Process"}],
                    },
                    5.0,
                    "plan",
                )
            return {"addressed": True, "done": True, "speak": "完成", "actions": []}, 5.0, "plan"

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_bg_plan), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            await sess.run_turn(3, "检查进程", force_addressed=True)
        self.assertEqual(sess.execute_batch_on_client.await_count, 1)
        self.assertTrue(any("BG_SUBTASK_ASYNC_ONLY" in h for h in hints))

        # 2. Failed click_text is banned on subsequent step in same foreground window
        sess2 = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess2.turn_id = 4
        sess2.request_fresh_frame = AsyncMock(return_value=("", {"foreground_title": "AppA", "uia": []}))
        sess2.execute_batch_on_client = AsyncMock(
            return_value={
                "ok": False,
                "recoverable": True,
                "miss_kind": "click_text_not_found",
                "error": "未找到文字",
                "win_ctx": {"foreground_title": "AppA", "uia": []},
            }
        )
        sess2.speak = AsyncMock()
        hints2: list[str] = []
        k = {"c": 0}

        async def _ct_plan(**kw):
            k["c"] += 1
            hints2.append(str(kw["addressee_ctx"].get("stuck_hint") or ""))
            if k["c"] <= 2:
                return (
                    {
                        "addressed": True,
                        "done": False,
                        "sensitive": False,
                        "actions": [{"act": "click_text", "text": "不存在的按钮"}],
                    },
                    5.0,
                    "plan",
                )
            return {"addressed": True, "done": True, "speak": "改用其他方式", "actions": []}, 5.0, "plan"

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_ct_plan), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            await sess2.run_turn(4, "点击按钮", force_addressed=True)
        # Client only called ONCE; second identical click_text was blocked locally before client dispatch!
        self.assertEqual(sess2.execute_batch_on_client.await_count, 1)
        self.assertTrue(any("CLICK_TEXT_BANNED" in h for h in hints2))

    async def test_runtime_state_injected_into_planner_prompt(self):
        captured_prompts: list[str] = []

        class _FakeStreamResp:
            status_code = 200
            def raise_for_status(self):
                pass
            async def aiter_lines(self):
                payload = json.dumps({
                    "choices": [{
                        "delta": {"content": json.dumps({"addressed": True, "done": True, "speak": "ok", "actions": []})}
                    }]
                })
                yield f"data: {payload}"
                yield "data: [DONE]"
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False

        def _fake_stream(_method, _url, **kwargs):
            msgs = kwargs["json"]["messages"]
            user_content = msgs[1]["content"]
            txt = user_content if isinstance(user_content, str) else user_content[-1]["text"]
            captured_prompts.append(txt)
            return _FakeStreamResp()

        with patch.object(gateway._http, "stream", side_effect=_fake_stream), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            plan, _, _ = await gateway._plan_skydive_windows_batch(
                "",
                "你现在用的是什么模型",
                [],
                {"foreground_title": "Desktop"},
                addressee_ctx={"step": 1, "continuous_mode": True, "force_addressed": True},
                model_name="Muse-Glimmer-1.5-30B-FP8",
            )
        self.assertIsNotNone(plan)
        self.assertTrue(captured_prompts)
        self.assertIn("RUNTIME_STATE: model=", captured_prompts[0])
        self.assertIn("continuous_mode=on", captured_prompts[0])
        self.assertIn("SPEED_HINT:", captured_prompts[0])


class Cat6LowGainRmsAndVersionTests(unittest.TestCase):
    def test_low_gain_owner_rms_gate_and_version(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QWENDIVE_MIN_RMS", None)
            self.assertAlmostEqual(adaptive_rms_floor("owner", has_direct_intent=True), 0.005)
            self.assertAlmostEqual(adaptive_rms_floor("short", has_direct_intent=True), 0.006)
            self.assertAlmostEqual(adaptive_rms_floor("learning", has_direct_intent=True), 0.007)
            self.assertAlmostEqual(adaptive_rms_floor("owner", has_direct_intent=False), 0.008)
            self.assertAlmostEqual(adaptive_rms_floor("uncertain", has_direct_intent=False), 0.020)

            dec1, _ = fast_addressee_screen("帮我关闭这个窗口", rms_peak=0.006, voiceprint_zone="owner")
            self.assertEqual(dec1, "pass")
            dec2, _ = fast_addressee_screen("开启持续模式", rms_peak=0.007, voiceprint_zone="short")
            self.assertEqual(dec2, "pass")
            dec3, _ = fast_addressee_screen("今天天气不错", rms_peak=0.014, voiceprint_zone="uncertain")
            self.assertEqual(dec3, "ignore")

        self.assertGreaterEqual(tuple(int(x) for x in APP_VERSION.split(".")[:3]), (0, 7, 5))


if __name__ == "__main__":
    unittest.main()
