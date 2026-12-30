"""General class-level tests for v0.6.4 Plan A upgrades (ZERO log-specific overfitting):
  1. Syntactic-openness detector & multi-breath clause coalescer (ZH + EN)
  2. Server-side backward-compatible session coalescing (for legacy v0.6.3 clients)
  3. Voiceprint- and intent-aware adaptive RMS gate (soft-spoken owner vs distant chatter)
  4. Cloud ASR dual-protocol fallback (/audio/transcriptions -> /chat/completions input_audio),
     dedicated QWENDIVE_ASR_API_KEY, hot-reloadable LocalSenseVoiceEngine, and Settings UI round-trip
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np

from client import env_config
from client.asr_backends import ASRResult, CloudASRBackend
from client.clause_coalescer import is_incomplete_clause, resolve_coalesce_ms, stitch_clauses
from client.edge_audio import LocalSenseVoiceEngine
from server import gateway
from server.voice_pipeline import adaptive_rms_floor, fast_addressee_screen


class ClauseCoalescerUnitTests(unittest.TestCase):
    def test_open_chinese_syntactic_classes_are_detected(self) -> None:
        open_cases = [
            # Indefinite numeral-classifiers awaiting head noun
            "帮我写一份。",
            "给他发一条",
            "在这个目录新建一个。",
            "帮我画一张",
            "找一篇",
            "帮我起一个",
            # Strictly object-requiring transitive verbs
            "打开",
            "帮我搜索一下。",
            "把它改成",
            "切换到",
            "输入",
            "命名为",
            # Quotative / content introducers
            "给同事发消息说",
            "标题是",
            "文件名叫",
            # Unresolved coverb / locative frames with no predicate verb
            "在这个目录里面",
            "把这个表格",
            "给产品经理",
            "帮我把",
            # Trailing discourse linkers, bare frames, or open punctuation
            "先打开终端，然后",
            "帮我",
            "打开浏览器，",
            "先点设置：",
        ]
        for s in open_cases:
            with self.subTest(text=s):
                self.assertTrue(is_incomplete_clause(s), f"Expected incomplete: {s!r}")

    def test_open_english_syntactic_classes_are_detected(self) -> None:
        open_cases = [
            "Open the",
            "Search for.",
            "Send him a",
            "Create a new",
            "Switch to",
            "Type",
            "Open browser and",
            "Rename to",
        ]
        for s in open_cases:
            with self.subTest(text=s):
                self.assertTrue(is_incomplete_clause(s), f"Expected incomplete: {s!r}")

    def test_complete_commands_questions_stops_and_deictics_have_zero_delay(self) -> None:
        complete_cases = [
            # Standalone contextual OS actions
            "保存", "刷新", "复制", "粘贴", "发送", "关闭", "下一页", "往下滑",
            "换一个", "点这个", "打开那个", "翻译一下", "解释一下", "介绍一下",
            "Save", "Scroll down", "Close", "Refresh",
            # Complete sentences with objects
            "帮我写一份季度报告",
            "给他发一条明天见",
            "在这个目录新建一个说明文档",
            "打开终端",
            "帮我搜索一下量子力学",
            "Open system settings",
            "Search for Python asyncio tutorial",
            # Stops, approvals, and complete questions
            "停一下", "取消", "确认", "批准", "拒绝",
            "这是什么？", "现在几点了？", "What is this?",
        ]
        for s in complete_cases:
            with self.subTest(text=s):
                self.assertFalse(is_incomplete_clause(s), f"Must NOT delay complete utterance: {s!r}")

    def test_stitch_clauses_joins_cleanly(self) -> None:
        self.assertEqual(stitch_clauses("帮我写一份。", "季度总结"), "帮我写一份季度总结")
        self.assertEqual(stitch_clauses("先打开终端，", "再跑测试"), "先打开终端，再跑测试")
        self.assertEqual(stitch_clauses("Open the.", "settings panel"), "Open the settings panel")
        self.assertEqual(stitch_clauses("Search for", "asyncio"), "Search for asyncio")


class ServerSessionCoalescingTests(unittest.IsolatedAsyncioTestCase):
    def _make_session(self) -> gateway.NativeSkydiveSession:
        ws = AsyncMock()
        sess = gateway.NativeSkydiveSession(ws, asr=None, tts=None)
        sess.dispatch_utterance = AsyncMock()
        return sess

    async def test_legacy_split_utterance_merges_into_single_dispatch(self) -> None:
        sess = self._make_session()
        with patch.dict(os.environ, {"QWENDIVE_COALESCE_MS": "250"}):
            await sess.ingest_local_transcript({
                "text": "给他发一条。",
                "asr_ms": 42.0,
                "rms_peak": 0.014,
                "voiceprint_zone": "owner",
                "utt_id": "u1",
            })
            # Still held waiting for continuation
            self.assertEqual(sess.dispatch_utterance.await_count, 0)
            await asyncio.sleep(0.06)
            await sess.ingest_local_transcript({
                "text": "明天上午十点开会",
                "asr_ms": 51.0,
                "rms_peak": 0.029,
                "voiceprint_zone": "short",
                "utt_id": "u2",
            })
            self.assertEqual(sess.dispatch_utterance.await_count, 1)
            args, kwargs = sess.dispatch_utterance.await_args
            self.assertEqual(args[0], "给他发一条明天上午十点开会")
            self.assertEqual(kwargs["voiceprint_zone"], "owner")
            self.assertAlmostEqual(kwargs["rms_peak"], 0.029, places=3)

    async def test_active_partials_extend_coalesce_deadline(self) -> None:
        sess = self._make_session()
        with patch.dict(os.environ, {"QWENDIVE_COALESCE_MS": "200"}):
            await sess.ingest_local_transcript({"text": "帮我写一份", "rms_peak": 0.03, "voiceprint_zone": "owner"})
            await asyncio.sleep(0.12)
            # User starts speaking continuation -> partial arrives before 200ms expiry
            sess._last_partial_ts = time.perf_counter()
            await asyncio.sleep(0.15)
            # Must NOT have prematurely flushed while user is still speaking!
            self.assertEqual(sess.dispatch_utterance.await_count, 0)
            await sess.ingest_local_transcript({"text": "项目周报", "rms_peak": 0.03, "voiceprint_zone": "owner"})
            self.assertEqual(sess.dispatch_utterance.await_count, 1)
            self.assertEqual(sess.dispatch_utterance.await_args.args[0], "帮我写一份项目周报")

    async def test_complete_or_already_coalesced_dispatches_immediately(self) -> None:
        sess = self._make_session()
        with patch.dict(os.environ, {"QWENDIVE_COALESCE_MS": "850"}):
            t0 = time.perf_counter()
            await sess.ingest_local_transcript({"text": "打开终端", "rms_peak": 0.04, "voiceprint_zone": "owner"})
            await sess.ingest_local_transcript({
                "text": "帮我写一份",
                "rms_peak": 0.04,
                "voiceprint_zone": "owner",
                "coalesced": True,
            })
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.1)
            self.assertEqual(sess.dispatch_utterance.await_count, 2)

    async def test_stop_word_discards_held_fragment(self) -> None:
        sess = self._make_session()
        with patch.dict(os.environ, {"QWENDIVE_COALESCE_MS": "300"}):
            await sess.ingest_local_transcript({"text": "帮我新建一个", "rms_peak": 0.03, "voiceprint_zone": "owner"})
            await sess.ingest_local_transcript({"text": "停一下", "rms_peak": 0.04, "voiceprint_zone": "owner"})
            self.assertIsNone(sess._coalesce_pending)
            self.assertEqual(sess.dispatch_utterance.await_count, 1)
            self.assertEqual(sess.dispatch_utterance.await_args.args[0], "停一下")


class AdaptiveRmsGateTests(unittest.TestCase):
    def test_soft_spoken_owner_and_short_commands_pass_while_distant_chatter_blocked(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QWENDIVE_MIN_RMS", None)
            # Soft-spoken confirmed owner (rms=0.013) MUST pass!
            dec, _ = fast_addressee_screen("帮我打开终端", rms_peak=0.013, voiceprint_zone="owner")
            self.assertEqual(dec, "pass")
            dec2, _ = fast_addressee_screen("这个图表是什么意思", rms_peak=0.013, voiceprint_zone="owner")
            self.assertNotEqual(dec2, "ignore")

            # Brief soft explicit command (<0.55s -> vp=short, rms=0.012) MUST pass!
            dec3, _ = fast_addressee_screen("点击确定", rms_peak=0.012, voiceprint_zone="short")
            self.assertEqual(dec3, "pass")
            dec4, _ = fast_addressee_screen("进入大厅", rms_peak=0.012, voiceprint_zone="short")
            self.assertEqual(dec4, "pass")

            # True noise floor (<0.008) still ignored even for owner
            dec_floor, _ = fast_addressee_screen("这个图表", rms_peak=0.004, voiceprint_zone="owner")
            self.assertEqual(dec_floor, "ignore")

            # Distant unverified ambient chatter (vp=uncertain, rms=0.014) still blocked!
            dec_amb, _ = fast_addressee_screen("今天天气不错啊", rms_peak=0.014, voiceprint_zone="uncertain")
            self.assertEqual(dec_amb, "ignore")

    def test_env_override_controls_floor(self) -> None:
        with patch.dict(os.environ, {"QWENDIVE_MIN_RMS": "0.005"}):
            self.assertAlmostEqual(adaptive_rms_floor("uncertain", has_direct_intent=False), 0.005)


class CloudAsrFallbackAndSettingsTests(unittest.TestCase):
    def test_dedicated_asr_key_and_chat_input_audio_fallback(self) -> None:
        calls: list[tuple[str, str]] = []

        class FakeChatResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({
                    "choices": [{"message": {"content": "打开 VS Code 并运行 pytest"}}]
                }).encode("utf-8")

        def fake_urlopen(req, timeout=12):
            calls.append((req.full_url, req.get_header("Authorization")))
            if req.full_url.endswith("/audio/transcriptions"):
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
            body = json.loads(req.data.decode("utf-8"))
            self.assertEqual(body["model"], "qwen3-asr-flash")
            self.assertEqual(body["messages"][0]["content"][0]["type"], "input_audio")
            return FakeChatResp()

        env = {
            "QWENDIVE_API_KEY": "",
            "QWENDIVE_ASR_API_KEY": "sk-asr-only-beta",
            "QWENDIVE_ASR_CLOUD_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "QWENDIVE_ASR_CLOUD_MODEL": "qwen3-asr-flash",
        }
        with patch.dict(os.environ, env, clear=False), patch.object(urllib.request, "urlopen", fake_urlopen):
            b = CloudASRBackend()
            self.assertTrue(b.ready)
            res1 = b.transcribe(np.full(16000, 0.1, dtype=np.float32), 16000)
            self.assertEqual(res1.text, "打开 VS Code 并运行 pytest")
            self.assertTrue(b._prefer_chat_audio)
            # Second call goes directly to /chat/completions without hitting 404 again
            res2 = b.transcribe(np.full(16000, 0.1, dtype=np.float32), 16000)
            self.assertEqual(res2.text, "打开 VS Code 并运行 pytest")

        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[0][0].endswith("/audio/transcriptions"))
        self.assertTrue(calls[1][0].endswith("/chat/completions"))
        self.assertTrue(calls[2][0].endswith("/chat/completions"))
        self.assertEqual(calls[1][1], "Bearer sk-asr-only-beta")

    def test_engine_hybrid_partial_and_cloud_error_fallback(self) -> None:
        class FailingCloud:
            name = "cloud"
            ready = True
            last_error = "network timeout"

            def transcribe(self, audio, sr=16000, is_partial=False):
                return ASRResult(text="", asr_ms=5.0, engine="cloud")

        class FakeOfflineSherpa:
            name = "sherpa"
            ready = True

            def transcribe(self, audio, sr=16000, is_partial=False):
                return ASRResult(text="本地兜底成功" if not is_partial else "本地实时流", asr_ms=20.0, engine="sherpa")

        eng = LocalSenseVoiceEngine(backend=FailingCloud())
        eng._fallback_sherpa = FakeOfflineSherpa()
        eng.voiceprint.enabled = False

        p = eng.transcribe_and_verify(np.full(16000, 0.1, dtype=np.float32), 16000, is_partial=True)
        self.assertEqual(p.text, "本地实时流")
        f = eng.transcribe_and_verify(np.full(16000, 0.1, dtype=np.float32), 16000, is_partial=False)
        self.assertEqual(f.text, "本地兜底成功")

    def test_env_config_validates_and_persists_asr_and_coalesce(self) -> None:
        bad = dict(env_config.DEFAULT_VALUES)
        bad.update({
            "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
            "QWENDIVE_TOKEN": "tok-123",
            "QWENDIVE_VLLM_URL": "http://127.0.0.1:8145/v1",
            "QWENDIVE_VLLM_MODEL": "Qwen4-35B-A3B-FP8",
            "QWENDIVE_ASR_BACKEND": "cloud",
            "QWENDIVE_ASR_API_KEY": "",
            "QWENDIVE_API_KEY": "",
            "QWENDIVE_COALESCE_MS": "99",
        })
        errs, _ = env_config.validate_settings(bad)
        joined = "\n".join(errs)
        self.assertIn("ASR API Key", joined)
        self.assertIn("200 到 2500", joined)

        with tempfile.TemporaryDirectory() as td:
            ef = Path(td) / ".env"
            good = dict(bad)
            good.update({"QWENDIVE_ASR_API_KEY": "sk-asr-valid", "QWENDIVE_COALESCE_MS": "900"})
            errs2, _ = env_config.validate_settings(good)
            self.assertEqual(errs2, [])
            env_config.save_env_file(good, env_path=ef)
            loaded = env_config.load_effective_settings(ef)
            self.assertEqual(loaded["QWENDIVE_ASR_BACKEND"], "cloud")
            self.assertEqual(loaded["QWENDIVE_ASR_API_KEY"], "sk-asr-valid")
            self.assertEqual(loaded["QWENDIVE_COALESCE_MS"], "900")

    @unittest.skipUnless(sys.platform == "win32", "Windows PyQt5 GUI test")
    def test_settings_dialog_renders_asr_controls_in_en_and_zh(self) -> None:
        from PyQt5 import QtGui, QtWidgets
        from client.i18n import reset_lang_cache, set_lang
        from client.settings_ui import SettingsDialog

        qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ef = Path(td) / ".env"
            reset_lang_cache()
            set_lang("en", persist=False)
            dlg = SettingsDialog(env_path=ef)
            dlg.tabs.setCurrentIndex(1)
            self.assertIn("Speech Recognition", dlg._asr_box.title())
            dlg._set_combo_by_data(dlg.cb_asr_backend, "cloud")
            self.assertTrue(dlg.ed_asr_key.isEnabled())
            self.assertFalse(dlg.cb_whisper_model.isEnabled())
            dlg.sp_coalesce_ms.setValue(950)
            vals = dlg.collect_values()
            self.assertEqual(vals["QWENDIVE_ASR_BACKEND"], "cloud")
            self.assertEqual(vals["QWENDIVE_COALESCE_MS"], "950")

            # Live toggle to Chinese
            set_lang("zh", persist=False)
            self.assertIn("语音识别引擎", dlg._asr_box.title())
            pix = QtGui.QPixmap(dlg.size())
            dlg.render(pix)
            self.assertFalse(pix.isNull())
            dlg.close()
            set_lang("en", persist=False)
            qapp.processEvents()


if __name__ == "__main__":
    unittest.main()
