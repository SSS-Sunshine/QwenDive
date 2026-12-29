"""The optional gateway that runs the model on the Mac. Nothing here loads a model."""
import asyncio
import base64
import io
import os
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch


@unittest.skipUnless(sys.platform == "darwin", "macOS local gateway")
class LocalSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
                from macos.qt.local import LocalSession
        except ImportError as exc:
            raise unittest.SkipTest(f"Missing gateway dependencies: {exc}")
        self.ws = AsyncMock()
        self.session = LocalSession(self.ws, None, None, model=AsyncMock())

    async def plan(self, text, annotate_only=False, step=1, ctx=None, **plan):
        from macos.qt import local
        self.session.model = Mock(startup=Mock(), ready=AsyncMock(return_value=False))
        self.session.annotate_only = annotate_only
        reply = AsyncMock(return_value=(dict(plan, addressed=True), 1., "fast"))
        with patch.object(local.gateway, "_plan_skydive_windows_batch", reply):
            result, _, _ = await self.session.plan_batch(
                user_text=text, win_ctx=ctx or {}, frame_b64="", qa_lane_mode=annotate_only,
                addressee_ctx=dict(step=step, user_drew_ink=False))
        return result

    async def test_guide_mode_never_claims_or_retries_an_action(self):
        opened = dict(act="callout", title="计算器已打开", x=5, y=5)
        plan = await self.plan("打开计算器", True, done=False, next_step="等待", plan=["a", "b"], speak="",
                               actions=[dict(act="open_app", app="计算器"), opened])
        self.assertEqual((plan["actions"], plan["done"], plan["next_step"], plan["plan"]), ([], True, "", []))
        self.assertIn("不会动手", plan["speak"])
        for text in ("帮我把计算器打开", "千跃，打开计算器"):
            plan = await self.plan(text, True, done=True, speak="计算器已经打开了", actions=[opened])
            self.assertEqual(plan["actions"], [])
            self.assertIn("不会动手", plan["speak"])
        plan = await self.plan("点击右上角", True, done=True, speak="已点击", actions=[dict(act="click", x=900, y=80)])
        self.assertEqual(plan["actions"], [dict(act="annotate", x=900, y=80)])
        for text, title in (("讲解一下", "讲解"), ("点击哪里能看历史记录", "点这个时钟图标")):
            card = dict(act="callout", title=title, text="说明", x=900, y=80)
            plan = await self.plan(text, True, done=True, speak="在右上角", actions=[card])
            self.assertEqual((plan["actions"], plan["speak"]), ([card], "在右上角"))

    async def test_nothing_is_circled_at_the_default_centre(self):
        plan = await self.plan("圈出5", True, done=True, speak="", actions=[
            dict(act="annotate", label="5"), dict(act="callout", title="说明", text="说明")])
        self.assertEqual(plan["actions"], [dict(act="callout", title="说明", text="说明", circle=False)])

    async def test_named_control_overrides_miscopied_position(self):
        ctx = dict(uia_complete=True, uia=[
            dict(n="1", x=404, y=589), dict(n="2", x=430, y=589), dict(n="", x=9, y=9),
            dict(n="关闭", x=10, y=10), dict(n="关闭", x=90, y=10), dict(n="删除", x=500, y=100)])
        # The far 删除 is more likely another, unlisted control than a small copying mistake.
        clicks = [dict(act="click", label=label, x=450, y=550) for label in ("1", "关闭", "", "没有", "删除")]
        plan = await self.plan("点击1", ctx=ctx, done=True, actions=clicks)
        self.assertEqual([(a["x"], a["y"]) for a in plan["actions"]], [(404, 589)] + [(450, 550)]*4)
        plan = await self.plan("点击1", ctx=dict(ctx, uia_complete=False), done=True, actions=clicks[:1])
        self.assertEqual(plan["actions"], clicks[:1])

    async def test_success_is_not_claimed_without_input(self):
        focus = [dict(act="focus_window", app="Calculator"), dict(act="wait", ms=500)]
        ask = "点击计算器中的5"
        plan = await self.plan(ask, done=True, speak="正在点击", actions=[*focus, dict(act="callout", title="5")])
        self.assertEqual((plan["done"], plan["next_step"]), (False, ask))
        plan = await self.plan(ask, step=2, done=True, speak="已点击", actions=focus)
        self.assertEqual((plan["actions"], plan["done"]), ([], True))
        self.assertIn("没有执行", plan["speak"])
        # A later step may finish quietly once real input was sent.
        click = dict(act="click", label="5", x=1, y=1)
        for ok, speak in ((False, plan["speak"]), (True, "已点击")):
            with patch("server.gateway.NativeSkydiveSession.execute_batch_on_client", AsyncMock(return_value=dict(ok=ok))):
                await self.session.execute_batch_on_client([click])
            self.assertEqual((await self.plan(ask, step=2, done=True, speak="已点击", actions=[]))["speak"], speak)
        self.session.acted = False
        self.assertEqual((await self.plan("切换到计算器", done=True, speak="好的", actions=focus))["speak"], "好的")
        self.assertEqual((await self.plan("怎么输入表情", done=True, speak="按地球键", actions=[]))["speak"], "按地球键")

    async def test_schema_requires_a_position_for_clicks(self):
        from macos.qt.local import gateway, strict_schema
        pointer, others = strict_schema()["properties"]["actions"]["items"]["anyOf"]
        self.assertEqual(pointer["required"], ["act", "label", "x", "y"])
        self.assertEqual(sorted(pointer["properties"]["act"]["enum"] + others["properties"]["act"]["enum"]),
                         sorted(gateway.ACTION_TYPES))

    async def test_window_switch_is_followed_by_a_fresh_look(self):
        from server.desktop_policy import bind_actions
        focus, click = dict(act="focus_window", app="Calculator"), dict(act="click", label="5", x=300, y=300)
        old = dict(foreground_process="Mail", uia_complete=True, uia=[dict(n="5", x=310, y=310)])
        plan = await self.plan("点击计算器中的5", ctx=old, done=True, sensitive=True, actions=[focus, click])
        self.assertEqual(bind_actions(plan["actions"], old, False), [focus])
        # Repeating the switch must not postpone the click again, and the click still needs approval.
        now = dict(foreground_names=["计算器", "Calculator"], uia_complete=True, uia=[dict(n="5", x=350, y=350)])
        plan = await self.plan("点击计算器中的5", step=2, ctx=now, done=True, sensitive=False, actions=[focus, click])
        self.assertEqual([(a["act"], a["x"]) for a in plan["actions"]], [("click", 350)])
        self.assertTrue(plan["done"] and plan["sensitive"])
        with patch("server.gateway.NativeSkydiveSession.run_turn", AsyncMock()):
            await self.session.run_turn(2, "点击5")  # A new request starts clean.
        plan = await self.plan("点击5", ctx=now, done=True, sensitive=False, actions=[click])
        self.assertFalse(plan["sensitive"])

    async def test_positions_from_a_window_no_longer_in_front_are_replanned(self):
        from macos.qt import local
        session = self.session
        session.model = Mock(startup=Mock(), ready=AsyncMock(return_value=False))
        seen = dict(foreground_id="1")
        session.win_ctx = dict(foreground_id="1")

        async def reply(**kw):
            if len(calls := planner.await_args_list) == 1:
                session.win_ctx = dict(foreground_id="2")  # The user switched windows while the model was busy.
            return dict(addressed=True, done=True, sensitive=len(calls) == 1,
                        actions=[dict(act="click", label="", x=len(calls), y=1)]), 1., "fast"

        planner = AsyncMock(side_effect=reply)
        session.request_fresh_frame = AsyncMock(side_effect=lambda **_: ("new", session.win_ctx))
        with patch.object(local.gateway, "_plan_skydive_windows_batch", planner):
            args = dict(user_text="点击保存", win_ctx=seen, frame_b64="old", addressee_ctx=dict(step=1))
            plan, _, _ = await session.plan_batch(**args)
            self.assertEqual([c.kwargs["frame_b64"] for c in planner.await_args_list], ["old", "new"])
            self.assertEqual((plan["actions"][0]["x"], seen["foreground_id"]), (2, "2"))
            # Flagged before the switch, so still sensitive after it.
            self.assertTrue(plan["sensitive"])
            # Give up on a window that keeps changing, and on one the user drew on.
            session.request_fresh_frame.side_effect = lambda **_: ("new", dict(foreground_id="3"))
            for ink, calls in ((False, 3), (True, 1)):
                planner.reset_mock()
                await session.plan_batch(**dict(args, win_ctx=dict(foreground_id="3"),
                                                addressee_ctx=dict(step=1, user_drew_ink=ink)))
                self.assertEqual(planner.await_count, calls)

    async def test_a_search_planned_for_one_window_never_reaches_another(self):
        from macos.qt import local
        session = self.session
        session.turn_id = 1
        field = dict(id="11_1", n="搜索", t="Input", x=5, y=5)
        first = dict(platform="macOS", foreground_id="11", uia=[field])
        session.win_ctx = first
        session.model = Mock(startup=Mock(), ready=AsyncMock(return_value=True))
        session.request_fresh_frame = AsyncMock(side_effect=[
            ("a", first), *[("b", dict(platform="macOS", foreground_id="22", uia=[]))] * 9])
        nothing = dict(addressed=True, done=True, speak="没有找到搜索框", actions=[])
        with patch.object(local.gateway, "_plan_skydive_windows_batch", AsyncMock(return_value=(nothing, 1., "fast"))), \
                patch.object(local.gateway.NativeSkydiveSession, "execute_batch_on_client", AsyncMock()) as execute:
            await session.run_turn(1, "在当前页面搜索苹果")
        execute.assert_not_called()

    async def test_guide_mode_draws_circles_and_never_sends_input(self):
        from macos.qt import local
        session = self.session
        session.annotate_only = True
        session.latest_frame_b64 = "frame"
        session.win_ctx = dict(platform="macOS")
        session.model = Mock(startup=Mock(), ready=AsyncMock(return_value=False))

        async def reply(**kw):
            self.assertIn("ANNOTATE ONLY", kw["system_prompt"])
            session.annotate_only = False  # The box is cleared while the model is still thinking.
            return dict(addressed=True, done=True, actions=[dict(act="click", label="保存", x=3, y=4)]), 1., "fast"

        with patch.object(local.gateway, "_plan_skydive_windows_batch", reply):
            await session.dispatch_utterance("点击保存", force_direct=True)
            await asyncio.gather(*(lane.task for lane in session.lanes.active_lanes()))
        sent = [call.args[0] for call in self.ws.send_json.await_args_list]
        self.assertEqual([(m["x"], m["y"]) for m in sent if m["type"] == "annotate"], [(3, 4)])
        self.assertIn("不会动手", [m["text"] for m in sent if m["type"] == "speak_text"][0])
        self.assertNotIn("exec_batch", [m["type"] for m in sent])

    async def test_closing_restores_the_shared_gateway(self):
        from macos.qt import local
        gateway = local.gateway
        before, urls = dict(vars(gateway)), list(gateway.SYSTEM2_VLLM_URLS)
        for _ in range(2):  # A second gateway must also start in the same process.
            running = local.LocalGateway()
            running.start()
            try:
                self.assertEqual(gateway.LAPTOP_AGENT_TOKEN, running.token)
                self.assertEqual(gateway.SYSTEM2_VLLM_URLS, ["http://127.0.0.1:0/v1"])
                # What LocalModel does once the model has an address.
                gateway.SYSTEM2_VLLM_URL = gateway.SYSTEM2_VLLM_URLS[0] = "http://127.0.0.1:1/v1"
                gateway.SYSTEM2_MODEL = "Qwen4-local"
            finally:
                running.close()
            changed = [name for name, value in vars(gateway).items() if before.get(name) is not value]
            self.assertEqual((changed, gateway.SYSTEM2_VLLM_URLS), ([], urls))
            self.assertFalse(gateway._http.is_closed)
            self.assertFalse(hasattr(gateway.app.state, "session_factory"))


@unittest.skipUnless(sys.platform == "darwin", "macOS local gateway")
class LocalOpenAIBackendTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
                from macos.qt import local
                from macos.runtime import LocalModel
                from server import gateway
        except ImportError as exc:
            raise unittest.SkipTest(f"Missing gateway dependencies: {exc}")
        self.local = local
        self.LocalModel = LocalModel
        self.gateway = gateway
        self._saved = {
            "SYSTEM2_VLLM_URL": gateway.SYSTEM2_VLLM_URL,
            "SYSTEM2_VLLM_URLS": list(gateway.SYSTEM2_VLLM_URLS),
            "_vllm_pool": gateway._vllm_pool,
            "SYSTEM2_MODEL": gateway.SYSTEM2_MODEL,
            "_http": gateway._http,
        }
        gateway._http = AsyncMock(aclose=AsyncMock())

    async def asyncTearDown(self):
        for name, value in self._saved.items():
            setattr(self.gateway, name, value)

    async def test_external_openai_connects_and_selects_model(self):
        model = self.LocalModel()
        mock_resp = Mock()
        mock_resp.json.return_value = {"data": [{"id": "qwen4-35b-a3b"}, {"id": "qwen4-35b-a3b:fast"}]}
        mock_resp.raise_for_status = Mock()
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.aclose = AsyncMock()
        env = {
            "QWENDIVE_LOCAL_OPENAI_URL": "http://127.0.0.1:8000/v1",
            "QWENDIVE_LOCAL_OPENAI_MODEL": "qwen4-35b-a3b:fast",
            "QWENDIVE_LOCAL_OPENAI_KEY": "secret",
        }
        with patch.dict(os.environ, env, clear=False), \
                patch("macos.runtime.httpx.AsyncClient", return_value=mock_client) as client_cls:
            self.assertTrue(await model.ready())
            self.assertFalse(await model.ready())
            self.assertEqual(self.gateway.SYSTEM2_MODEL, "qwen4-35b-a3b:fast")
            self.assertEqual(self.gateway.SYSTEM2_VLLM_URL, "http://127.0.0.1:8000/v1")
            self.assertIsNone(model.process)
            mock_client.get.assert_called_once_with("http://127.0.0.1:8000/v1/models", timeout=5)
            self.assertEqual(client_cls.call_args.kwargs["headers"]["Authorization"], "Bearer secret")
        await model.close()
        self.assertIsNone(model.external_base)

    async def test_external_openai_defaults_to_first_model_when_unset(self):
        model = self.LocalModel()
        mock_resp = Mock()
        mock_resp.json.return_value = {"data": [{"id": "qwen4-35b-a3b"}, {"id": "qwen4-35b-a3b:fast"}]}
        mock_resp.raise_for_status = Mock()
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_client.aclose = AsyncMock()
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_OPENAI_URL": "http://127.0.0.1:8000/v1"}, clear=True), \
                patch("macos.runtime.httpx.AsyncClient", return_value=mock_client) as client_cls:
            await model.ready()
            self.assertEqual(self.gateway.SYSTEM2_MODEL, "qwen4-35b-a3b")
            self.assertEqual(client_cls.call_args.kwargs["headers"], {})
        await model.close()

    async def test_external_openai_rejects_bad_scheme_and_missing_model(self):
        model = self.LocalModel()
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_OPENAI_URL": "ftp://127.0.0.1:8000/v1"}, clear=True):
            with self.assertRaises(RuntimeError):
                await model.ready()

        mock_resp = Mock()
        mock_resp.json.return_value = {"data": [{"id": "qwen4-35b-a3b"}]}
        mock_resp.raise_for_status = Mock()
        mock_client = AsyncMock(get=AsyncMock(return_value=mock_resp), aclose=AsyncMock())
        env = {
            "QWENDIVE_LOCAL_OPENAI_URL": "http://127.0.0.1:8000/v1",
            "QWENDIVE_LOCAL_OPENAI_MODEL": "nonexistent-model",
        }
        with patch.dict(os.environ, env, clear=True), \
                patch("macos.runtime.httpx.AsyncClient", return_value=mock_client):
            with self.assertRaises(RuntimeError):
                await model.ready()

    async def test_local_image_max_side_defaults_and_downscales_jpeg(self):
        from PIL import Image
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.local._local_image_max_side(), 0)
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_OPENAI_URL": "http://127.0.0.1:8000/v1"}, clear=True):
            self.assertEqual(self.local._local_image_max_side(), 1280)
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_IMAGE_MAX_SIDE": "1024"}, clear=True):
            self.assertEqual(self.local._local_image_max_side(), 1024)
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_IMAGE_MAX_SIDE": "0"}, clear=True):
            self.assertEqual(self.local._local_image_max_side(), 0)
        with patch.dict(os.environ, {"QWENDIVE_LOCAL_IMAGE_MAX_SIDE": "abc"}, clear=True):
            self.assertEqual(self.local._local_image_max_side(), 0)

        def make_jpg(w: int, h: int) -> str:
            buf = io.BytesIO()
            Image.new("RGB", (w, h), color=(120, 140, 160)).save(buf, format="JPEG", quality=85)
            return base64.b64encode(buf.getvalue()).decode("ascii")

        big = make_jpg(1920, 1080)
        scaled = self.local._downscale_frame_b64(big, 1280)
        with Image.open(io.BytesIO(base64.b64decode(scaled))) as out_img:
            self.assertEqual(out_img.size, (1280, 720))

        small = make_jpg(640, 360)
        self.assertEqual(self.local._downscale_frame_b64(small, 1280), small)

    async def test_single_gpu_lock_serializes_concurrent_plan_batch(self):
        session = self.local.LocalSession(AsyncMock(), None, None, model=Mock(startup=Mock(), ready=AsyncMock(return_value=False)))
        active = 0
        max_active = 0

        async def slow_planner(**kw):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.03)
            active -= 1
            return dict(addressed=True, done=True, speak="好的", actions=[]), 30.0, "fast"

        with patch.object(self.gateway, "_plan_skydive_windows_batch", slow_planner):
            await asyncio.gather(
                session.plan_batch(
                    user_text="看屏幕", win_ctx={}, frame_b64="", qa_lane_mode=True,
                    addressee_ctx=dict(step=1, user_drew_ink=False),
                ),
                session.plan_batch(
                    user_text="点一下", win_ctx={}, frame_b64="", qa_lane_mode=False,
                    addressee_ctx=dict(step=1, user_drew_ink=False),
                ),
            )
        self.assertEqual(max_active, 1)


@unittest.skipUnless(sys.platform == "darwin", "macOS local gateway")
class MacAccuracyAndEncoderTests(unittest.IsolatedAsyncioTestCase):
    async def test_encoder_handles_16_10_and_dynamic_resolutions(self):
        from PIL import Image
        with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
            from client.mac_desktop import Encoder
            from server.gateway import H264LiveDecoder

        enc = Encoder()
        dec = H264LiveDecoder()

        img_16_10 = Image.new("RGB", (1670, 1080), color=(128, 64, 200))
        pkt = enc.encode(img_16_10)
        self.assertTrue(pkt.startswith(b"\x05\x00\x00\x00\x01\x09"))
        decoded = dec.feed(pkt[1:])
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded.size, (1670, 1080))
        self.assertEqual(dec.decode_errors, 0)

        img_1080p = Image.new("RGB", (1920, 1080), color=(30, 60, 90))
        pkt2 = enc.encode(img_1080p)
        self.assertEqual(enc.size, (1920, 1080))
        self.assertTrue(pkt2.startswith(b"\x05\x00\x00\x00\x01\x09"))

    def test_snap_allows_nearby_multi_char_match_when_tree_truncated(self):
        with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
            from macos.qt.local import snap

        win_ctx = {
            "uia_complete": False,
            "uia": [
                {"n": "Settings", "x": 40, "y": 975},
                {"n": "1", "x": 404, "y": 589},
            ],
        }
        near = snap({"act": "click", "label": "settings", "x": 80, "y": 940}, win_ctx)
        self.assertEqual((near["x"], near["y"]), (40, 975))

        far = snap({"act": "click", "label": "Settings", "x": 500, "y": 500}, win_ctx)
        self.assertEqual((far["x"], far["y"]), (500, 500))

        single = snap({"act": "click", "label": "1", "x": 420, "y": 580}, win_ctx)
        self.assertEqual((single["x"], single["y"]), (420, 580))

    async def test_dom_first_fast_path_skips_image_and_falls_back_on_miss(self):
        with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
            from macos.qt import local

        session = local.LocalSession(
            AsyncMock(), None, None, model=Mock(startup=Mock(), ready=AsyncMock(return_value=False))
        )
        session.win_ctx = {"foreground_id": "1"}
        win_ctx = {
            "foreground_id": "1",
            "uia_complete": True,
            "uia": [
                {"n": "Settings", "x": 40, "y": 975},
                {"n": "Browser", "x": 810, "y": 233},
                {"n": "Files", "x": 810, "y": 170},
            ],
        }

        dom_plan_hit = {
            "addressed": True,
            "actions": [{"act": "click", "label": "Settings", "x": 40, "y": 975}],
            "done": True,
            "speak": "",
        }
        with patch.object(
            local.gateway, "_plan_skydive_windows_batch",
            AsyncMock(return_value=(dom_plan_hit, 0.5, "fast")),
        ) as mock_plan:
            _, _, track = await session.plan_batch(
                user_text="点击Settings",
                win_ctx=win_ctx,
                frame_b64="RAW_IMG",
                addressee_ctx={"step": 1, "user_drew_ink": False},
            )
            mock_plan.assert_called_once()
            self.assertEqual(mock_plan.call_args.kwargs["frame_b64"], "")
            self.assertEqual(track, "fast-dom")

        empty_dom_plan = {"addressed": True, "actions": [], "done": True, "speak": ""}
        visual_plan = {
            "addressed": True,
            "actions": [{"act": "click", "label": "Settings", "x": 40, "y": 975}],
            "done": True,
            "speak": "",
        }
        with patch.object(
            local.gateway, "_plan_skydive_windows_batch",
            AsyncMock(side_effect=[(empty_dom_plan, 0.3, "fast"), (visual_plan, 0.8, "fast")]),
        ) as mock_plan:
            await session.plan_batch(
                user_text="点击Settings",
                win_ctx=win_ctx,
                frame_b64="RAW_IMG",
                addressee_ctx={"step": 1, "user_drew_ink": False},
            )
            self.assertEqual(mock_plan.call_count, 2)
            self.assertEqual(mock_plan.call_args_list[0].kwargs["frame_b64"], "")
            self.assertEqual(mock_plan.call_args_list[1].kwargs["frame_b64"], "RAW_IMG")

    def test_can_use_dom_only_rejects_visual_and_question_queries(self):
        with patch.dict(os.environ, NO_PROXY="*", no_proxy="*"):
            from macos.qt.local import _can_use_dom_only

        win_ctx = {
            "uia_complete": True,
            "uia": [
                {"n": "Settings", "x": 40, "y": 975},
                {"n": "Browser", "x": 810, "y": 233},
                {"n": "Files", "x": 810, "y": 170},
            ],
        }
        self.assertFalse(_can_use_dom_only("看一下屏幕上的Settings在哪里", win_ctx, guide=False, drew_ink=False))
        self.assertFalse(_can_use_dom_only("点击Settings", win_ctx, guide=True, drew_ink=False))
        self.assertTrue(_can_use_dom_only("点击Settings", win_ctx, guide=False, drew_ink=False))
