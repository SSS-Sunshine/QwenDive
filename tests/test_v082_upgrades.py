"""Comprehensive class-level regression tests for QwenDive v0.8.2 architectural upgrades."""
from __future__ import annotations

import asyncio
import os
import time
import unittest
from unittest.mock import AsyncMock, patch

from client.app_catalog import AppCatalog, AppEntry
from client.clause_coalescer import is_incomplete_clause, stitch_clauses
from client.launch_intent import parse_launch_goal
from client.stop_intent import is_stop_intent
from client import uia_inspector
from server.desktop_policy import Reobserve, bind_actions
from server.utterance import is_replacement_directive, parse_request


class TestPillar1QueuePreemptAndStop(unittest.TestCase):
    def test_self_takeover_triggers_abort(self):
        for phrase in ("我来就行", "没事，我来就行，我来搜", "我自己来", "不用你了", "别管了", "i'll do it", "let me do it"):
            self.assertTrue(is_stop_intent(phrase), f"Expected stop for self-takeover: {phrase!r}")
        for safe in ("帮我打开文档", "点击搜索框", "输入我来就行"):
            self.assertFalse(is_stop_intent(safe), f"Unexpected stop for safe phrase: {safe!r}")

    def test_rejection_replacement_directives_detected(self):
        for phrase in (
            "不用画了，直接关闭",
            "不用画，直接关闭这个叉叉",
            "不是打开文件，是把窗口拖过来",
            "为什么你去找文件了呢？我找的是说你打开QQ现在",
            "这个不对，关闭",
        ):
            self.assertTrue(is_replacement_directive(phrase), f"Expected replacement directive: {phrase!r}")
        for non_rep in ("打开浏览器", "为什么会这样？", "往下翻一下", "今天天气怎么样？"):
            self.assertFalse(is_replacement_directive(non_rep), f"Unexpected replacement: {non_rep!r}")

    def test_complaint_with_replacement_is_not_readonly_question(self):
        req = parse_request("为什么你去找文件了呢？我找的是说你打开QQ现在")
        self.assertEqual(req.kind, "action")
        self.assertEqual(parse_request("你现在画的都是错的").kind, "correction")
        self.assertEqual(parse_request("不用画了，直接关闭").kind, "correction")


class TestPillar1AsyncQueueTTLAndPreempt(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            try:
                from server import gateway
            except ModuleNotFoundError as exc:
                if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                    self.skipTest("Install requirements-server.txt for gateway tests")
                raise
        self.gateway = gateway
        self.ws = AsyncMock()
        with patch.object(gateway, "CPU_GATEWAY_ONLY", True), patch.object(gateway, "H264LiveDecoder"):
            self.session = gateway.NativeSkydiveSession(self.ws, None, None)

    async def asyncTearDown(self):
        self.session.closed = True
        tasks = [lane.task for lane in self.session.lanes.active_lanes()]
        self.session.lanes.cancel_all()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def test_stale_queued_item_expires_and_never_executes(self):
        ran: list[str] = []
        gate = asyncio.Event()

        async def fake_run_turn(turn_id, user_text, **kwargs):
            ran.append(user_text)
            if user_text == "任务一":
                await gate.wait()

        self.session.run_turn = fake_run_turn
        await self.session.dispatch_utterance("任务一", force_direct=True)
        await asyncio.sleep(0.05)
        # Enqueue a stale zombie item (simulating 30s stuck in queue) + a fresh item
        self.session.turn_queue.append({
            "text": "僵尸旧指令",
            "asr_ms": 0.0,
            "rms_peak": 0.1,
            "force_addr": True,
            "override_frame_b64": None,
            "override_ctx": None,
            "aed_tags": [],
            "memory_recent": [],
            "utt_id": "stale-1",
            "voiceprint_zone": "owner",
            "enqueued_at": time.perf_counter() - (self.gateway.TURN_QUEUE_TTL_S + 20.0),
        })
        self.session.turn_queue.append({
            "text": "新鲜指令",
            "asr_ms": 0.0,
            "rms_peak": 0.1,
            "force_addr": True,
            "override_frame_b64": None,
            "override_ctx": None,
            "aed_tags": [],
            "memory_recent": [],
            "utt_id": "fresh-1",
            "voiceprint_zone": "owner",
            "enqueued_at": time.perf_counter(),
        })
        gate.set()
        await asyncio.sleep(0.1)
        self.assertEqual(ran, ["任务一", "新鲜指令"])

    async def test_replacement_directive_preempts_active_actuator_and_flushes_queue(self):
        ran: list[str] = []
        cancelled = asyncio.Event()
        done_replace = asyncio.Event()

        async def fake_run_turn(turn_id, user_text, **kwargs):
            ran.append(user_text)
            if user_text == "画一颗心":
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            elif "关闭" in user_text:
                done_replace.set()

        self.session.run_turn = fake_run_turn
        await self.session.dispatch_utterance("画一颗心", force_direct=True)
        await asyncio.sleep(0.05)
        self.session.turn_queue.append({"text": "排队僵尸", "enqueued_at": time.perf_counter(), "force_addr": True, "asr_ms": 0.0, "rms_peak": 0.1, "override_frame_b64": None, "override_ctx": None, "aed_tags": [], "memory_recent": [], "utt_id": "", "voiceprint_zone": "owner"})
        await self.session.dispatch_utterance("不用画了，直接关闭", force_direct=True)
        await asyncio.wait_for(cancelled.wait(), timeout=2.0)
        await asyncio.wait_for(done_replace.wait(), timeout=2.0)
        self.assertEqual(ran, ["画一颗心", "不用画了，直接关闭"])
        self.assertFalse(self.session.turn_queue)


class TestPillar2ClickGroundingAndCoordGuards(unittest.TestCase):
    def test_match_uia_by_text_uses_spatial_hint_for_duplicate_labels(self):
        controls = [
            {"id": "u1", "t": "Btn", "n": "登录", "x": 969, "y": 131},  # dimmed header
            {"id": "u2", "t": "Btn", "n": "登录", "x": 595, "y": 655},  # active center modal
        ]
        hits_modal = uia_inspector.match_uia_by_text(controls, "登录", hint_xy=(594, 654))
        self.assertEqual(hits_modal[0]["id"], "u2")
        hits_header = uia_inspector.match_uia_by_text(controls, "登录", hint_xy=(960, 130))
        self.assertEqual(hits_header[0]["id"], "u1")

    def test_pixel_center_and_overflow_normalization(self):
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        # Half-resolution pixel center (960, 540) on 1920x1080 -> (500, 500)
        res_center = bind_actions([{"act": "click", "x": 960, "y": 540, "label": "点击视频区域"}], ctx, False)
        self.assertEqual((res_center[0]["x"], res_center[0]["y"]), (500, 500))
        # Pixel x > 1000 (e.g. 1152 on 1920w) -> 600 instead of clamping to 1000
        res_px = bind_actions([{"act": "click", "x": 1152, "y": 540, "label": "点击按钮"}], ctx, False)
        self.assertEqual((res_px[0]["x"], res_px[0]["y"]), (600, 500))

    def test_modal_close_guard_blocks_host_window_close_x(self):
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        with self.assertRaises(Reobserve) as cm:
            bind_actions(
                [{"act": "click", "x": 988, "y": 19, "label": "关闭登录弹窗"}],
                ctx,
                False,
                user_text="把登录弹窗关掉",
            )
        self.assertIn("MODAL_CLOSE_GUARD", str(cm.exception))
        # Explicitly closing the host browser window MUST remain allowed
        ok_close = bind_actions(
            [{"act": "click", "x": 988, "y": 19, "label": "关闭浏览器窗口"}],
            ctx,
            False,
            user_text="关闭浏览器窗口",
        )
        self.assertEqual(len(ok_close), 1)

    def test_dead_right_edge_coord_guard_triggers_reobserve(self):
        ctx = {"screen_w": 1920, "screen_h": 1080, "uia": []}
        with self.assertRaises(Reobserve) as cm:
            bind_actions([{"act": "click", "x": 1000, "y": 440, "label": "点击按钮"}], ctx, False)
        self.assertIn("EDGE_COORD_GUARD", str(cm.exception))

    def test_android_nav_bar_safe_area_clamp(self):
        ctx = {"client_os": "android", "screen_w": 1080, "screen_h": 2400, "has_nav_bar": True, "safe_bottom_y": 948, "uia": []}
        clamped = bind_actions([{"act": "click", "x": 540, "y": 960, "label": "点击底部店铺"}], ctx, False)
        self.assertLess(clamped[0]["y"], 948)
        self.assertEqual(clamped[0]["x"], 540)
        # Swipes must NOT be clamped
        swiped = bind_actions([{"act": "swipe", "x": 500, "y": 960, "x2": 500, "y2": 300, "label": "上滑"}], ctx, False)
        self.assertEqual(swiped[0]["y"], 960)


class TestPillar3To6VerifyLoopsCoalescingAndLaunch(unittest.TestCase):
    def test_gateway_template_loop_and_verify_helpers(self):
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            try:
                from server import gateway
            except ModuleNotFoundError as exc:
                if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                    self.skipTest("Install requirements-server.txt for gateway tests")
                raise
        # Varied Ctrl+F search keywords evade exact signature, but template signature catches them!
        sigs = [
            gateway._action_loop_signature([{"act": "click", "x": 570, "y": 460}, {"act": "hotkey", "keys": ["ctrl", "f"]}, {"act": "type", "text": q}])
            for q in ("回放", "时间", "滑块", "09:30")
        ]
        tpls = [
            gateway._action_template_signature([{"act": "click", "x": 570, "y": 460}, {"act": "hotkey", "keys": ["ctrl", "f"]}, {"act": "type", "text": q}])
            for q in ("回放", "时间", "滑块", "09:30")
        ]
        hit, kind = gateway.detect_action_loop(sigs, tpls)
        self.assertTrue(hit)
        self.assertIn("变参策略循环", kind)

        self.assertTrue(gateway._is_user_handoff_reply("验证码只有3位，无法登录，请确认完整验证码。"))
        self.assertTrue(gateway._is_user_handoff_reply("当前显示扫码界面，请用手机App扫码。"))
        self.assertFalse(gateway._is_user_handoff_reply("已点击确定按钮。"))

        self.assertTrue(gateway._is_undo_or_cancel_steering(["不对，关闭"]))
        self.assertFalse(gateway._is_undo_or_cancel_steering(["换成深色主题"]))

        self.assertTrue(gateway._should_early_merge_step1("我的验证码是814。", "649。", "queued_action"))
        self.assertTrue(gateway._should_early_merge_step1("不要快照，我想。", "做一个滑块", "queued_action"))
        self.assertFalse(gateway._should_early_merge_step1("打开编辑器", "输入天气", "queued_action"))

    def test_coalescer_digit_and_determiner_openness(self):
        for frag in ("我的验证码是814。", "不要快照，我想。", "桌面上有一个。", "发给刚才我打开的那个。", "右下角有一个哦。"):
            self.assertTrue(is_incomplete_clause(frag), f"Expected incomplete: {frag!r}")
        self.assertEqual(stitch_clauses("我的验证码是814。", "649。"), "我的验证码是814649。")
        self.assertEqual(stitch_clauses("open", "chrome"), "open chrome")

    def test_launch_intent_and_app_catalog_generalizations(self):
        self.assertEqual(parse_launch_goal("打开我的浏览器"), ("浏览器", ""))
        self.assertEqual(parse_launch_goal("打开我的电脑"), ("我的电脑", ""))
        self.assertEqual(parse_launch_goal("打开语音播报功能"), ("", ""))

        cat = AppCatalog()
        cat._apps = (
            AppEntry("360 极速浏览器X", "C:\\Apps\\360ChromeX.exe"),
            AppEntry("QQ", "C:\\Apps\\QQ.exe"),
            AppEntry("Calculator", "shell:AppsFolder\\Microsoft.WindowsCalculator"),
        )
        with patch("os.startfile") as m_start, patch("subprocess.Popen") as m_popen:
            r1 = cat.launch("360极速浏览器")
            self.assertEqual(r1.status, "launched")
            self.assertEqual(r1.name, "360 极速浏览器X")
            r2 = cat.launch("计算机")
            self.assertEqual(r2.status, "launched")
            self.assertEqual(r2.name, "Calculator")
            # Category safety invariant: "QQ浏览器" must NEVER launch "QQ"!
            r3 = cat.launch("QQ浏览器")
            self.assertNotEqual(r3.status, "launched")
            self.assertEqual(m_popen.call_count, 1)
            self.assertEqual(m_start.call_count, 1)


if __name__ == "__main__":
    unittest.main()
