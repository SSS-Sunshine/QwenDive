"""Regression tests for Android AudioRecord + u-law gateway SenseVoice ASR & Android-only update routing."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server import gateway


def _py_pcm16_to_ulaw(samples: np.ndarray) -> bytes:
    """Exact mirror of Kotlin VoiceController.pcm16SampleToUlaw for cross-language bit-level check."""
    out = bytearray()
    for raw in samples:
        pcm = int(raw)
        sign = 0
        if pcm < 0:
            sign = 0x80
            pcm = -pcm
        if pcm > 32635:
            pcm = 32635
        pcm += 0x84
        exp = 7
        mask = 0x4000
        while exp > 0 and (pcm & mask) == 0:
            exp -= 1
            mask >>= 1
        mant = (pcm >> (exp + 3)) & 0x0F
        out.append((~(sign | (exp << 4) | mant)) & 0xFF)
    return bytes(out)


class AndroidMobileAsrAndManifestTests(unittest.TestCase):
    def test_ulaw_encode_decode_roundtrip_matches_kotlin_encoder(self):
        t = np.arange(3200, dtype=np.float32) / 16000.0
        pcm16 = (np.sin(2.0 * np.pi * 440.0 * t) * 12000.0).astype(np.int16)
        ulaw = _py_pcm16_to_ulaw(pcm16)
        self.assertEqual(len(ulaw), 3200)
        decoded = gateway.decode_mobile_audio_to_f32(ulaw, encoding="ulaw_16k")
        self.assertEqual(decoded.shape, (3200,))
        orig_f32 = pcm16.astype(np.float32) / 32768.0
        max_err = float(np.max(np.abs(decoded - orig_f32)))
        self.assertLess(max_err, 0.025)

    def test_transcribe_mobile_audio_rejects_silence_and_strips_sensevoice_tags(self):
        # Silence should short-circuit before hitting recognizer
        silent = _py_pcm16_to_ulaw(np.zeros(4000, dtype=np.int16))
        with patch.object(gateway, "_get_mobile_sensevoice_asr") as mock_get:
            txt, _ms, _rms = gateway._transcribe_mobile_audio(silent, encoding="ulaw_16k")
            self.assertEqual(txt, "")
            mock_get.assert_not_called()

        # Voiced utterance decodes and strips <|zh|> SenseVoice metadata tags
        t = np.arange(4000, dtype=np.float32) / 16000.0
        voiced = _py_pcm16_to_ulaw((np.sin(2.0 * np.pi * 300.0 * t) * 10000.0).astype(np.int16))
        fake_stream = MagicMock()
        fake_stream.result.text = "<|zh|><|NEUTRAL|><|Speech|>打开设置查看无线网络。"
        fake_rec = MagicMock()
        fake_rec.create_stream.return_value = fake_stream
        with patch.object(gateway, "_get_mobile_sensevoice_asr", return_value=fake_rec):
            txt, ms, rms = gateway._transcribe_mobile_audio(voiced, encoding="ulaw_16k")
        self.assertEqual(txt, "打开设置查看无线网络。")
        self.assertGreater(rms, 0.1)
        self.assertGreaterEqual(ms, 0.0)

    def test_client_latest_serves_android_only_hotfix_without_bumping_desktop(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = {
                "version": "0.7.8",
                "tag": "v0.7.8",
                "release_notes": "Desktop v0.7.8",
                "platforms": {
                    "windows_setup": {"filename": "QwenDive-Beta-Setup-v0.7.8-Win64.exe", "url": "https://example.com/win.exe"},
                    "android_apk": {
                        "version": "0.7.9",
                        "release_notes": "Android AudioRecord + Gateway SenseVoice ASR",
                        "filename": "QwenDive-v0.7.9.apk",
                        "url": "https://example.com/QwenDive-v0.7.9.apk",
                    },
                },
            }
            (Path(td) / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with patch.object(gateway, "_RELEASES_DIR", Path(td)):
                client = TestClient(gateway.app)
                r_desk = client.get("/api/client/latest", headers={"User-Agent": "QwenDive-Updater/0.7.8"})
                self.assertEqual(r_desk.status_code, 200)
                self.assertEqual(r_desk.json()["version"], "0.7.8")

                r_and = client.get("/api/client/latest", headers={"User-Agent": "QwenDive-Android/0.7.8-android"})
                self.assertEqual(r_and.status_code, 200)
                self.assertEqual(r_and.json()["version"], "0.7.9")
                self.assertEqual(r_and.json()["platforms"]["android_apk"]["filename"], "QwenDive-v0.7.9.apk")

    def test_android_voice_controller_uses_audiorecord_no_speech_recognizer(self):
        vc_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "VoiceController.kt").read_text(encoding="utf-8")
        self.assertIn("AudioRecord", vc_src)
        self.assertIn("AcousticEchoCanceler", vc_src)
        self.assertIn("encodePcm16ToUlaw", vc_src)
        self.assertNotIn("SpeechRecognizer.createSpeechRecognizer", vc_src)

        gw_src = (REPO_ROOT / "android" / "app" / "src" / "main" / "java" / "com" / "qwendive" / "mobile" / "GatewayClient.kt").read_text(encoding="utf-8")
        self.assertIn("audio_utterance", gw_src)
        self.assertIn("transcript_final", gw_src)


if __name__ == "__main__":
    unittest.main()
