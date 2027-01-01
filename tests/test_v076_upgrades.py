"""Comprehensive regression tests for QwenDive v0.7.6 / Gateway v5.7.6 (6 class-level upgrades + clean UI)."""
from __future__ import annotations

import asyncio
import ctypes.wintypes as wt
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from client.app_catalog import AppCatalog, AppEntry, LaunchResult
from client.launch_intent import parse_launch_goal
from client.version import APP_VERSION
from server import gateway
from server.utterance import parse_request, parse_self_control_intent, parse_sideband_system_op


REPO_ROOT = Path(__file__).resolve().parents[1]


class Cat2AndCat3ParsingTests(unittest.TestCase):
    def test_compound_question_with_imperative_routes_to_action(self):
        self.assertEqual(parse_request("为什么是静音模式啊？把声音全部打开啊。").kind, "action")
        self.assertEqual(parse_request("怎么回事？帮我关掉这个窗口。").kind, "action")
        # Pure questions remain questions
        self.assertEqual(parse_request("为什么你又按错了？").kind, "question")
        self.assertEqual(parse_request("打开日历这句话是什么意思").kind, "question")

    def test_tts_self_control_and_external_audio_guard(self):
        self.assertEqual(parse_self_control_intent("打开语音播报"), "tts_on")
        self.assertEqual(parse_self_control_intent("帮我开启语音回复吧"), "tts_on")
        self.assertEqual(parse_self_control_intent("发出语音"), "tts_on")
        self.assertEqual(parse_self_control_intent("turn on voice reply"), "tts_on")
        self.assertEqual(parse_self_control_intent("关闭语音播报"), "tts_off")
        self.assertEqual(parse_self_control_intent("切回静音回复"), "tts_off")
        self.assertEqual(parse_self_control_intent("disable tts"), "tts_off")
        # External OS audio stays out of self-control
        self.assertEqual(parse_self_control_intent("把系统声音调至15%"), "")
        self.assertEqual(parse_self_control_intent("把电脑静音"), "")

    def test_sideband_system_op_parser(self):
        self.assertEqual(
            parse_sideband_system_op("把系统声音调至15%。"),
            {"act": "system_op", "op": "volume_set", "value": "15", "label": "设置系统音量15%"},
        )
        self.assertEqual(parse_sideband_system_op("调低一点系统声音。")["op"], "volume_down")
        self.assertEqual(parse_sideband_system_op("帮我调高音量")["op"], "volume_up")
        self.assertEqual(parse_sideband_system_op("把电脑静音")["op"], "volume_mute")
        # Guarded against search/compound/quoted payloads
        self.assertIsNone(parse_sideband_system_op("搜索怎么调低系统音量"))
        self.assertIsNone(parse_sideband_system_op("把系统声音调到50%然后打开浏览器"))
        self.assertIsNone(parse_sideband_system_op("帮我输入“把系统声音调至15%”"))

    def test_clean_ui_removed_continuous_button_and_qa_honesty_rules(self):
        app_src = (REPO_ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertNotIn("comp_bar.addWidget(self.btn_comp_cont)", app_src)
        self.assertIn("voice_reply_enabled", app_src)
        self.assertIn("tts_on", app_src)
        self.assertIn("ACTIVE_PEER_LANES:none", gateway.SKYDIVE_SYSTEM_PARALLEL_QA)
        self.assertIn("voice_reply_tts=off", gateway.SKYDIVE_SYSTEM_PARALLEL_QA)
        self.assertGreaterEqual(tuple(int(x) for x in APP_VERSION.split(".")[:3]), (0, 7, 6))
        gw_src = (REPO_ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version": "5\.(?:7\.[6-9]\d*|[89]\.\d+)"')


class Cat5AndCat6ClientTests(unittest.TestCase):
    def test_short_word_particle_guard_and_2char_cjk_candidate_suggestion(self):
        # 2-char ASR slip "到吧" must NOT be shaved down to 1-char "到"
        self.assertEqual(parse_launch_goal("帮我打开到吧"), ("到吧", ""))
        # 3-char "豆包吧" still strips polite particle "吧" -> "豆包"
        self.assertEqual(parse_launch_goal("帮我打开豆包吧"), ("豆包", ""))

        catalog = AppCatalog()
        doubao = AppEntry("豆包", r"C:\Apps\Doubao.exe")
        with patch("client.app_catalog._read_apps", return_value=(doubao,)):
            catalog._refresh()
        res = catalog.launch("豆宝")
        self.assertEqual(res, LaunchResult("ambiguous", "豆宝", ("豆包",)))

    def test_click_and_click_text_merge_in_loop_signature(self):
        s1 = gateway._action_loop_signature([{"act": "click", "x": 410, "y": 410}])
        s2 = gateway._action_loop_signature([{"act": "click_text", "text": "Play", "x": 415, "y": 408}])
        self.assertEqual(s1, s2)

    @unittest.skipUnless(sys.platform == "win32", "Win32 64-bit kernel32 prototypes")
    def test_kernel32_64bit_handle_prototypes_and_fg_focus_fast_path(self):
        from client import qwendive_app as app

        self.assertEqual(app.kernel32.OpenProcess.restype, wt.HANDLE)
        self.assertEqual(app.kernel32.CloseHandle.argtypes, [wt.HANDLE])

        fake_u32 = MagicMock()
        fake_u32.GetForegroundWindow.return_value = 54321
        fake_u32.IsWindowVisible.return_value = True
        fake_u32.IsIconic.return_value = False
        fake_u32.GetWindowTextLengthW.return_value = 6

        def _fake_text(_h, buf, _n):
            buf.value = "问候 - 豆包"
            return len(buf.value)

        fake_u32.GetWindowTextW.side_effect = _fake_text
        with patch.multiple(
            app,
            user32=fake_u32,
            _get_proc_name_for_hwnd=lambda h: "Doubao.exe" if h == 54321 else "",
        ):
            ok, desc = app.focus_open_window("Doubao")
        self.assertTrue(ok)
        self.assertIn("Doubao.exe", desc)


class Cat1ToCat5AsyncGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_headless_volume_system_op_skips_visual_self_verify(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 1
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", {"foreground_title": "Game", "uia": []}))
        sess.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "detail": "system:volume_set(15%, verified=15%)", "win_ctx": {"foreground_title": "Game", "uia": []}}
        )
        sess.speak = AsyncMock()

        async def _plan(**kw):
            return (
                {
                    "addressed": True,
                    "done": True,
                    "sensitive": False,
                    "speak": "已将音量调至15%。",
                    "actions": [{"act": "system_op", "op": "volume_set", "value": "15", "label": "调至15%"}],
                },
                5.0,
                "fast",
            )

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_plan), \
             patch.object(gateway, "_verify_screen", AsyncMock(return_value=(False, "no osd"))) as verify_mock, \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "0"}):
            await sess.run_turn(1, "把系统声音调至15%", force_addressed=True)

        verify_mock.assert_not_awaited()
        self.assertEqual(sess.execute_batch_on_client.await_count, 1)

    async def test_tts_self_control_updates_state_and_emits_client_control(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.speak = AsyncMock()
        self.assertFalse(sess.voice_reply_enabled)

        await sess.dispatch_utterance("打开语音播报", force_direct=True)
        self.assertTrue(sess.voice_reply_enabled)
        sent = [c.args[0] for c in sess.ws.send_json.await_args_list]
        self.assertIn({"type": "client_control", "op": "tts_on"}, sent)

        await sess.dispatch_utterance("关闭语音播报", force_direct=True)
        self.assertFalse(sess.voice_reply_enabled)
        sent2 = [c.args[0] for c in sess.ws.send_json.await_args_list]
        self.assertIn({"type": "client_control", "op": "tts_off"}, sent2)

    async def test_sideband_volume_runs_immediately_while_gui_actuator_busy(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.speak = AsyncMock()
        sess.execute_batch_on_client = AsyncMock(return_value={"ok": True, "detail": "system:volume_set(15%)"})
        started = asyncio.Event()
        release = asyncio.Event()

        async def _busy_turn(*args, **kwargs):
            started.set()
            await release.wait()

        sess.run_turn = AsyncMock(side_effect=_busy_turn)
        try:
            await sess.dispatch_utterance("打开一个本地应用", force_direct=True)
            await asyncio.wait_for(started.wait(), 1.0)
            self.assertTrue(sess.lanes.has_active_role("actuator"))

            # Volume command runs via sideband IMMEDIATELY without queuing or cancelling GUI turn!
            await sess.dispatch_utterance("把系统声音调至15%。", force_direct=True)
            await asyncio.sleep(0.05)
            self.assertEqual(len(sess.turn_queue), 0)
            self.assertTrue(sess.lanes.has_active_role("actuator"))
            sess.execute_batch_on_client.assert_awaited_once()
            acts = sess.execute_batch_on_client.await_args.args[0]
            self.assertEqual(acts[0]["op"], "volume_set")
            self.assertEqual(acts[0]["value"], "15")
        finally:
            release.set()
            sess.closed = True
            sess.lanes.cancel_all()

    async def test_live_steering_supersedes_verify_goal_and_ocr_miss_bans_click_text(self):
        sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 2
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZQ==", {"foreground_title": "Browser", "uia": []}))
        sess.execute_batch_on_client = AsyncMock(
            return_value={
                "ok": True,
                "ocr_missed_texts": ["Play"],
                "win_ctx": {"foreground_title": "Browser", "uia": []},
            }
        )
        sess.speak = AsyncMock()
        hints_seen: list[str] = []
        n = {"c": 0}

        async def _plan(**kw):
            n["c"] += 1
            hints_seen.append(str(kw["addressee_ctx"].get("stuck_hint") or ""))
            if n["c"] == 1:
                return (
                    {
                        "addressed": True,
                        "done": False,
                        "actions": [{"act": "click_text", "text": "Play", "x": 410, "y": 410}],
                    },
                    5.0,
                    "plan",
                )
            if n["c"] == 2:
                return (
                    {
                        "addressed": True,
                        "done": False,
                        "actions": [{"act": "click_text", "text": "Play", "x": 410, "y": 410}],
                    },
                    5.0,
                    "plan",
                )
            if n["c"] == 3:
                # User redirects mid-turn via live_steering before final completion
                sess.live_steering.append("地址栏输入百度")
                return {"addressed": True, "done": False, "actions": []}, 5.0, "plan"
            return {"addressed": True, "done": True, "speak": "已打开百度", "actions": []}, 5.0, "plan"

        with patch.object(gateway, "_plan_skydive_windows_batch", side_effect=_plan), \
             patch.object(gateway, "_verify_screen", AsyncMock(return_value=(True, "ok"))) as verify_mock, \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "0"}):
            await sess.run_turn(2, "点击接受", force_addressed=True)

        # Client only executed step 1; step 2's repeated OCR-missed click_text("Play") was banned locally!
        self.assertEqual(sess.execute_batch_on_client.await_count, 1)
        self.assertTrue(any("CLICK_TEXT_BANNED" in h for h in hints_seen))
        verify_mock.assert_awaited_once()
        verify_goal = verify_mock.await_args.args[2]
        self.assertIn("以用户最新改道/修正目标为准", verify_goal)
        self.assertIn("地址栏输入百度", verify_goal)

    async def test_runtime_state_includes_audio_flags_and_autonomous_mode_semantics(self):
        captured: list[str] = []

        class _FakeStreamResp:
            status_code = 200
            def raise_for_status(self):
                pass
            async def aiter_lines(self):
                payload = json.dumps({
                    "choices": [{"delta": {"content": json.dumps({"addressed": True, "done": True, "speak": "ok", "actions": []})}}]
                })
                yield f"data: {payload}"
                yield "data: [DONE]"
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False

        def _fake_stream(_method, _url, **kwargs):
            content = kwargs["json"]["messages"][1]["content"]
            captured.append(content if isinstance(content, str) else content[-1]["text"])
            return _FakeStreamResp()

        with patch.object(gateway._http, "stream", side_effect=_fake_stream), \
             patch.dict(os.environ, {"QWENDIVE_TEXT_ONLY_MODEL": "1"}):
            plan, _, _ = await gateway._plan_skydive_windows_batch(
                "",
                "你会说话吗",
                [],
                {"foreground_title": "Desktop"},
                addressee_ctx={"step": 1, "voice_reply_enabled": False, "mic_muted": False, "force_addressed": True},
                qa_lane_mode=True,
            )
        self.assertIsNotNone(plan)
        self.assertIn("voice_reply_tts=off", captured[0])
        self.assertIn("mic_muted=off", captured[0])
        self.assertIn("autonomous_execution=on_no_per_step_confirm", captured[0])


if __name__ == "__main__":
    unittest.main()
