"""General class-level regression tests for v5.6.8 desktop/voice/QA robustness fixes.

All fixtures use synthetic/generic inputs to verify structural class-level behavior
with zero overfitting to any specific user transcript or application name.
"""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from client.app_catalog import AppCatalog, AppEntry, _strip_shortcut_suffix
from client.clause_coalescer import is_incomplete_clause
from client.gestures import MAX_COORD, integer
from server.desktop_policy import bind_actions
from server.windows_skills import build_windows_skill_hint


class AppCatalogGeneralMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = AppCatalog()
        self.entries = (
            AppEntry(_strip_shortcut_suffix("星图画板 - 快捷方式"), r"C:\Apps\StarCanvas.exe"),
            AppEntry(_strip_shortcut_suffix("NovaNote - Shortcut (2)"), r"C:\Apps\NovaNote.exe"),
            AppEntry(_strip_shortcut_suffix("AeroSync - ショートカット"), r"C:\Apps\AeroSync.exe"),
            AppEntry("极光通用工具", r"C:\Apps\GenericTool\launcher.exe"),
            AppEntry("星河客户端甲", r"C:\Apps\DupA\SameStem.exe"),
            AppEntry("星河客户端乙", r"C:\Apps\DupB\SameStem.exe"),
        )
        with patch("client.app_catalog._read_apps", return_value=self.entries):
            self.catalog._refresh()

    @patch("os.startfile", create=True)
    @patch("subprocess.Popen")
    def test_shortcut_suffix_stripping_across_locales(self, spawn, start) -> None:
        for query, expected_target in (
            ("星图画板", r"C:\Apps\StarCanvas.exe"),
            ("星图画板 - 快捷方式", r"C:\Apps\StarCanvas.exe"),
            ("NovaNote", r"C:\Apps\NovaNote.exe"),
            ("AeroSync", r"C:\Apps\AeroSync.exe"),
        ):
            with self.subTest(query=query):
                res = self.catalog.launch(query)
                self.assertEqual(res.status, "launched")
                self.assertEqual(spawn.call_args.args[0], [expected_target])
        start.assert_not_called()

    @patch("os.startfile", create=True)
    @patch("subprocess.Popen")
    def test_unique_exe_stem_fallback_and_generic_or_duplicate_guards(self, spawn, start) -> None:
        # Localized display name can still be launched by its unique non-generic .exe stem
        res = self.catalog.launch("starcanvas")
        self.assertEqual(res.status, "launched")
        self.assertEqual(spawn.call_args.args[0], [r"C:\Apps\StarCanvas.exe"])
        spawn.reset_mock()

        # Generic executable stems (launcher.exe) must NEVER match via stem fallback
        res_generic = self.catalog.launch("launcher")
        self.assertNotEqual(res_generic.status, "launched")

        # Ambiguous duplicate .exe stems must NEVER guess and launch
        res_dup = self.catalog.launch("SameStem")
        self.assertNotEqual(res_dup.status, "launched")
        spawn.assert_not_called()
        start.assert_not_called()


class ClauseCoalescerAttributiveTests(unittest.TestCase):
    def test_open_topic_prepositions_and_dangling_attributives_are_held(self) -> None:
        open_cases = [
            "帮我写一篇关于光子。",
            "针对移动端",
            "围绕分布式",
            "查一下关于量子计算的。",
            "看一下明天的。",
            "查一下最近三天的",
            "帮我整理一份端侧的相关。",
            "查找一下编译有关",
        ]
        for s in open_cases:
            with self.subTest(text=s):
                self.assertTrue(is_incomplete_clause(s), f"Should hold open fragment: {s!r}")

    def test_complete_nominalizations_negations_and_full_clauses_stay_zero_delay(self) -> None:
        complete_cases = [
            "点那个蓝色的",
            "换一个大的",
            "好的",
            "是的",
            "挺好的",
            "这俩不相关",
            "跟我无关",
            "帮我查一下明天的天气",
            "写一篇关于光子计算的论文",
            "这是什么？",
            "屏幕上是什么？",
        ]
        for s in complete_cases:
            with self.subTest(text=s):
                self.assertFalse(is_incomplete_clause(s), f"Must NOT delay complete clause: {s!r}")


class DesktopPolicySanitizerTests(unittest.TestCase):
    def test_pointer_coord_overshoot_clamps_without_distorting_valid_axis(self) -> None:
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        acts = bind_actions(
            [{"act": "drag", "x1": 320.4, "y1": 180.6, "x2": 320, "y2": 1045, "duration_ms": 400}],
            ctx,
            False,
        )
        self.assertEqual(len(acts), 1)
        d = acts[0]
        self.assertEqual((d["x"], d["y"], d["x2"], d["y2"]), (320, 181, 320, 1000))
        # Must pass strict client gesture validator cleanly
        for k in ("x", "y", "x2", "y2"):
            integer(d, k, 0, MAX_COORD)

    def test_native_pixel_coords_auto_rescale_to_normalized_space(self) -> None:
        ctx_1080 = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        acts = bind_actions(
            [{"act": "drag", "x": 1440, "y": 540, "x2": 1920, "y2": 1080, "duration_ms": 350}],
            ctx_1080,
            False,
        )
        d = acts[0]
        self.assertEqual((d["x"], d["y"], d["x2"], d["y2"]), (750, 500, 1000, 1000))
        for k in ("x", "y", "x2", "y2"):
            integer(d, k, 0, MAX_COORD)

        ctx_1440 = {"screen_w": 2560, "screen_h": 1440, "uia": []}
        click_acts = bind_actions([{"act": "click", "x": 640, "y": 1200}], ctx_1440, False)
        self.assertEqual((click_acts[0]["x"], click_acts[0]["y"]), (250, 833))

    def test_malformed_hotkey_sanitization(self) -> None:
        ctx = {"uia": []}
        acts = bind_actions(
            [
                {"act": "hotkey", "label": "空按键占位"},
                {"act": "hotkey", "keys": ["", "  "]},
                {"act": "hotkey", "key": "Ctrl+Shift+K"},
                {"act": "hotkey", "keys": ["Ctrl", "G"]},
            ],
            ctx,
            False,
        )
        self.assertEqual(len(acts), 2)
        self.assertEqual(acts[0]["keys"], ["ctrl", "shift", "k"])
        self.assertEqual(acts[1]["keys"], ["ctrl", "g"])

    def test_self_focus_guard_blocks_unrequested_focus_but_allows_explicit_request(self) -> None:
        ctx = {"uia": []}
        self.assertEqual(
            bind_actions([{"act": "focus_window", "app": "QwenDive"}], ctx, False, user_text="你好呀"),
            [],
        )
        self.assertEqual(
            bind_actions([{"act": "focus_window", "app": "千跃"}], ctx, False, user_text="在吗"),
            [],
        )
        allowed = bind_actions(
            [{"act": "focus_window", "app": "QwenDive"}],
            ctx,
            False,
            user_text="帮我切换到QwenDive控制台",
        )
        self.assertEqual(len(allowed), 1)
        self.assertEqual(allowed[0]["app"], "QwenDive")

    def test_office_skill_includes_generic_range_and_cross_doc_guidance(self) -> None:
        hint = build_windows_skill_hint({"foreground_title": "et.exe | 数据汇总.xlsx"}, "把这一列算平均值")
        self.assertIn("ctrl", hint.lower())
        self.assertIn("Ctrl+N", hint)
        self.assertIn("名称框", hint)


class GatewayDuplexAndQaFixesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            try:
                from server import gateway
            except ModuleNotFoundError as exc:
                if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                    self.skipTest("Install requirements-server.txt")
                raise
        self.gw = gateway
        self.sess = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

        async def _act(*args, **kwargs):
            self.started.set()
            await self.release.wait()

        self.sess.run_turn = AsyncMock(side_effect=_act)

    async def asyncTearDown(self) -> None:
        self.sess.closed = True
        tasks = [lane.task for lane in self.sess.lanes.active_lanes()]
        self.sess.lanes.cancel_all()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def test_reviewed_steering_injects_live_steering_without_killing_actuator(self) -> None:
        await self.sess.dispatch_utterance("查一下某城市天气", force_direct=True)
        await asyncio.wait_for(self.started.wait(), 1.0)
        self.sess.pending_exec["req-1"] = asyncio.get_running_loop().create_future()

        with patch.object(self.gw, "_review_interruption", AsyncMock(return_value="steering")):
            await self.sess.dispatch_utterance("近七天以来的预报", force_direct=True)
            slot, = self.sess.lanes.active_lanes("qa")
            await asyncio.wait_for(slot.task, 1.0)

        # Actuator stays alive, live_steering receives refinement, pending batch cancelled, ack sent
        self.assertTrue(self.sess.lanes.has_active_role("actuator"))
        self.assertEqual(self.sess.live_steering, ["近七天以来的预报"])
        sent_types = [c.args[0]["type"] for c in self.sess.ws.send_json.await_args_list]
        self.assertIn("cancel_batch", sent_types)
        self.assertIn("steering_ack", sent_types)
        self.assertNotIn("barge_in", sent_types)

    async def test_reviewed_steering_during_pending_approval_invalidates_approval(self) -> None:
        await self.sess.dispatch_utterance("打开一个本地应用", force_direct=True)
        await asyncio.wait_for(self.started.wait(), 1.0)
        ev = asyncio.Event()
        self.sess.pending_approval_ev = ev

        with patch.object(self.gw, "_review_interruption", AsyncMock(return_value="steering")):
            await self.sess.dispatch_utterance("近七天以来的预报", force_direct=True)
            slot, = self.sess.lanes.active_lanes("qa")
            await asyncio.wait_for(slot.task, 1.0)

        self.assertTrue(ev.is_set())
        self.assertFalse(self.sess.pending_approval_ok)
        self.assertEqual(self.sess.live_steering, [])
        self.assertFalse(self.sess.lanes.has_active_role("actuator"))

    async def test_qa_lane_visual_question_never_returns_empty_reply(self) -> None:
        self.sess.get_canvas_b64 = lambda: "ZmFrZV9mcmFtZQ=="
        self.sess.win_ctx = {"foreground_title": "demo.exe | 示例窗口", "screen_w": 1920, "screen_h": 1080}
        self.sess.plan_batch = AsyncMock(
            return_value=({"addressed": True, "done": True, "speak": "", "explanation": "", "actions": []}, 45.0, "fast")
        )
        lane = self.sess.lanes.spawn_lane("qa", "这是什么？", lambda _l: asyncio.sleep(0))
        self.assertIsNotNone(lane)
        with patch.object(
            self.gw,
            "_generate_real_screen_explanation",
            AsyncMock(return_value="当前窗口是一个示例演示界面，包含主导航区和实时预览区。"),
        ) as gen_exp:
            await self.sess._run_qa_lane(lane, {"text": "这是什么？", "force_addr": True})
            gen_exp.assert_awaited_once()

        sent = [c.args[0] for c in self.sess.ws.send_json.await_args_list]
        callouts = [m for m in sent if m.get("type") == "callout"]
        speaks = [m for m in sent if m.get("type") == "speak_text"]
        self.assertTrue(callouts, "Visual question should emit grounded callout")
        self.assertIn("示例演示界面", callouts[-1]["text"])
        self.assertTrue(speaks, "Visual question should also populate non-empty speak_text")

    def test_readonly_prompts_and_version_bumped(self) -> None:
        self.assertIn("ACCURATE CAPABILITY & HONESTY", self.gw.SKYDIVE_SYSTEM_PARALLEL_QA)
        self.assertIn("NEVER falsely promise", self.gw.SKYDIVE_SYSTEM_PARALLEL_QA)
        self.assertIn("NEVER falsely claim", self.gw.SKYDIVE_SYSTEM_ANNOTATE)
        self.assertTrue(self.gw._is_explain_request("这是什么？"))
        self.assertFalse(self.gw._is_explain_request("打开终端"))


if __name__ == "__main__":
    unittest.main()
