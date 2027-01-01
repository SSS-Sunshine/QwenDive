"""Comprehensive regression tests for QwenDive v0.7.7 / Gateway v5.7.7 (6 class-level upgrades + Android UX polish)."""
from __future__ import annotations

import asyncio
import ctypes
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from client.local_shortcuts import FAST_APP_MAP
from client.version import APP_VERSION
from server import gateway
from server.duplex_lanes import SharedDuplexContext
from server.utterance import parse_request
from server.voice_pipeline import fast_addressee_screen


class DummyWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, obj: dict) -> None:
        self.sent.append(obj)


class Cat1AndCat2ClientTests(unittest.TestCase):
    def test_pid_based_self_window_filter_preserves_third_party_qwendive_tabs(self):
        """Cat 1: Third-party browser tabs titled 'QwenDive' are NEVER hidden; only our own OS PID is skipped."""
        if sys.platform != "win32":
            self.skipTest("Windows HWND test")
        import client.qwendive_app as app_mod

        own_pid = os.getpid()
        other_pid = own_pid + 9999
        fake_windows = {
            101: (own_pid, "python.exe", "QwenDive"),
            202: (other_pid, "chrome.exe", "SSS-Sunshine/QwenDive - GitHub - Google Chrome"),
        }

        def _hid(h):
            return int(h.value) if hasattr(h, "value") else int(h or 0)

        class FakeUser32:
            def GetForegroundWindow(self):
                return 0

            def IsWindowVisible(self, hwnd):
                return _hid(hwnd) in fake_windows

            def IsIconic(self, hwnd):
                return False

            def GetWindowLongW(self, hwnd, idx):
                return 0

            def GetWindowRect(self, hwnd, rect_ptr):
                rc = ctypes.cast(rect_ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
                rc.left, rc.top, rc.right, rc.bottom = 0, 0, 1280, 800
                return True

            def GetWindowTextLengthW(self, hwnd):
                return len(fake_windows.get(_hid(hwnd), (0, "", ""))[2])

            def GetWindowTextW(self, hwnd, buf, n):
                txt = fake_windows.get(_hid(hwnd), (0, "", ""))[2]
                buf.value = txt
                return len(txt)

            def GetWindowThreadProcessId(self, hwnd, pid_ptr):
                if pid_ptr is not None:
                    val = fake_windows.get(_hid(hwnd), (0, "", ""))[0]
                    ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.wintypes.DWORD)).contents.value = val
                return 1

            def EnumWindows(self, cb, lparam):
                for h in list(fake_windows.keys()):
                    cb(h, lparam)
                return True

        fake_u32 = FakeUser32()
        with patch.object(app_mod, "user32", fake_u32), \
             patch.object(app_mod, "_get_proc_name_for_hwnd", side_effect=lambda h: fake_windows.get(int(h), (0, "", ""))[1]), \
             patch.object(app_mod, "_activate_hwnd", return_value=True) as mock_act, \
             patch.object(app_mod, "get_screen_size", return_value=(1920, 1080)), \
             patch.object(app_mod, "get_cursor_pos", return_value=(500, 500)), \
             patch.object(app_mod, "is_client_admin", return_value=False), \
             patch.object(app_mod, "is_uipi_blocked", return_value=False):
            ok, desc = app_mod.focus_open_window("chrome")
            self.assertTrue(ok)
            self.assertIn("QwenDive", desc)
            mock_act.assert_called_once_with(202)

            # Own PID window MUST NOT be matched even if searched directly
            ok_self, _ = app_mod.focus_open_window("python")
            self.assertFalse(ok_self)

            ctx = app_mod.get_window_context(include_uia=False)
            self.assertTrue(any("SSS-Sunshine/QwenDive" in w for w in ctx["open_windows"]))
            self.assertFalse(any(w.startswith("python.exe | QwenDive") for w in ctx["open_windows"]))

    def test_chromium_derivative_penalty_when_chrome_requested(self):
        """Cat 2: Asking for 'chrome' prefers real Google Chrome over 'Chromium' sharing chrome.exe."""
        if sys.platform != "win32":
            self.skipTest("Windows HWND test")
        import client.qwendive_app as app_mod

        other_pid1 = os.getpid() + 111
        other_pid2 = os.getpid() + 222
        fake_windows = {
            301: (other_pid1, "chrome.exe", "Welcome - Chromium"),
            302: (other_pid2, "chrome.exe", "New Tab - Google Chrome"),
        }

        def _hid2(h):
            return int(h.value) if hasattr(h, "value") else int(h or 0)

        class FakeUser32:
            def GetForegroundWindow(self):
                return 301  # Even if Chromium is currently foreground, Google Chrome must win!

            def IsWindowVisible(self, hwnd):
                return _hid2(hwnd) in fake_windows

            def IsIconic(self, hwnd):
                return False

            def GetWindowLongW(self, hwnd, idx):
                return 0

            def GetWindowRect(self, hwnd, rect_ptr):
                rc = ctypes.cast(rect_ptr, ctypes.POINTER(ctypes.wintypes.RECT)).contents
                rc.left, rc.top, rc.right, rc.bottom = 0, 0, 1280, 800
                return True

            def GetWindowTextLengthW(self, hwnd):
                return len(fake_windows[_hid2(hwnd)][2])

            def GetWindowTextW(self, hwnd, buf, n):
                txt = fake_windows[_hid2(hwnd)][2]
                buf.value = txt
                return len(txt)

            def GetWindowThreadProcessId(self, hwnd, pid_ptr):
                if pid_ptr is not None:
                    val = fake_windows.get(_hid2(hwnd), (0, "", ""))[0]
                    ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.wintypes.DWORD)).contents.value = val
                return 1

            def EnumWindows(self, cb, lparam):
                for h in list(fake_windows.keys()):
                    cb(h, lparam)
                return True

        fake_u32 = FakeUser32()
        with patch.object(app_mod, "user32", fake_u32), \
             patch.object(app_mod, "_get_proc_name_for_hwnd", side_effect=lambda h: fake_windows.get(int(h), (0, "", ""))[1]), \
             patch.object(app_mod, "_activate_hwnd", return_value=True) as mock_act:
            ok, desc = app_mod.focus_open_window("chrome")
            self.assertTrue(ok)
            self.assertIn("Google Chrome", desc)
            mock_act.assert_called_once_with(302)

    def test_search_typo_and_control_panel_fast_app_map(self):
        """Cat 2: '搜素' typo parses cleanly as search; '控制面板'/'control panel' map to control.exe."""
        req = parse_request("搜素大话西游")
        self.assertEqual(req.kind, "search")
        self.assertEqual(req.query, "大话西游")
        self.assertNotEqual(parse_request("搜索框").kind, "search")
        self.assertNotEqual(parse_request("搜狗输入法").kind, "search")
        self.assertEqual(FAST_APP_MAP.get("控制面板"), ["control.exe"])
        self.assertEqual(FAST_APP_MAP.get("control panel"), ["control.exe"])


class Cat2To6GatewayBehaviorTests(unittest.TestCase):
    def _make_session(self) -> tuple[gateway.NativeSkydiveSession, DummyWS]:
        ws = DummyWS()
        sess = gateway.NativeSkydiveSession(ws, None, None)
        sess.turn_id = 1
        sess.win_ctx = {
            "screen_w": 1920,
            "screen_h": 1080,
            "foreground_title": "msedge.exe | Test",
            "open_windows": ["msedge.exe | Test"],
            "uia": [],
        }
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", sess.win_ctx))
        sess.speak = AsyncMock()
        sess.send_json = AsyncMock(side_effect=ws.send_json)
        return sess, ws

    def test_local_step_never_hijacks_step3_and_open_app_blocked_recovers(self):
        """Cat 2: local_step only runs on step 1 or step 2 after launch; open_app blocked feeds hints to VLM."""
        sess, _ws = self._make_session()
        seen_local_calls: list[int] = []
        plan_calls: list[dict] = []

        def fake_local_step(text, ctx, launched, scoped):
            seen_local_calls.append(len(plan_calls))
            return None

        async def fake_plan(**kwargs):
            actx = kwargs["addressee_ctx"]
            plan_calls.append(dict(actx))
            step = actx["step"]
            if step == 1:
                return (
                    {"addressed": True, "done": False, "speak": "", "actions": [{"act": "open_app", "app": r"C:\Apps\foo.exe"}]},
                    10.0,
                    "fast",
                )
            if step == 2:
                return (
                    {"addressed": True, "done": False, "speak": "", "actions": [{"act": "click", "x": 500, "y": 500}]},
                    10.0,
                    "fast",
                )
            return (
                {"addressed": True, "done": True, "speak": "好了。", "actions": []},
                10.0,
                "fast",
            )

        exec_results = [
            {"ok": False, "launch_status": "blocked", "error": "应用名非法", "installed_hints": ["FooApp", "Calculator"]},
            {"ok": True, "win_ctx": sess.win_ctx},
        ]
        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(side_effect=exec_results)

        with patch.object(gateway, "local_step", side_effect=fake_local_step), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "打开FooApp并点击首页", force_addressed=True))

        # Step 1 hit open_app blocked -> recovered into step 2 with blocked note + installed_hints
        self.assertGreaterEqual(len(plan_calls), 3)
        self.assertIn("FooApp", plan_calls[1]["stuck_hint"])
        self.assertIn("严禁传入本地文件路径", plan_calls[1]["stuck_hint"])
        # local_step was called on step 1 (idx 0) and step 2 (idx 1, launched=True), NEVER on step 3 (idx 2)!
        self.assertNotIn(2, seen_local_calls)

    def test_uipi_fg_keyboard_blocked_recovers_on_strike1_but_click_still_reports(self):
        """Cat 3: Pure keyboard hotkey hitting elevated fg window pivots once to UIPI_FG_BLOCKED recovery."""
        sess, _ws = self._make_session()
        seen_hints: list[str] = []

        async def fake_plan(**kwargs):
            actx = kwargs["addressee_ctx"]
            seen_hints.append(actx["stuck_hint"])
            if actx["step"] == 1:
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "hotkey", "keys": ["win"]}]}, 10.0, "fast")
            return ({"addressed": True, "done": True, "speak": "已打开。", "actions": [{"act": "open_app", "app": "Notepad"}]}, 10.0, "fast")

        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(side_effect=[
            {"ok": False, "uipi_blocked": True, "error": "当前窗口以管理员权限运行", "win_ctx": sess.win_ctx},
            {"ok": True, "win_ctx": sess.win_ctx},
        ])

        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "打开记事本", force_addressed=True))

        self.assertEqual(len(seen_hints), 2)
        self.assertIn("UIPI_FG_BLOCKED", seen_hints[1])
        sess.speak.assert_awaited()
        self.assertEqual(sess.speak.call_args[0][1], "已打开。")

        # Conversely, a mouse click directly targeting an elevated window MUST NOT silently swallow UIPI
        sess2, _ws2 = self._make_session()
        sess2.plan_batch = AsyncMock(return_value=(
            {"addressed": True, "done": False, "speak": "", "actions": [{"act": "click", "x": 400, "y": 400}]},
            10.0,
            "fast",
        ))
        sess2.execute_batch_on_client = AsyncMock(return_value={
            "ok": False, "uipi_blocked": True, "error": "当前窗口以管理员权限运行，请点击授权", "win_ctx": sess2.win_ctx,
        })
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess2.run_turn(1, "点管理员窗口里的确定", force_addressed=True))
        self.assertEqual(sess2.plan_batch.await_count, 1)
        self.assertIn("管理员权限", sess2.speak.call_args[0][1])

    def test_live_steering_cleared_after_single_executed_step(self):
        """Cat 4: Single live steering gesture (e.g. '往下滑') executes once, archives to HIST, and clears."""
        sess, _ws = self._make_session()
        observed_steering: list[list[str]] = []

        async def fake_plan(**kwargs):
            actx = kwargs["addressee_ctx"]
            observed_steering.append(list(actx["live_steering"]))
            step = actx["step"]
            if step == 1:
                sess.live_steering.append("往下滑")
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "click", "x": 100, "y": 100}]}, 10.0, "fast")
            if step == 2:
                return ({"addressed": True, "done": False, "speak": "", "actions": [{"act": "scroll", "dy": -500}]}, 10.0, "fast")
            return ({"addressed": True, "done": True, "speak": "滑完了。", "actions": []}, 10.0, "fast")

        sess.plan_batch = AsyncMock(side_effect=fake_plan)
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": sess.win_ctx})

        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "看看页面内容", force_addressed=True))

        # Step 1 was interrupted by live_steering -> Step 2 received ["往下滑"] and executed scroll -> Step 3 saw []!
        self.assertEqual(observed_steering[1], ["往下滑"])
        self.assertEqual(observed_steering[2], [])
        self.assertTrue(any("obeyed live steering: 往下滑" in h for h in sess.history))

    def test_reconnect_context_hydration_and_ttl_isolation(self):
        """Cat 5: Short-term per-user reconnect cache hydrates SharedDuplexContext within TTL and isolates users."""
        gateway._USER_RECENT_CONTEXT.clear()
        ctx1 = SharedDuplexContext(max_entries=16)
        ctx1.record_user("A1", "actuator", "帮我打开浏览器查机票")
        ctx1.record_assistant("A1", "actuator", "已打开机票搜索页。")
        gateway._cache_user_recent_context("user-alpha", ctx1)

        ctx2 = SharedDuplexContext(max_entries=16)
        restored = gateway._hydrate_user_recent_context("user-alpha", ctx2)
        self.assertEqual(restored, 2)
        prompt_str = ctx2.format_for_prompt()
        self.assertIn("帮我打开浏览器查机票", prompt_str)
        self.assertIn("已打开机票搜索页", prompt_str)

        # Other user must NOT inherit user-alpha's context
        ctx_other = SharedDuplexContext(max_entries=16)
        self.assertEqual(gateway._hydrate_user_recent_context("user-beta", ctx_other), 0)

        # Expired entry (>TTL) is purged cleanly
        old_ts = time.monotonic() - (gateway._USER_RECENT_CONTEXT_TTL_S + 5.0)
        gateway._USER_RECENT_CONTEXT["user-alpha"] = (old_ts, ctx1.snapshot())
        ctx_exp = SharedDuplexContext(max_entries=16)
        self.assertEqual(gateway._hydrate_user_recent_context("user-alpha", ctx_exp), 0)
        self.assertNotIn("user-alpha", gateway._USER_RECENT_CONTEXT)

    def test_followup_window_uses_llm_judge_and_empty_noop_does_not_extend_window(self):
        """Cat 6: Ambient chatter during in_followup goes to llm_judge (not forced pass), and empty no-op does not extend timer."""
        dec_ambient, _ = fast_addressee_screen(
            "所以有这么一个人走在路上",
            rms_peak=0.04,
            in_followup=True,
            voiceprint_zone="owner",
            listen_mode="smart",
        )
        self.assertEqual(dec_ambient, "llm_judge")

        dec_cmd, _ = fast_addressee_screen(
            "帮我点一下确定",
            rms_peak=0.04,
            in_followup=True,
            voiceprint_zone="owner",
            listen_mode="smart",
        )
        self.assertEqual(dec_cmd, "pass")

        # Empty no-op turn MUST NOT refresh last_addressed_ts
        sess, _ws = self._make_session()
        sess.last_addressed_ts = 123.0
        sess.plan_batch = AsyncMock(return_value=(
            {"addressed": True, "done": True, "speak": "", "explanation": "", "actions": []},
            10.0,
            "fast",
        ))
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(1, "嗯那个", force_addressed=True))
        self.assertEqual(sess.last_addressed_ts, 123.0)

        # Real substantive reply MUST refresh last_addressed_ts
        sess.turn_id = 2
        sess.plan_batch = AsyncMock(return_value=(
            {"addressed": True, "done": True, "speak": "好的。", "explanation": "", "actions": []},
            10.0,
            "fast",
        ))
        with patch.object(gateway, "local_step", return_value=None), \
             patch.object(gateway, "SELF_VERIFY_ENABLED", False):
            asyncio.run(sess.run_turn(2, "帮我看看", force_addressed=True))
        self.assertGreater(sess.last_addressed_ts, 123.0)


class AndroidUxAndVersionTests(unittest.TestCase):
    def test_android_short_name_auto_mic_scaled_cta_and_versions(self):
        strings_xml = (REPO_ROOT / "android" / "app" / "src" / "main" / "res" / "values" / "strings.xml").read_text(encoding="utf-8")
        self.assertIn("<string name=\"a11y_service_label\">QwenDive</string>", strings_xml)
        self.assertNotIn("No-Root", strings_xml)

        app_cfg = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "AppConfig.kt").read_text(encoding="utf-8")
        self.assertIn('"title" to Pair("QwenDive", "QwenDive")', app_cfg)
        self.assertNotIn("QwenDive · No-Root", app_cfg)

        orb_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "FloatingOrbService.kt").read_text(encoding="utf-8")
        self.assertNotIn("btnMic", orb_src)
        self.assertIn("private lateinit var btnCta: CtaActionButton", orb_src)
        self.assertIn("startMicListening()", orb_src)
        self.assertIn('text = "⌨"', orb_src)
        self.assertNotIn("No-Root Co-Pilot Active", orb_src)

        main_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "MainActivity.kt").read_text(encoding="utf-8")
        self.assertIn("pendingStartOrbAfterMic", main_src)
        self.assertIn("onRequestPermissionsResult", main_src)

        apk_script = (REPO_ROOT / "scripts" / "build_beta_android.ps1").read_text(encoding="utf-8")
        self.assertIn('QwenDive-v$CleanVer.apk', apk_script)
        self.assertNotIn("QwenDive-Android-NoRoot", apk_script)

        self.assertGreaterEqual(tuple(int(x) for x in APP_VERSION.split(".")[:3]), (0, 7, 7))
        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version": "5\.(?:7\.[7-9]\d*|[89]\.\d+)"')


if __name__ == "__main__":
    unittest.main()
