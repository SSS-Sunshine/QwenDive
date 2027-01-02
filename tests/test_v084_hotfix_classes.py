"""Class-level regression tests for:
1. Universal desktop VAD steady-noise termination, adaptive energy noise floor, and max-utterance splitting (Windows/macOS/Linux).
2. Gateway speculative prefill anti-spam & filler-jitter deduplication.
3. Gateway frame-free conversational turns & platform-aware missing-frame guidance (no silent black holes).
4. SkyCUA-27B Gateway VRAM budget (bounded history frames + proportional downscale) & per-turn 5xx circuit breaker.
5. macOS GitHub Actions DMG release-upload wait/retry guard.
"""
from __future__ import annotations

import asyncio
import base64
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
import numpy as np
from PIL import Image

from client.vad_backends import EnergyVADBackend
from server import gateway as gw
from server.skycua_backend import (
    SkyCuaEpisodeState,
    inspect_frame_b64,
    resolve_skycua_max_edge,
    resolve_skycua_max_history_frames,
)

ROOT = Path(__file__).resolve().parent.parent


def _jpeg_b64(w: int, h: int) -> str:
    img = Image.new("RGB", (w, h), (20, 30, 40))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class DesktopVadSteadyNoiseTests(unittest.TestCase):
    def test_energy_vad_adapts_to_steady_fan_noise_and_still_detects_speech(self) -> None:
        vad = EnergyVADBackend(threshold=0.011)
        # Steady fan hum at RMS ~0.025 (exceeds fixed 0.011/0.012/0.022 thresholds)
        fan = np.full(512, 0.025, dtype=np.float32)
        results = [vad.is_speech_frame(fan) for _ in range(40)]
        # Must self-calibrate within ~1s and stop falsely reporting speech on flat fan noise
        self.assertFalse(results[-1])
        # Loud modulated speech above fan noise must still trigger cleanly
        speech = np.full(512, 0.09, dtype=np.float32)
        self.assertTrue(vad.is_speech_frame(speech))
        # Returning to steady fan noise immediately drops back to silence
        self.assertFalse(vad.is_speech_frame(fan))

    @unittest.skipUnless(sys.platform == "win32", "Windows client mic loop")
    def test_windows_silero_vad_never_trapped_by_steady_noise_and_caps_endless_speech(self) -> None:
        from client import qwendive_app as app

        mocks = patch.multiple(
            app,
            **{
                name: Mock()
                for name in (
                    "LocalMemoryStore",
                    "FeedbackStore",
                    "LocalSenseVoiceEngine",
                    "LocalSileroVAD",
                    "create_vad_backend",
                    "InstantWindowsSpeaker",
                    "BackgroundSubtaskRunner",
                    "prewarm_app_catalog",
                    "get_window_context",
                    "try_execute_local_shortcut",
                    "execute_action_batch",
                    "user32",
                    "_send_vk",
                )
            },
        )
        mocks.start()
        self.addCleanup(mocks.stop)

        overlay = Mock(draw_mode=False)
        overlay.has_user_strokes.return_value = False
        worker = app.QwenDiveWorker("wss://unused", "unused", overlay)
        worker.session_active.set()
        worker.edge_asr.ready = False

        # Simulate real SileroVADBackend on Windows (`name == "silero"`, `ready == True`)
        voiced = [False]
        now = [1.0]
        worker.local_vad.name = "silero"
        worker.local_vad.ready = True
        worker.local_vad.is_speech_frame.side_effect = lambda _: voiced[0]

        def run_segments(*segments):
            worker._stop_all = False
            while not worker._asr_q.empty():
                worker._asr_q.get_nowait()

            class FakeStream:
                def __init__(self, **kw):
                    self.callback = kw["callback"]

                def __enter__(self):
                    worker._stop_all = True
                    for count, level, vflag in segments:
                        voiced[0] = vflag
                        frame = np.full((512, 1), level, dtype=np.int16)
                        for _ in range(count):
                            self.callback(frame, 512, None, None)
                            now[0] += 0.032

                def __exit__(self, *args):
                    pass

            with patch.object(app.sd, "InputStream", FakeStream), patch.object(
                app.time, "perf_counter", side_effect=lambda: now[0]
            ):
                worker._run_local_edge_mic()
            out = []
            while not worker._asr_q.empty():
                _, audio, _ = worker._asr_q.get_nowait()
                out.append(audio)
            return out

        # Case 1: User speaks, then stops while fan/mic boost stays at level=900 (RMS ~0.027 > 0.012 & 0.022).
        # Previously on Windows this hung FOREVER and never dispatched final ASR!
        sent_noise = run_segments((35, 3000, True), (120, 900, False))
        self.assertEqual(len(sent_noise), 1)
        self.assertLess(sent_noise[0].size, 2.5 * 16000)

        # Case 2: Continuous speech (>20s) on Windows MUST force-split at MAC_MAX_UTT_FRAMES instead of growing unboundedly.
        sent_long = run_segments((750, 3000, True), (30, 0, False))
        self.assertGreaterEqual(len(sent_long), 2)
        self.assertLessEqual(max(a.size for a in sent_long), app.MAC_MAX_UTT_FRAMES * 512)


class GatewaySpeculativeAndNoFrameTests(unittest.TestCase):
    def test_speculative_dedup_blocks_leading_filler_oscillation_and_caps_count(self) -> None:
        # Exact reproduction of S1..S10 partial oscillation: "哎，你能听到我的声音吗?" <-> "嘿，你能听到我的声音吗?"
        ok1, k1 = gw._should_launch_speculative(
            "哎，你能听到我的声音吗?", last_key="", last_ts=0.0, now_ts=10.0, count_in_utt=0
        )
        self.assertTrue(ok1)
        self.assertEqual(k1, "你能听到我的声音吗")

        ok2, _ = gw._should_launch_speculative(
            "嘿，你能听到我的声音吗?", last_key=k1, last_ts=10.0, now_ts=10.4, count_in_utt=1
        )
        self.assertFalse(ok2)

        # Minor 1-char mid-sentence jitter even after cooldown is still skipped
        ok3, _ = gw._should_launch_speculative(
            "嘿，你能听到我声音吗?", last_key=k1, last_ts=10.0, now_ts=12.0, count_in_utt=1
        )
        self.assertFalse(ok3)

        # Genuine substantive continuation after cooldown IS allowed
        ok4, k4 = gw._should_launch_speculative(
            "你能听到我的声音吗，顺便帮我查一下今天天气", last_key=k1, last_ts=10.0, now_ts=12.0, count_in_utt=1
        )
        self.assertTrue(ok4)
        self.assertNotEqual(k4, k1)

        # Hard per-utterance cap prevents unbounded speculative launches
        ok5, _ = gw._should_launch_speculative(
            "完全不同的第四次句中变化测试语句", last_key=k4, last_ts=12.0, now_ts=20.0, count_in_utt=3
        )
        self.assertFalse(ok5)

    def test_screen_free_chat_classifier_and_platform_missing_frame_messages(self) -> None:
        # Screen-independent conversational turns
        for txt in ("你好。", "你能听到我的声音吗？", "你是谁？", "Hey, can you hear me?", "谢谢你"):
            self.assertTrue(gw._is_screen_free_chat(txt), txt)
        # Screen- or action-dependent turns MUST NOT bypass frame acquisition
        for txt in (
            "帮我下载谷歌三件套。",
            "你好，帮我打开微信",
            "你能看到我屏幕上的按钮吗？",
            "这是什么界面，讲解一下",
            "Open Chrome",
        ):
            self.assertFalse(gw._is_screen_free_chat(txt), txt)

        self.assertIn("无障碍", gw._missing_frame_message("android", "zh"))
        self.assertIn("Accessibility Service", gw._missing_frame_message("android", "en"))
        self.assertIn("屏幕录制", gw._missing_frame_message("darwin", "zh"))
        self.assertIn("Screen Recording", gw._missing_frame_message("darwin", "en"))
        self.assertIn("桌面画面", gw._missing_frame_message("win32", "zh"))

    def test_qa_lane_no_longer_silently_drops_when_frame_missing(self) -> None:
        ws = Mock()
        ws.send_json = AsyncMock()
        sess = gw.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.client_platform = "android"
        sess.win_ctx = {"client_os": "android"}
        sess.request_fresh_frame = AsyncMock(return_value=("", {"client_os": "android"}))
        sess.plan_batch = AsyncMock(return_value=({"addressed": True, "speak": "我在，能听到你！", "actions": []}, 50.0, "fast"))

        # 1. Screen-dependent QA without frame -> MUST send platform-specific Android Accessibility guidance (never silent return!)
        lane1 = Mock(lane_id="Q1", cancel_event=asyncio.Event())
        asyncio.run(sess._run_qa_lane(lane1, {"text": "屏幕上这是什么按钮？", "force_addr": True, "utt_id": "u1"}))
        sent_payloads = [c.args[0] for c in ws.send_json.call_args_list]
        speak_msgs = [p["text"] for p in sent_payloads if p.get("type") == "speak_text"]
        self.assertTrue(any("无障碍" in m for m in speak_msgs), f"Expected Android guidance, got {sent_payloads}")

        # 2. Pure screen-free greeting/check without frame -> MUST skip frame wait and answer via text-only plan_batch!
        ws.send_json.reset_mock()
        sess.request_fresh_frame.reset_mock()
        lane2 = Mock(lane_id="Q2", cancel_event=asyncio.Event())
        asyncio.run(sess._run_qa_lane(lane2, {"text": "你能听到我说话吗？", "force_addr": True, "utt_id": "u2"}))
        sess.request_fresh_frame.assert_not_called()
        sess.plan_batch.assert_awaited()
        sent2 = [c.args[0] for c in ws.send_json.call_args_list]
        self.assertTrue(any(p.get("type") == "speak_text" and "能听到" in p.get("text", "") for p in sent2))


class SkyCuaVramAndCircuitBreakerTests(unittest.TestCase):
    def test_skycua_downscales_oversized_frames_and_bounds_history(self) -> None:
        self.assertEqual(resolve_skycua_max_history_frames(), 2)
        self.assertEqual(resolve_skycua_max_edge(), 1280)

        # 1920x1080 downscales proportionally to 1280x720 by default
        obs_hd = inspect_frame_b64(_jpeg_b64(1920, 1080))
        self.assertEqual((obs_hd["width"], obs_hd["height"]), (1280, 720))
        self.assertEqual(obs_hd["encoding"], "jpeg")

        # 640x360 is already <= 1280 so stays untouched
        small = _jpeg_b64(640, 360)
        obs_small = inspect_frame_b64(small)
        self.assertEqual((obs_small["width"], obs_small["height"]), (640, 360))
        self.assertEqual(obs_small["data"], small)

    def test_skycua_per_turn_circuit_breaker_stops_repeated_500_calls(self) -> None:
        ep = SkyCuaEpisodeState(max_history_frames=2)
        self.assertFalse(ep.disabled_for_turn)
        ep.mark_failed("500 Internal Server Error (CUDA OOM)")
        self.assertTrue(ep.disabled_for_turn)
        self.assertIn("500", ep.last_error)

        # Verify Gateway skips SkyCUA immediately once disabled_for_turn is tripped
        sky_calls = 0

        async def _fake_skycua(*args, **kwargs):
            nonlocal sky_calls
            sky_calls += 1
            raise httpx.HTTPStatusError("500", request=Mock(), response=Mock(status_code=500))

        pool_sky = gw.VllmBackendPool(["http://127.0.0.1:8160"])
        ep2 = SkyCuaEpisodeState(max_history_frames=2)
        ep2.mark_failed("already tripped")

        with patch.dict(gw._model_pools, {"SkyCUA-27B": pool_sky}), patch.object(
            gw, "call_skycua_act", side_effect=_fake_skycua
        ):
            # When ep2 is already tripped, gateway must NOT invoke call_skycua_act at all.
            # Intercept chat stream before network by patching _http.stream.
            class _FakeResp:
                status_code = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *a):
                    return False

                def raise_for_status(self):
                    return None

                async def aiter_lines(self):
                    yield 'data: {"choices":[{"delta":{"content":"{\\"addressed\\":true,\\"done\\":true,\\"speak\\":\\"ok\\",\\"actions\\":[]}"}}]}'
                    yield "data: [DONE]"

            with patch.object(gw._http, "stream", return_value=_FakeResp()):
                plan, _, _ = asyncio.run(
                    gw._plan_skydive_windows_batch(
                        frame_b64=_jpeg_b64(320, 180),
                        user_text="点击保存按钮",
                        history=[],
                        win_ctx={"screen_w": 1920, "screen_h": 1080},
                        addressee_ctx={"step": 3, "force_addressed": True, "skycua_episode": ep2},
                        model_name="SkyCUA-27B",
                    )
                )
        self.assertEqual(sky_calls, 0)
        self.assertIsNotNone(plan)
        self.assertTrue(plan["done"])


class MacOsCiWorkflowTests(unittest.TestCase):
    def test_macos_workflow_waits_for_release_and_retries_upload(self) -> None:
        yml = (ROOT / ".github" / "workflows" / "build-macos-release.yml").read_text(encoding="utf-8")
        self.assertEqual(yml.count("gh release view \"$TAG\""), 2)
        self.assertEqual(yml.count("gh release upload \"$TAG\" \"$DMG\" --clobber"), 2)


if __name__ == "__main__":
    unittest.main()
