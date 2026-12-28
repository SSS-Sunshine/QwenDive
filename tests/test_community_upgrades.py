"""Unit tests for v0.3.0 community feedback upgrades:
  1. Cloud API / Alibaba Cloud Bailian (DashScope) adapter & HTTP 400 fallback
  2. BBox-adaptive hand-drawn circles (small buttons to large faces/charts)
  3. Clean typing visuals (no stray red circle before typing or at default center)
  4. Post-action visual self-verification + bounded auto-correction loop
  5. UIA unique-name coordinate snapping & bbox inheritance
"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

from server import desktop_policy, llm_backend


class CloudApiBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        llm_backend.reset_capabilities()

    def tearDown(self) -> None:
        llm_backend.reset_capabilities()

    def test_auto_detects_vllm_dashscope_and_openai_styles(self) -> None:
        self.assertEqual(llm_backend.detect_api_style("http://127.0.0.1:8145/v1", "auto"), "vllm")
        self.assertEqual(llm_backend.detect_api_style("http://192.168.1.20:8145/v1", "auto"), "vllm")
        self.assertEqual(
            llm_backend.detect_api_style("https://dashscope.aliyuncs.com/compatible-mode/v1", "auto"),
            "dashscope",
        )
        self.assertEqual(llm_backend.detect_api_style("https://api.openai.com/v1", "auto"), "openai")

    def test_dashscope_payload_uses_top_level_enable_thinking_and_bearer_auth(self) -> None:
        url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        payload = llm_backend.build_chat_payload(
            url,
            "qwen3.8-flash",
            [{"role": "user", "content": "hi"}],
            schema_name="step",
            schema={"type": "object"},
            api_style="auto",
        )
        self.assertIs(payload.get("enable_thinking"), False)
        self.assertNotIn("chat_template_kwargs", payload)
        self.assertNotIn("reasoning_effort", payload)
        self.assertEqual(payload["response_format"]["type"], "json_schema")

        with patch.dict(os.environ, {"QWENDIVE_API_KEY": "sk-test-123"}, clear=False):
            self.assertEqual(llm_backend.build_auth_headers(), {"Authorization": "Bearer sk-test-123"})

    def test_bad_request_auto_downgrades_schema_and_thinking(self) -> None:
        url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        p1 = llm_backend.build_chat_payload(
            url, "qwen3.8-flash", [{"role": "user", "content": "hi"}],
            schema_name="step", schema={"type": "object"}, api_style="auto",
        )
        self.assertTrue(llm_backend.downgrade_on_bad_request(url, p1, "response_format json_schema unsupported"))
        p2 = llm_backend.build_chat_payload(
            url, "qwen3.8-flash", [{"role": "user", "content": "hi"}],
            schema_name="step", schema={"type": "object"}, api_style="auto",
        )
        self.assertEqual(p2["response_format"], {"type": "json_object"})
        self.assertTrue(llm_backend.downgrade_on_bad_request(url, p2, "json_object invalid"))
        p3 = llm_backend.build_chat_payload(
            url, "qwen3.8-flash", [{"role": "user", "content": "hi"}],
            schema_name="step", schema={"type": "object"}, api_style="auto",
        )
        self.assertNotIn("response_format", p3)


class UiaSnapAndBboxPolicyTests(unittest.TestCase):
    def test_unique_name_snaps_nearby_click_and_rejects_ambiguous_names(self) -> None:
        ctx = {
            "uia": [
                {"id": "u111", "t": "Btn", "n": "提交申请", "x": 505, "y": 402, "bbox": [460, 385, 550, 420]},
                {"id": "u222", "t": "Btn", "n": "删除", "x": 200, "y": 300, "bbox": [180, 290, 220, 310]},
                {"id": "u333", "t": "Btn", "n": "删除", "x": 200, "y": 400, "bbox": [180, 390, 220, 410]},
            ]
        }
        # Nearby unique name snaps to exact UIA center + target_id
        snapped = desktop_policy.bind_actions(
            [{"act": "click", "label": "提交申请", "x": 540, "y": 430}], ctx, False
        )
        self.assertEqual(snapped[0]["x"], 505)
        self.assertEqual(snapped[0]["y"], 402)
        self.assertEqual(snapped[0]["target_id"], "u111")

        # Ambiguous duplicate name ("删除") does NOT snap
        ambig = desktop_policy.bind_actions(
            [{"act": "click", "label": "删除", "x": 215, "y": 305}], ctx, False
        )
        self.assertEqual((ambig[0]["x"], ambig[0]["y"]), (215, 305))
        self.assertNotIn("target_id", ambig[0])

        # Annotate targeting unique UIA control inherits its exact bbox
        ann = desktop_policy.bind_actions(
            [{"act": "annotate", "label": "提交申请", "x": 510, "y": 405}], ctx, False
        )
        self.assertEqual(ann[0]["bbox"], [460, 385, 550, 420])


class GatewayVisualAndSelfVerifyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.env = patch.dict(os.environ, QWENDIVE_TEXT_ONLY_MODEL="0", QWENDIVE_SELF_VERIFY="1", NO_PROXY="*")
        self.env.start()
        self.addCleanup(self.env.stop)
        try:
            from server import gateway
            self.gateway = gateway
        except ModuleNotFoundError as exc:
            if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                self.skipTest("Install requirements-server.txt for gateway tests")
            raise
        self.ws = AsyncMock()
        self.s = self.gateway.NativeSkydiveSession(self.ws, None, None)
        self.s.win_ctx = {"screen_w": 1920, "screen_h": 1080, "foreground_title": "msedge.exe | Test", "uia": []}
        self.s.request_fresh_frame = AsyncMock(return_value=("frame_b64", self.s.win_ctx))
        self.s.execute_batch_on_client = AsyncMock(return_value={"ok": True, "win_ctx": self.s.win_ctx})
        self.s.speak = AsyncMock()

    async def test_typing_does_not_draw_stray_circle_and_annotate_forwards_bbox(self) -> None:
        # 1) Typing with stray annotate must NOT emit a circle annotation
        plan_type = {
            "addressed": True, "done": True, "sensitive": False, "speak": "已输入",
            "actions": [
                {"act": "annotate", "x": 500, "y": 500, "label": "输入框"},
                {"act": "type", "text": "你好世界", "click_first": False},
            ],
        }
        with patch.object(self.gateway, "_plan_skydive_windows_batch", AsyncMock(return_value=(plan_type, 10.0, "fast"))), \
             patch.object(self.gateway, "_verify_screen", AsyncMock(return_value=(True, "已看到输入内容"))):
            self.s.turn_id = 1
            await self.s.run_turn(1, "在屏幕里打字你好世界", force_addressed=True)

        sent = [c.args[0] for c in self.ws.send_json.await_args_list]
        ann_msgs = [m for m in sent if m.get("type") == "annotate"]
        self.assertEqual(ann_msgs, [], f"Typing should not emit stray circle/center annotate: {ann_msgs}")

        # 2) Explicit circle request with large bbox forwards bbox & derived center
        self.ws.send_json.reset_mock()
        plan_circle = {
            "addressed": True, "done": True, "sensitive": False, "speak": "已圈出人脸",
            "actions": [{"act": "annotate", "x1": 220, "y1": 140, "x2": 620, "y2": 660, "label": "人脸"}],
        }
        with patch.object(self.gateway, "_plan_skydive_windows_batch", AsyncMock(return_value=(plan_circle, 10.0, "fast"))):
            self.s.turn_id = 2
            await self.s.run_turn(2, "帮我圈出这张人脸", force_addressed=True)

        sent2 = [c.args[0] for c in self.ws.send_json.await_args_list]
        circles = [m for m in sent2 if m.get("type") == "annotate" and m.get("kind") == "circle"]
        self.assertEqual(len(circles), 1)
        self.assertEqual(circles[0]["bbox"], [220, 140, 620, 660])
        self.assertEqual((circles[0]["x"], circles[0]["y"]), (420, 400))

    async def test_post_action_self_verify_auto_corrects_misclick_once(self) -> None:
        step1_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已点击提交",
             "actions": [{"act": "click", "x": 400, "y": 400, "label": "提交"}]},
            12.0, "fast",
        )
        step2_plan = (
            {"addressed": True, "done": True, "sensitive": False, "speak": "已修正点击提交",
             "actions": [{"act": "click", "x": 520, "y": 410, "label": "提交"}]},
            15.0, "plan",
        )
        planner = AsyncMock(side_effect=[step1_plan, step2_plan])
        verifier = AsyncMock(side_effect=[
            (False, "提交按钮未触发，页面无变化"),
            (True, "页面已显示提交成功"),
        ])
        with patch.object(self.gateway, "_plan_skydive_windows_batch", planner), \
             patch.object(self.gateway, "_verify_screen", verifier):
            self.s.turn_id = 1
            await self.s.run_turn(1, "帮我点击提交按钮", force_addressed=True)

        self.assertEqual(self.s.execute_batch_on_client.await_count, 2)
        self.assertEqual(verifier.await_count, 2)
        # Step 2 received SELF_VERIFY_FAILED hint so model knew why to adjust coordinates
        step2_hint = planner.await_args_list[1].kwargs["addressee_ctx"]["stuck_hint"]
        self.assertIn("SELF_VERIFY_FAILED", step2_hint)
        self.assertIn("提交按钮未触发", step2_hint)
        self.s.speak.assert_awaited_once_with(1, "已修正点击提交")

    async def test_windows_qa_lane_uses_annotate_prompt_for_circle_requests(self) -> None:
        self.s.annotate_only = True
        with patch.object(self.gateway, "_plan_skydive_windows_batch", AsyncMock(return_value=({"addressed": True, "done": True, "actions": []}, 5.0, "fast"))) as mock_plan:
            await self.s.plan_batch(
                qa_lane_mode=True,
                user_text="帮我圈出这张人脸",
                win_ctx={"platform": "Windows"},
                frame_b64="f",
                history=[],
                annotate_only=True,
                addressee_ctx={},
            )
            self.assertEqual(mock_plan.await_args.kwargs["system_prompt"], self.gateway.SKYDIVE_SYSTEM_ANNOTATE)


@unittest.skipUnless(sys.platform == "win32", "Windows Qt overlay render test")
class OverlayBboxRenderTests(unittest.TestCase):
    def test_overlay_renders_small_and_large_bbox_circles_cleanly(self) -> None:
        from PyQt5 import QtGui, QtWidgets
        from client import qwendive_app as app_mod

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        overlay = app_mod.QwenDiveOverlay()
        overlay.resize(1920, 1080)
        overlay.add_annotation(0, 0, "大目标人脸", "circle", 5000, bbox=[200, 100, 620, 680])
        overlay.add_callout(0, 0, "说明", "这是一个自适应大小红圈测试", True, 5000, "Q1", False, bbox=[700, 200, 920, 500])
        # Verify normalized center & bbox stored accurately
        self.assertEqual(overlay._items[-1]["bbox"], (0.2, 0.1, 0.62, 0.68))
        self.assertAlmostEqual(overlay._items[-1]["x"], 0.41, places=2)
        self.assertAlmostEqual(overlay._items[-1]["y"], 0.39, places=2)
        # Render into an offscreen pixmap to guarantee paintEvent has 0 runtime errors
        pix = QtGui.QPixmap(1920, 1080)
        pix.fill(QtGui.QColor(0, 0, 0, 0))
        overlay.render(pix)
        overlay.close()
        qapp.processEvents()
