"""Pluggable ASR/VAD backends (issue #8): factory switching, cloud payload, engine compatibility."""
import json
import os
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

import asr_backends
import vad_backends
from asr_backends import (
    ASRResult,
    CloudASRBackend,
    FasterWhisperBackend,
    FireRedASRBackend,
    FunASRNanoBackend,
    Qwen3ASRBackend,
    SherpaSenseVoiceBackend,
    create_asr_backend,
    resolve_backend_name,
)
from vad_backends import EnergyVADBackend, SileroVADBackend, create_vad_backend


class ResolveBackendNameTests(unittest.TestCase):
    def test_default_is_sherpa(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("QWENDIVE_ASR_BACKEND", None)
            self.assertEqual(resolve_backend_name(), "sherpa")

    def test_env_override(self):
        for name in ("faster-whisper", "qwen3-asr", "cloud", "funasr", "firered", "sherpa"):
            with patch.dict(os.environ, {"QWENDIVE_ASR_BACKEND": name}):
                self.assertEqual(resolve_backend_name(), name)

    def test_unknown_falls_back(self):
        with patch.dict(os.environ, {"QWENDIVE_ASR_BACKEND": "whisper-hq-ultra"}):
            self.assertEqual(resolve_backend_name(), "sherpa")


class FactoryTests(unittest.TestCase):
    def test_factory_returns_matching_class(self):
        cases = {
            "sherpa": SherpaSenseVoiceBackend,
            "faster-whisper": FasterWhisperBackend,
            "qwen3-asr": Qwen3ASRBackend,
            "cloud": CloudASRBackend,
            "funasr": FunASRNanoBackend,
            "firered": FireRedASRBackend,
        }
        with patch.object(FasterWhisperBackend, "_init", lambda self: None), \
             patch.object(Qwen3ASRBackend, "_init", lambda self: None):
            for name, cls in cases.items():
                with patch.dict(os.environ, {"QWENDIVE_ASR_BACKEND": name}):
                    self.assertIsInstance(create_asr_backend(), cls)

    def test_skeleton_backends_raise_with_hint(self):
        for cls in (FunASRNanoBackend, FireRedASRBackend):
            b = cls()
            self.assertFalse(b.ready)
            with self.assertRaises(RuntimeError) as cm:
                b.transcribe(np.zeros(16000, dtype=np.float32))
            self.assertIn("pip install", str(cm.exception))

    def test_cloud_not_ready_without_key(self):
        env = {"QWENDIVE_ASR_BACKEND": "cloud"}
        for k in ("QWENDIVE_API_KEY", "DASHSCOPE_API_KEY", "OPENAI_API_KEY"):
            env[k] = ""
        with patch.dict(os.environ, env, clear=False):
            b = create_asr_backend()
            self.assertFalse(b.ready)
            # idle, not crash
            res = b.transcribe(np.zeros(16000, dtype=np.float32))
            self.assertEqual(res.text, "")


class CloudBackendPayloadTests(unittest.TestCase):
    def test_multipart_payload_and_auth(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"text": "打开 VS Code 并 clone GitHub 仓库", "language": "zh"}).encode()

        def fake_urlopen(req, timeout=30):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["ctype"] = req.get_header("Content-type")
            captured["body"] = req.data
            return FakeResp()

        env = {"QWENDIVE_API_KEY": "***", "QWENDIVE_ASR_CLOUD_MODEL": "qwen3-asr-flash"}
        with patch.dict(os.environ, env, clear=False), patch.object(urllib.request, "urlopen", fake_urlopen):
            b = CloudASRBackend()
            self.assertTrue(b.ready)
            res = b.transcribe(np.full(16000, 0.1, dtype=np.float32), 16000)

        self.assertEqual(captured["url"], "https://dashscope.aliyuncs.com/compatible-mode/v1/audio/transcriptions")
        self.assertEqual(captured["auth"], "Bearer ***")
        self.assertIn("multipart/form-data", captured["ctype"])
        self.assertIn(b'name="model"', captured["body"])
        self.assertIn(b"qwen3-asr-flash", captured["body"])
        self.assertIn(b"filename=\"edge.wav\"", captured["body"])
        self.assertEqual(res.text, "打开 VS Code 并 clone GitHub 仓库")

    def test_custom_base_url(self):
        with patch.dict(os.environ, {
            "QWENDIVE_API_KEY": "***",
            "QWENDIVE_ASR_CLOUD_URL": "http://127.0.0.1:8145/v1/",
        }):
            b = CloudASRBackend()
            self.assertEqual(b.base_url, "http://127.0.0.1:8145/v1")


class VadFactoryTests(unittest.TestCase):
    def test_energy_backend_picks_loud_frames(self):
        vad = EnergyVADBackend(threshold=0.01)
        self.assertTrue(vad.ready)
        loud = (np.random.randn(512) * 0.2).astype(np.float32)
        quiet = (np.random.randn(512) * 0.001).astype(np.float32)
        self.assertTrue(vad.is_speech_frame(loud))
        self.assertFalse(vad.is_speech_frame(quiet))

    def test_factory_switch(self):
        with patch.dict(os.environ, {"QWENDIVE_VAD_BACKEND": "energy"}):
            self.assertIsInstance(create_vad_backend(), EnergyVADBackend)
        with patch.dict(os.environ, {"QWENDIVE_VAD_BACKEND": "silero"}):
            v = create_vad_backend()
            # silero ONNX may be absent in a bare checkout; factory must degrade to energy, never crash
            self.assertIsInstance(v, (SileroVADBackend, EnergyVADBackend))

    def test_unknown_falls_back_to_silero(self):
        with patch.dict(os.environ, {"QWENDIVE_VAD_BACKEND": "rnnoise"}):
            v = create_vad_backend()
            self.assertIsInstance(v, (SileroVADBackend, EnergyVADBackend))


class EnginePluggableTests(unittest.TestCase):
    """LocalSenseVoiceEngine must keep its EdgeTranscript contract with ANY backend."""

    def _engine_with(self, backend):
        from edge_audio import LocalSenseVoiceEngine

        class NullVoiceprint:
            enabled = False

            def evaluate(self, audio, sr=16000):
                return True, "disabled", None, 0.0, None

        eng = LocalSenseVoiceEngine(backend=backend)
        eng.voiceprint = NullVoiceprint()
        return eng

    def test_sherpStyle_backend_result_passthrough(self):
        class FakeSherpa:
            name = "sherpa"
            ready = True

            def transcribe(self, audio, sample_rate=16000, is_partial=False):
                return ASRResult(
                    text="千问代 打开 vs 扣的",
                    lang="zh",
                    emotion="NEUTRAL",
                    aed_tags=["Speech"],
                    asr_ms=12.3,
                    engine="sherpa",
                )

        eng = self._engine_with(FakeSherpa())
        self.assertTrue(eng.ready)
        et = eng.transcribe_and_verify(np.full(16000, 0.1, dtype=np.float32), 16000)
        # sherpa backend already applied homophones upstream; engine passes text through
        self.assertEqual(et.text, "千问代 打开 vs 扣的")
        self.assertEqual(et.asr_ms, 12.3)
        self.assertFalse(et.is_non_speech_event)

    def test_backend_not_ready_yields_empty(self):
        class DeadBackend:
            name = "dead"
            ready = False

            def transcribe(self, audio, sample_rate=16000, is_partial=False):
                raise AssertionError("should not be called")

        eng = self._engine_with(DeadBackend())
        self.assertFalse(eng.ready)
        et = eng.transcribe_and_verify(np.full(16000, 0.1, dtype=np.float32), 16000)
        self.assertEqual(et.text, "")

    def test_non_speech_aed_gating_still_works(self):
        class AedBackend:
            name = "fake"
            ready = True

            def transcribe(self, audio, sample_rate=16000, is_partial=False):
                return ASRResult(text="", lang="nospeech", aed_tags=["BGM"], asr_ms=1.0, engine="fake")

        eng = self._engine_with(AedBackend())
        et = eng.transcribe_and_verify(np.full(16000, 0.1, dtype=np.float32), 16000)
        self.assertTrue(et.is_non_speech_event)


if __name__ == "__main__":
    unittest.main()