"""Regression fixtures for failures that span multiple spoken turns."""
import json
import os
import sys
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch

from server.desktop_policy import (
    DesktopScope, Reobserve, bind_actions, local_step, search_fields, search_term, simple_expression,
)


def field(name, idx, page=False):
    return {"id": f"u{idx:012x}", "n": name, "doc": page, "t": "Input", "x": 450, "y": 70 + 80 * idx}


PAGE = {"foreground_title": "msedge.exe | 影像资料库", "foreground_id": "72",
        "uia": [field("地址和搜索栏", 1), field("搜索馆藏", 2, True)]}
KEYS = {"foreground_title": "panel.exe | 数值面板", "foreground_id": "99",
        "uia": [{"t": "Btn", "n": k} for k in "0123456789+=C"]}


class DesktopPolicyTests(unittest.TestCase):
    def test_action_is_based_on_screen_evidence_and_preserves_query(self):
        self.assertEqual([PAGE["uia"][1]], search_fields(PAGE))
        plan = local_step("然后搜索 蓝 色星球。", PAGE, False, True)
        click, edit = bind_actions(plan["actions"], PAGE, True)
        self.assertEqual(click["target_id"], PAGE["uia"][1]["id"])
        self.assertEqual(edit["_focus_id"], click["target_id"])
        self.assertEqual(edit["text"], "蓝 色星球")
        self.assertFalse(edit["click_first"])
        self.assertTrue(edit["press_enter"])
        self.assertFalse(search_term("用浏览器全网搜索 新书"))
        self.assertIsNone(local_step("搜索论文，然后打开第一项", PAGE, False, True))

    def test_stable_targets_and_unblocked_visual_actions(self):
        # Valid UIA target_id resolves to exact observed coordinates
        self.assertEqual(bind_actions([{"act": "click", "target_id": "#2"}], PAGE, True)[0]["target_id"],
                         PAGE["uia"][1]["id"])
        # Visual clicks, multiple clicks, hotkeys, type, and URL opens are NOT blocked by Reobserve
        for action in (
            {"act": "open_app", "app": "https://www.bilibili.com"},
            {"act": "hotkey", "keys": ["ctrl", "l"]},
            {"act": "type", "text": "何子桥", "click_first": False},
            {"act": "click", "x": 300, "y": 50},
            {"act": "bg_subtask", "cmd": "dir"},
        ):
            with self.subTest(action=action):
                self.assertEqual(len(bind_actions([action], PAGE, True)), 1)
        self.assertEqual(len(bind_actions([{"act": "click", "x": 10, "y": 20}] * 3, PAGE, False)), 3)
        # Invalid target_id with no (x, y) is safely dropped instead of crashing the turn
        self.assertEqual(bind_actions([{"act": "click", "target_id": "61"}], PAGE, True), [])
        # DesktopScope never deadlocks subsequent turns
        scope = DesktopScope()
        scope.invalidate()
        self.assertFalse(scope.pending_failure())

    def test_changed_or_expired_scope(self):
        scope = DesktopScope()
        scope.remember("查看资料", PAGE)
        self.assertFalse(scope.changed(PAGE))
        self.assertFalse(scope.changed(dict(PAGE, foreground_title="msedge.exe | 医学课本")))
        scope.updated -= 130
        self.assertFalse(scope.current())
        self.assertNotIn("资料", scope.hint(False))

    def test_bilibili_direct_and_two_turn_search_unblocked(self):
        for phrase in ("打开B站，搜索何子桥", "搜索何子桥，打开B站", "B站搜何子桥"):
            plan = local_step(phrase, PAGE, False, False)
            self.assertIsNotNone(plan, phrase)
            self.assertTrue(plan["done"])
            self.assertEqual(plan["actions"][0]["act"], "open_app")
            self.assertEqual(plan["actions"][0]["app"], "https://search.bilibili.com/all?keyword=%E4%BD%95%E5%AD%90%E6%A1%A5")
        plan_multi = local_step("打开B站搜索何子桥并播放第一个", PAGE, False, False)
        self.assertIsNotNone(plan_multi)
        self.assertFalse(plan_multi["done"])
        self.assertEqual(plan_multi["actions"][0]["app"], "https://search.bilibili.com/all?keyword=%E4%BD%95%E5%AD%90%E6%A1%A5")
        plan_open = local_step("打开B站", PAGE, False, False)
        self.assertIsNotNone(plan_open)
        self.assertEqual(plan_open["actions"][0]["app"], "https://www.bilibili.com")

    def test_keypad_requires_ui_evidence_and_whole_expression(self):
        self.assertEqual(simple_expression("算一下307乘以108。"), ("307*108", "33156"))
        self.assertEqual(simple_expression("12除以4"), ("12/4", "3"))
        for text in ("1/0", "写入23+15到文件", "给我解释34乘以3", "25/2;exit"):
            self.assertFalse(simple_expression(text)[0])
        self.assertIsNone(local_step("307乘108", PAGE, False, False))
        for unclear in ("请计算26家37。", "307剩108。", "12除以0"):
            self.assertEqual(local_step(unclear, KEYS, False, False)["actions"], [])
        self.assertEqual(local_step("307乘108", KEYS, False, False)["actions"][0]["text"], "307*108")
        with self.assertRaises(Reobserve):
            bind_actions([{"act": "keypad", "text": "308*108"}], KEYS, False, keypad="307*108")

    @unittest.skipUnless(sys.platform == "win32", "Windows GUI")
    def test_key_sequence_and_stale_focus_no_real_input(self):
        from client import qwendive_app as app
        vk, mouse, text, hotkey, win = Mock(), Mock(), Mock(), Mock(), Mock()
        win.GetForegroundWindow.return_value = 99
        with patch.multiple(app, user32=win, is_failsafe_corner=lambda: False,
                            get_screen_size=lambda: (1920, 1080), get_window_context=lambda **kw: KEYS,
                            _send_vk=vk, _send_mouse=mouse, type_unicode_direct=text, press_hotkey=hotkey,
                            verify_uia_focus=Mock(side_effect=RuntimeError("stale"))):
            action = {"act": "keypad", "text": "307*108", "_foreground_id": "99"}
            self.assertTrue(app.execute_action_batch([action], threading.Event())["ok"])
            self.assertEqual([c.args[0] for c in vk.call_args_list if not c.kwargs.get("up")],
                             [27, 51, 48, 55, 106, 49, 48, 56, 13])
            action = {"act": "type", "text": "x", "_focus_id": "test", "clear": True, "click_first": False}
            self.assertTrue(app.execute_action_batch([action], threading.Event())["ok"])
            self.assertFalse(app.execute_action_batch([{"act": "click"}], threading.Event())["ok"])
        mouse.assert_not_called()
        text.assert_called_once()


class TurnTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, QWENDIVE_TEXT_ONLY_MODEL="0", NO_PROXY="*")
        self.env.start()
        self.addCleanup(self.env.stop)
        try:
            from server import gateway
        except ModuleNotFoundError as exc:
            if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                self.skipTest("Install requirements-server.txt for gateway tests")
            raise
        self.s = gateway.NativeSkydiveSession(AsyncMock(), None, None)
        async def frame(**kw):
            return "fixture", self.s.win_ctx
        self.s.request_fresh_frame = frame
        self.s.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": PAGE})
        self.s.speak = AsyncMock()
        self.planner = patch.object(gateway, "_plan_skydive_windows_batch", new_callable=AsyncMock)
        verifier = patch.object(gateway, "_verify_screen", new_callable=AsyncMock)
        self.verifier = verifier
        self.verify = verifier.start()
        self.verify.return_value = (True, "已看到结果")
        self.addCleanup(verifier.stop)
        self.plan = self.planner.start()
        self.addCleanup(self.planner.stop)
        self.plan.return_value = ({"addressed": True, "done": True, "actions": [], "speak": "已看到结果"}, 1, "plan")

    async def turn(self, text):
        await self.s.run_turn(0, text, force_addressed=True)

    async def test_open_and_search_uses_last_successful_window_not_parallel_chat(self):
        await self.turn("打开影像资料库")
        self.plan.assert_not_awaited()
        self.s.shared_ctx.record_assistant("Q2", "qa", "地理知识")
        await self.turn("然后搜索星云")
        batches = [c.args[0] for c in self.s.execute_batch_on_client.await_args_list]
        self.assertEqual([a["act"] for a in batches[0]], ["open_app"])
        self.assertEqual([a["act"] for a in batches[1]], ["click", "type"])
        self.assertEqual(batches[1][1]["text"], "星云")
        self.plan.assert_not_awaited()

    async def test_local_launch_not_found_falls_through_to_vlm_without_blocking(self):
        # First step: local app catalog misses "B站" -> falls through smoothly to VLM to open web URL, NEVER deadlocks!
        self.s.execute_batch_on_client.side_effect = [
            {"ok": False, "error": "未找到已安装的 B站", "launch_status": "not_found"},
            {"ok": True, "win_ctx": PAGE},
        ]
        self.plan.return_value = (
            {"addressed": True, "done": True, "speak": "已打开B站",
             "actions": [{"act": "open_app", "app": "https://www.bilibili.com"}]},
            10,
            "fast",
        )
        await self.turn("打开B站")
        self.assertEqual(self.s.execute_batch_on_client.await_count, 2)
        self.assertFalse(self.s.desktop.pending_failure())
        # Follow-up search immediately proceeds without any "未确认不能干下一步" refusal!
        self.s.execute_batch_on_client.side_effect = None
        self.s.execute_batch_on_client.return_value = {"ok": True, "win_ctx": PAGE}
        await self.turn("搜索何子桥")
        self.assertEqual(self.s.execute_batch_on_client.await_count, 3)
        self.assertEqual(self.s.execute_batch_on_client.await_args.args[0][1]["text"], "何子桥")

    async def test_compound_opens_then_keypad(self):
        self.s.execute_batch_on_client.return_value = {"ok": True, "win_ctx": KEYS}
        await self.turn("打开演示工具，然后算一下307乘108")
        self.assertEqual(["open_app", "keypad"], [c.args[0][0]["act"] for c in self.s.execute_batch_on_client.await_args_list])
        self.plan.assert_not_awaited()

    async def test_ambiguous_spoken_operator_never_sends_input(self):
        self.s.win_ctx = KEYS
        await self.turn("计算一下307剩108。")
        self.s.execute_batch_on_client.assert_not_awaited()
        self.plan.assert_not_awaited()
        self.assertIn("运算符", self.s.speak.await_args.args[1])

    async def test_visual_search_fallback_allowed_when_uia_empty(self):
        # Even if UIA is empty (e.g. Electron / Canvas / web page), VLM can freely act without being blocked!
        self.s.win_ctx = dict(PAGE, uia=[])
        self.s.desktop.remember("打开B站", PAGE)
        self.plan.return_value = (
            {"addressed": True, "done": True, "speak": "正在搜索何子桥",
             "actions": [{"act": "click", "x": 450, "y": 90}, {"act": "type", "text": "何子桥", "click_first": False, "press_enter": True}]},
            10,
            "fast",
        )
        await self.turn("搜索何子桥")
        self.s.execute_batch_on_client.assert_awaited_once()
        acts = self.s.execute_batch_on_client.await_args.args[0]
        self.assertEqual([a["act"] for a in acts], ["click", "type"])

    async def test_correction_during_final_action_is_not_lost(self):
        async def mid_flight(*args, **kwargs):
            self.s.live_steering.append("不对，换成资料库")
            return {"ok": False, "error": "已急停"}
        self.s.execute_batch_on_client.side_effect = mid_flight
        await self.turn("打开资料夹")
        self.assertEqual(["不对，换成资料库"], self.plan.await_args.kwargs["addressee_ctx"]["live_steering"])

    async def test_blind_readback_does_not_disclose_the_answer_or_execute(self):
        from server import gateway
        self.verifier.stop()
        response = Mock()
        with patch.object(gateway._http, "post", AsyncMock(return_value=response)) as post:
            for display, valid in (("33,156", True), ("33516", False), ("", False),
                                   ("3,3156", False), ("33156px", False)):
                response.json.return_value = {"choices": [{"message": {"content": json.dumps({"display_number": display})}}]}
                ok, _ = await gateway._verify_screen("fixture", "keypad", "33156")
                payload = post.await_args.kwargs["json"]
                self.assertNotIn("33156", str(payload))
                self.assertNotIn("actions", str(payload))
                self.assertEqual(ok, valid)

    async def test_strict_requires_approval_and_annotation_mode_never_launches(self):
        async def answer(event):
            if event["type"] == "approval_request":
                self.s.pending_approval_ok = False
                self.s.pending_approval_ev.set()
        self.s.safety_mode = "strict"
        self.s.send_json = AsyncMock(side_effect=answer)
        await self.turn("打开资料库")
        self.s.execute_batch_on_client.assert_not_awaited()
        self.s.annotate_only = True
        await self.turn("打开资料库")
        self.s.execute_batch_on_client.assert_not_awaited()
