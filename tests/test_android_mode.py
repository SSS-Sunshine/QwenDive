"""Tests for GLM-Phone No-Root Android support in QwenDive-Gateway v5.6.5."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from server import gateway
from server.android_skills import (
    SKYDIVE_ANDROID_SYSTEM_ANNOTATE,
    SKYDIVE_ANDROID_SYSTEM_CONTROL,
    build_android_skill_hint,
)
from server.approval import voice_takeover_decision
from server.desktop_policy import bind_actions


class AndroidGatewayProtocolTests(unittest.TestCase):
    def test_android_actions_in_schema_and_normalization(self) -> None:
        for act in ("swipe", "long_press", "phone_op", "take_over"):
            self.assertIn(act, gateway.ACTION_TYPES)

        norm = gateway._normalize_actions([
            {"act": "swipe", "x1": 500, "y1": 800, "x2": 500, "y2": 220, "duration_ms": 350},
            {"act": "phone_op", "op": "back"},
            {"act": "take_over", "label": "请手动输入短信验证码"},
        ])
        self.assertEqual(norm[0]["x"], 500)
        self.assertEqual(norm[0]["y"], 800)
        self.assertEqual(norm[1]["op"], "back")
        self.assertEqual(norm[2]["act"], "take_over")

    def test_android_skill_hint_and_uia_target_binding(self) -> None:
        ctx = {
            "client_os": "android",
            "screen_w": 1080,
            "screen_h": 2400,
            "foreground_app": "com.demo.reader",
            "foreground_title": "DemoReader",
            "installed_apps": ["Settings", "Camera", "Notes"],
            "uia": [
                {"id": "u1", "t": "Button", "n": "Search", "x": 880, "y": 95, "bbox": [820, 60, 940, 130]},
            ],
        }
        hint = build_android_skill_hint(ctx, "打开搜索")
        self.assertIn("orientation=portrait", hint)
        self.assertIn("INSTALLED_APPS", hint)
        self.assertIn("Notes", hint)

        bound = bind_actions([{"act": "click", "target_id": "1", "label": "Search"}], ctx, scoped=False)
        self.assertEqual(bound[0]["x"], 880)
        self.assertEqual(bound[0]["y"], 95)
        self.assertEqual(bound[0]["target_id"], "u1")

    def test_voice_takeover_decision_bilingual(self) -> None:
        self.assertIs(voice_takeover_decision("好了"), True)
        self.assertIs(voice_takeover_decision("继续执行"), True)
        self.assertIs(voice_takeover_decision("Resume!"), True)
        self.assertIs(voice_takeover_decision("done"), True)
        self.assertIs(voice_takeover_decision("取消"), False)
        self.assertIs(voice_takeover_decision("停一下"), False)
        self.assertIsNone(voice_takeover_decision("这是什么界面"))


class AndroidTakeOverWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_android_prompt_selection_and_take_over_resume_loop(self) -> None:
        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.client_platform = "android"
        sess.win_ctx = {
            "client_os": "android",
            "screen_w": 1080,
            "screen_h": 2400,
            "foreground_app": "com.demo.shop",
            "foreground_title": "DemoShop",
            "uia": [],
        }
        sess.latest_frame_b64 = "ZmFrZQ=="
        sess.canvas_ts = 1e12

        sent_payloads: list[dict] = []

        async def capture_send(payload: dict) -> None:
            sent_payloads.append(payload)
            if payload.get("type") == "take_over_request":
                # Simulate user completing manual login/payment and saying "好了" to resume
                async def _resume_soon():
                    await asyncio.sleep(0.05)
                    await sess.dispatch_utterance("好了", force_direct=True)
                asyncio.create_task(_resume_soon())

        sess.send_json = capture_send  # type: ignore[method-assign]
        sess.request_fresh_frame = AsyncMock(return_value=("ZmFrZTI=", sess.win_ctx))  # type: ignore[method-assign]

        step_calls = 0

        async def fake_plan_batch(**kwargs):
            nonlocal step_calls
            step_calls += 1
            if step_calls == 1:
                return (
                    {
                        "addressed": True,
                        "done": False,
                        "sensitive": False,
                        "speak": "请手动完成验证",
                        "actions": [{"act": "take_over", "label": "请手动输入验证码，完成后点继续"}],
                    },
                    12.0,
                    "plan",
                )
            return (
                {
                    "addressed": True,
                    "done": True,
                    "sensitive": False,
                    "speak": "已完成后续操作",
                    "explanation": "已完成",
                    "actions": [],
                },
                10.0,
                "fast",
            )

        sess.plan_batch = fake_plan_batch  # type: ignore[method-assign]

        await sess.run_turn(turn_id=0, user_text="帮我登录并继续", force_addressed=True)

        types = [p.get("type") for p in sent_payloads]
        self.assertIn("take_over_request", types)
        self.assertIn("take_over_closed", types)
        self.assertEqual(step_calls, 2)

    async def test_android_client_selects_android_system_prompt(self) -> None:
        captured_prompts: list[str] = []

        class _FakeStreamCtx:
            def __init__(self, payload: dict):
                msgs = payload.get("messages") or []
                if msgs:
                    captured_prompts.append(str(msgs[0].get("content", "")))
                self.status_code = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def raise_for_status(self):
                return None

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"{\\"addressed\\":true,\\"done\\":true,\\"sensitive\\":false,\\"speak\\":\\"ok\\",\\"actions\\":[]}"}}]}'
                yield "data: [DONE]"

        def fake_stream(method, url, **kwargs):
            return _FakeStreamCtx(kwargs.get("json") or {})

        with patch.object(gateway._http, "stream", side_effect=fake_stream):
            plan, _ms, _track = await gateway._plan_skydive_windows_batch(
                frame_b64="",
                user_text="打开相机",
                history=[],
                win_ctx={"client_os": "android", "screen_w": 1080, "screen_h": 2400, "foreground_title": "Home"},
                annotate_only=False,
                addressee_ctx={"force_addressed": True},
            )
            self.assertIsNotNone(plan)
            self.assertEqual(captured_prompts[0], SKYDIVE_ANDROID_SYSTEM_CONTROL)

            plan2, _ms2, _track2 = await gateway._plan_skydive_windows_batch(
                frame_b64="",
                user_text="圈出按钮",
                history=[],
                win_ctx={"client_os": "android", "screen_w": 1080, "screen_h": 2400, "foreground_title": "Home"},
                annotate_only=True,
                addressee_ctx={"force_addressed": True},
            )
            self.assertIsNotNone(plan2)
            self.assertEqual(captured_prompts[1], SKYDIVE_ANDROID_SYSTEM_ANNOTATE)


if __name__ == "__main__":
    unittest.main()
