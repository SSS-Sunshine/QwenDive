"""Regression tests for v0.8.0 class-level architectural upgrades (zero app-specific overfitting).

Covers all 7 systemic root-cause classes:
  1. Syntactic utterance openness (subordinated clauses, dangling attributives, naming copulas,
     speaker-desire locatives) + short-term incomplete-fragment carry-over
  2. Failsafe-corner vs abort disambiguation + general negation/re-statement live steering + stop_intent
  3. Period-k (k=1..4) cycle & high-frequency thrashing loop detector (`detect_action_loop`)
  4. High-confidence local `open_app` gating + generic category-suffix disambiguation
  5. Focus-free `volume_get` sideband query + natural self-control TTS/silent-mode expressions
  6. First-class VLM `client_control` action + loading-aware `self_verify` + `RUNTIME_STATE` grounding
  7. Android VoiceController noise-floor tuning & gateway `audio_utterance` coalescer parity
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from client.app_catalog import AppCatalog, AppEntry
from client.clause_coalescer import (
    DEFAULT_COALESCE_MS,
    MAX_COALESCE_MERGES,
    is_incomplete_clause,
    stitch_clauses,
)
from client.gestures import Gestures
from client.launch_intent import parse_launch_goal
from client.stop_intent import is_stop_intent
from client.version import APP_VERSION
from client.win_os_interface import SYSTEM_OPS, execute_system_op
from server.duplex_lanes import classify_duplex_intent
from server.gateway import (
    ACTION_TYPES,
    NativeSkydiveSession,
    _is_incomplete_ignore_reason,
    detect_action_loop,
)
from server.utterance import parse_request, parse_self_control_intent, parse_sideband_system_op

ROOT = Path(__file__).resolve().parent.parent


class TestV080UtteranceCoalescing(unittest.TestCase):
    def test_coalescer_defaults_and_open_clauses(self):
        self.assertGreaterEqual(DEFAULT_COALESCE_MS, 1000)
        self.assertGreaterEqual(MAX_COALESCE_MERGES, 4)

        # General syntactically open Chinese clauses that must wait for continuation
        open_cases = [
            "找一找上周。",
            "内核出的那个。",
            "未修复版本的。",
            "苹果mac系统的。",
            "配置好环境之后。",
            "打开这个回复时候。",
            "我现在需要你在最小的代码范围内。",
            "我希望你把。",
            "打开桌面上。",
            "然后要指定一本叫。",
            "大概是在。",
            "同时。",
        ]
        for s in open_cases:
            self.assertTrue(is_incomplete_clause(s), f"Expected open clause: {s!r}")

        # Complete commands / confirmations / selections must stay 0 ms (NOT held!)
        complete_cases = [
            "打开桌面。",
            "好的。",
            "是的。",
            "点那个蓝色的。",
            "换一个大的。",
            "红色的。",
            "打开记事本。",
            "停一下。",
            "这是什么？",
            "保存。",
        ]
        for s in complete_cases:
            self.assertFalse(is_incomplete_clause(s), f"Expected complete 0ms clause: {s!r}")

    def test_stitch_clauses_multi_breath(self):
        s = stitch_clauses("找一找上周。", "苹果系统。")
        s = stitch_clauses(s, "内核出的那个。")
        s = stitch_clauses(s, "关于证书验证的bug。")
        self.assertEqual(s, "找一找上周苹果系统内核出的那个关于证书验证的bug。")

    def test_incomplete_ignore_reason_detection(self):
        self.assertTrue(_is_incomplete_ignore_reason("用户指令语义不完整，缺少宾语"))
        self.assertTrue(_is_incomplete_ignore_reason("仅为陈述句开头，无明确指令"))
        self.assertFalse(_is_incomplete_ignore_reason("用户在和旁边同事聊吃饭"))


class TestV080FailsafeSteeringAndStop(unittest.TestCase):
    def test_failsafe_corner_distinguished_from_abort(self):
        import threading

        abort_ev = threading.Event()
        g_corner = Gestures(
            abort_ev, lambda: True, lambda: 1, {},
            lambda vk, up: None, lambda b, up: None, lambda dx, dy: None, lambda x, y: None,
        )
        with self.assertRaises(RuntimeError) as ctx:
            g_corner.check_batch()
        self.assertIn("已急停", str(ctx.exception))
        self.assertIn("左上角", str(ctx.exception))

        abort_ev.set()
        g_abort = Gestures(
            abort_ev, lambda: False, lambda: 1, {},
            lambda vk, up: None, lambda b, up: None, lambda dx, dy: None, lambda x, y: None,
        )
        with self.assertRaises(RuntimeError) as ctx2:
            g_abort.check_batch()
        self.assertEqual(str(ctx2.exception), "已急停")

    def test_stop_intent_extended_compound_forms(self):
        for s in ("OK停止停止操作。", "我这停不要动了。", "停不要动", "好了停止操作"):
            self.assertTrue(is_stop_intent(s), f"Expected stop intent: {s!r}")

    def test_negation_and_restatement_live_steering(self):
        steering_cases = [
            "我让你在浏览器里找一些相关的资讯。",
            "你不要下载软件，我没有让你下载。",
            "点击过牌，不用加注。",
            "谁让你加注的？",
            "点左边，别点右边。",
        ]
        for s in steering_cases:
            req = parse_request(s)
            self.assertEqual(req.kind, "correction", f"Expected correction for {s!r}, got {req.kind}")
            intent = classify_duplex_intent(s, actuator_busy=True)
            self.assertEqual(intent, "steering", f"Expected live steering for {s!r}, got {intent}")


class TestV080PeriodKLoopBreaker(unittest.TestCase):
    def test_period_1_2_3_4_and_thrashing_detection(self):
        self.assertEqual(detect_action_loop(["A", "A"])[0], True)
        self.assertEqual(detect_action_loop(["A", "B", "A", "B"])[0], True)
        # Period-3: Start -> Search -> Browser -> Start -> Search -> Browser
        hit3, kind3 = detect_action_loop(["Start", "TypeSearch", "ClickResult", "Start", "TypeSearch", "ClickResult"])
        self.assertTrue(hit3)
        self.assertIn("P3", kind3)
        # Period-4: Edit -> Save -> FocusTerm -> Run -> Edit -> Save -> FocusTerm -> Run
        hit4, kind4 = detect_action_loop(["Edit", "Save", "Term", "Run", "Edit", "Save", "Term", "Run"])
        self.assertTrue(hit4)
        self.assertIn("P4", kind4)
        # High-frequency thrashing (4 hits in 12 steps despite noise)
        hit_thrash, kind_t = detect_action_loop(["X", "A", "Y", "B", "X", "C", "X", "D", "E", "X"])
        self.assertTrue(hit_thrash)
        self.assertIn("高频", kind_t)
        # Distinct progression must NOT false-trigger
        self.assertFalse(detect_action_loop(["A", "B", "C", "D", "E"])[0])


class TestV080LaunchGatingAndAppCatalog(unittest.TestCase):
    def test_reject_descriptive_non_app_targets_and_strip_fillers(self):
        for non_app in (
            "打开央视网数制频道人工智能。",
            "打开有小车的时尚科技秀的。",
            "打开这个回复。",
            "打开直播频道。",
        ):
            app, _ = parse_launch_goal(non_app)
            self.assertEqual(app, "", f"Should NOT hijack as open_app: {non_app!r} -> {app!r}")

        # Harmless spoken fillers stripped cleanly
        app_w, _ = parse_launch_goal("打开个记事本我看。")
        self.assertEqual(app_w, "记事本")
        app_m, _ = parse_launch_goal("打开我的电脑。")
        self.assertEqual(app_m, "我的电脑")

    def test_generic_category_suffix_disambiguation(self):
        cat = AppCatalog()
        cat._apps = (
            AppEntry("画图", r"C:\Windows\System32\mspaint.exe"),
            AppEntry("截图工具", r"C:\Windows\System32\SnippingTool.exe"),
        )
        cat._refresh_at = 10**12
        with patch("client.app_catalog.subprocess.Popen") as popen:
            res = cat.launch("画图工具")
        self.assertEqual(res.status, "launched")
        self.assertEqual(res.name, "画图")
        popen.assert_called_once()


class TestV080SidebandSelfControlAndGatewayRuntime(unittest.TestCase):
    def test_sideband_volume_get_and_tts_mode_phrases(self):
        op = parse_sideband_system_op("当前音量。")
        self.assertIsNotNone(op)
        self.assertEqual(op["op"], "volume_get")
        op2 = parse_sideband_system_op("帮我看看现在系统音量是多少？")
        self.assertIsNotNone(op2)
        self.assertEqual(op2["op"], "volume_get")
        self.assertIn("volume_get", SYSTEM_OPS)

        self.assertEqual(parse_self_control_intent("取消静音模式。"), "tts_on")
        self.assertEqual(parse_self_control_intent("退出静音模式"), "tts_on")
        self.assertEqual(parse_self_control_intent("打开这个回复时候有声音"), "tts_on")
        self.assertEqual(parse_self_control_intent("开启静音模式"), "tts_off")

    def test_execute_system_op_volume_get(self):
        with patch("client.win_os_interface.get_master_volume_state", return_value=(True, "system:volume_get(42%, muted=False)", "当前系统音量 42%（未静音）")):
            ok, detail, note = execute_system_op("volume_get", hotkey_fn=lambda k: None)
        self.assertTrue(ok)
        self.assertIn("42%", detail)
        self.assertIn("42%", note)

    def test_vlm_client_control_and_fragment_carryover(self):
        self.assertIn("client_control", ACTION_TYPES)

        class _FakeWS:
            def __init__(self):
                self.sent = []
            async def send_text(self, s):
                self.sent.append(json.loads(s))
            async def send_json(self, d):
                self.sent.append(d)

        async def _run():
            ws = _FakeWS()
            sess = NativeSkydiveSession(ws, None, None)
            rep = await sess._apply_client_control_op("tts_on")
            self.assertTrue(sess.voice_reply_enabled)
            self.assertIn("语音播报", rep)
            self.assertTrue(any(m.get("type") == "client_control" and m.get("op") == "tts_on" for m in ws.sent))

            # Verify incomplete-fragment carry-over stitches consecutive owner fragments <= 4.5s apart
            import time
            sess._incomplete_carry_text = "找一找上周。"
            sess._incomplete_carry_ts = time.perf_counter()
            sess._incomplete_carry_vp = "owner"
            dispatched = []

            async def _capture_dispatch(text, **kwargs):
                dispatched.append(text)

            sess.dispatch_utterance = _capture_dispatch  # type: ignore[assignment]
            await sess.ingest_local_transcript({"text": "苹果系统证书验证bug。", "voiceprint_zone": "owner", "coalesced": True})
            self.assertEqual(dispatched, ["找一找上周苹果系统证书验证bug。"])

        asyncio.run(_run())

    def test_versions_and_android_source_wiring(self):
        from client.version import parse_version
        self.assertGreaterEqual(parse_version(APP_VERSION), (0, 8, 0))
        gw_src = (ROOT / "server" / "gateway.py").read_text(encoding="utf-8")
        self.assertRegex(gw_src, r'"version":\s*"5\.8\.\d+"')
        self.assertIn("sess.ingest_local_transcript", gw_src)
        self.assertIn("LOADING:", gw_src)

        vc_src = (ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "VoiceController.kt").read_text(encoding="utf-8")
        self.assertIn("SPEECH_MIN_RMS = 0.022f", vc_src)
        self.assertIn("END_SILENCE_FRAMES = 20", vc_src)

        client_src = (ROOT / "client" / "qwendive_app.py").read_text(encoding="utf-8")
        self.assertIn("active_until[0] = now + 0.48", client_src)
        self.assertIn("monitor_count", client_src)


if __name__ == "__main__":
    unittest.main()
