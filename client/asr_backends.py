"""Pluggable ASR backends for the QwenDive edge voice front-end (issue #8).

Switch via `.env` (no code change needed):

    QWENDIVE_ASR_BACKEND=sherpa            # default: SenseVoice-Small int8, zero-VRAM pure-offline CPU
    QWENDIVE_ASR_BACKEND=faster-whisper    # local faster-whisper (CPU int8 or GPU fp16)
    QWENDIVE_ASR_BACKEND=qwen3-asr         # Qwen3-ASR-0.6B/1.7B local GPU (best Zh/En code-switching)
    QWENDIVE_ASR_BACKEND=cloud             # OpenAI-compatible /audio/transcriptions + DashScope
    QWENDIVE_ASR_BACKEND=funasr            # Fun-ASR-Nano (skeleton, weights not bundled)
    QWENDIVE_ASR_BACKEND=firered           # FireRedASR / FireRedASR2 AED (skeleton, weights not bundled)

Design follows `server/llm_backend.py`: every backend implements the same tiny
`ASRBackend` interface, heavy dependencies are imported lazily so the default
sherpa path stays dependency-free, and an unusable backend falls back to
sherpa with a loud warning instead of killing the voice loop.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

if __package__:
    from .edge_audio import NON_SPEECH_AED, is_junk_text, normalize_tech_homophones, parse_sensevoice_output
    from .config import SENSEVOICE_DIR
else:
    from edge_audio import NON_SPEECH_AED, is_junk_text, normalize_tech_homophones, parse_sensevoice_output
    from config import SENSEVOICE_DIR

ASR_BACKENDS = ("sherpa", "faster-whisper", "qwen3-asr", "cloud", "funasr", "firered")


@dataclass
class ASRResult:
    """Uniform transcription result across all backends."""

    text: str = ""
    lang: str = "zh"
    emotion: str = "NEUTRAL"
    aed_tags: list[str] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)  # [{"start": s|None, "end": s|None, "text": str}]
    asr_ms: float = 0.0
    engine: str = ""


def asr_language() -> str:
    """SenseVoice language hint. Default "zh" (Chinese with English code-switching); override with QWENDIVE_ASR_LANG."""
    value = os.environ.get("QWENDIVE_ASR_LANG", "").strip().lower()
    return value if value in ("auto", "zh", "en", "ja", "ko", "yue") else "zh"


def resolve_backend_name() -> str:
    """Read QWENDIVE_ASR_BACKEND; unknown/empty values fall back to the sherpa default."""
    raw = (os.environ.get("QWENDIVE_ASR_BACKEND") or "sherpa").strip().lower()
    if raw in ASR_BACKENDS:
        return raw
    if raw:
        print(f"[ASR] Unknown QWENDIVE_ASR_BACKEND='{raw}', falling back to 'sherpa'", flush=True)
    return "sherpa"


def _resample_16k(audio_f32: np.ndarray, sample_rate: int) -> tuple[np.ndarray, int]:
    if sample_rate == 16000:
        return audio_f32.astype(np.float32), 16000
    n_out = int(round(len(audio_f32) * 16000 / sample_rate))
    idx = np.linspace(0, len(audio_f32), n_out, endpoint=False)
    return np.interp(idx, np.arange(len(audio_f32)), audio_f32).astype(np.float32), 16000


class ASRBackend:
    """Base interface: `ready` + `transcribe(audio_f32, sample_rate, is_partial) -> ASRResult`."""

    name = "base"

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return False

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        raise NotImplementedError


class SherpaSenseVoiceBackend(ASRBackend):
    """Default offline backend: SenseVoice-Small int8 via sherpa-onnx (CPU, ~40-140 ms, zero VRAM).

    Keeps the 2024-07 int8 ONNX preset plus the TECH_HOMOPHONE_MAP post-fix as the
    zero-dependency fallback described in issue #8.
    """

    name = "sherpa"

    def __init__(self, model_dir: Path | None = None):
        super().__init__()
        self.model_dir = Path(model_dir or os.environ.get("QWENDIVE_SENSEVOICE_DIR") or SENSEVOICE_DIR)
        self._recognizer: Any = None
        self._init()

    def _init(self) -> None:
        mfile = self.model_dir / "model.int8.onnx"
        tfile = self.model_dir / "tokens.txt"
        if not (mfile.exists() and tfile.exists() and mfile.stat().st_size > 10_000_000):
            return
        try:
            import sherpa_onnx

            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(mfile),
                tokens=str(tfile),
                num_threads=4,
                use_itn=True,
                language=asr_language(),
                provider="cpu",
                debug=False,
            )
        except Exception as e:
            print(f"[ASR:sherpa] init failed: {e}", flush=True)
            self._recognizer = None

    @property
    def ready(self) -> bool:
        return self._recognizer is not None

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        if self._recognizer is None or audio_f32.size < 2400:
            return ASRResult(engine=self.name)
        t0 = time.perf_counter()
        with self._lock:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sample_rate, audio_f32.astype(np.float32))
            self._recognizer.decode_stream(stream)
            raw_res = stream.result
            raw_txt = getattr(raw_res, "text", "") or ""
            lang_f = (getattr(raw_res, "lang", "") or "").strip("<>|").lower()
            emo_f = (getattr(raw_res, "emotion", "") or "").strip("<>|").upper()
            evt_f = (getattr(raw_res, "event", "") or "").strip("<>|")
        asr_ms = (time.perf_counter() - t0) * 1000.0

        clean, lang, emotion, aed = parse_sensevoice_output(raw_txt)
        if lang_f:
            lang = lang_f
        if emo_f:
            emotion = emo_f
        if evt_f and evt_f not in aed:
            aed.append(evt_f)

        # Strictly block stray Japanese (Hiragana/Katakana) and Korean (Hangul) characters — keep Zh + En only!
        import re

        if re.search(r"[\u3040-\u30FF\uAC00-\uD7AF]", clean):
            clean = re.sub(r"[\u3040-\u30FF\uAC00-\uD7AF]+", "", clean).strip()
        if lang in ("ja", "ko") and not re.search(r"[\u4E00-\u9FFF A-Za-z0-9]", clean):
            clean = ""
        # TECH_HOMOPHONE_MAP is a sherpa-backend-specific crutch (issue #8): stronger backends
        # recognize QwenDive/GitHub/VS Code natively, so this only runs here now.
        if clean:
            clean = normalize_tech_homophones(clean)

        return ASRResult(text=clean, lang=lang, emotion=emotion, aed_tags=aed, asr_ms=asr_ms, engine=self.name)


class FasterWhisperBackend(ASRBackend):
    """Local faster-whisper backend (CPU int8 or GPU fp16), e.g. `large-v3` / `large-v3-turbo`."""

    name = "faster-whisper"

    def __init__(self) -> None:
        super().__init__()
        self.model_id = os.environ.get("QWENDIVE_WHISPER_MODEL", "large-v3")
        self.model_dir = os.environ.get("QWENDIVE_WHISPER_MODEL_DIR") or None  # local snapshot dir (optional)
        self.device = os.environ.get("QWENDIVE_WHISPER_DEVICE", "cpu")
        self.compute_type = os.environ.get("QWENDIVE_WHISPER_COMPUTE_TYPE") or ("float16" if self.device.startswith("cuda") else "int8")
        self._model: Any = None
        self._init()

    def _init(self) -> None:
        try:
            from faster_whisper import WhisperModel

            source = self.model_dir or self.model_id
            self._model = WhisperModel(source, device=self.device, compute_type=self.compute_type)
        except Exception as e:
            print(f"[ASR:faster-whisper] init failed ({e}); pip install faster-whisper", flush=True)
            self._model = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        if self._model is None or audio_f32.size < 2400:
            return ASRResult(engine=self.name)
        if is_partial and os.environ.get("QWENDIVE_ASR_STREAM_PARTIALS", "0") != "1":
            return ASRResult(engine=self.name)
        audio, sr = _resample_16k(audio_f32, sample_rate)
        t0 = time.perf_counter()
        with self._lock:
            segments, info = self._model.transcribe(audio, language=None, vad_filter=False, beam_size=5)
            seg_list = []
            texts = []
            for s in segments:
                seg_list.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3), "text": s.text.strip()})
                texts.append(s.text.strip())
        asr_ms = (time.perf_counter() - t0) * 1000.0
        lang = (getattr(info, "language", "") or "zh").lower()
        return ASRResult(text=" ".join(t for t in texts if t).strip(), lang=lang, segments=seg_list, asr_ms=asr_ms, engine=self.name)


class Qwen3ASRBackend(ASRBackend):
    """Qwen3-ASR (0.6B / 1.7B) local GPU backend — best-in-class Zh/En code-switching & tech vocabulary.

    Needs the isolated `qwen-asr` package environment (transformers backend):
        pip install -U qwen-asr
    Weights: `Qwen/Qwen3-ASR-1.7B` on Hugging Face / ModelScope, or point
    QWENDIVE_QWEN3_ASR_MODEL_DIR at a local snapshot directory.
    """

    name = "qwen3-asr"

    def __init__(self) -> None:
        super().__init__()
        self.model = os.environ.get("QWENDIVE_QWEN3_ASR_MODEL_DIR") or os.environ.get("QWENDIVE_QWEN3_ASR_MODEL", "Qwen/Qwen3-ASR-1.7B")
        self.device = os.environ.get("QWENDIVE_QWEN3_ASR_DEVICE", "cuda:0")
        self.max_new_tokens = int(os.environ.get("QWENDIVE_QWEN3_ASR_MAX_NEW_TOKENS", "1024"))
        self._model: Any = None
        self._init()

    def _init(self) -> None:
        try:
            import torch
            from qwen_asr import Qwen3ASRModel

            dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
            device_map = self.device if torch.cuda.is_available() else "cpu"
            self._model = Qwen3ASRModel.from_pretrained(
                self.model,
                dtype=dtype,
                device_map=device_map,
                max_new_tokens=self.max_new_tokens,
            )
        except Exception as e:
            print(f"[ASR:qwen3-asr] init failed ({e}); pip install -U qwen-asr + weights", flush=True)
            self._model = None

    @property
    def ready(self) -> bool:
        return self._model is not None

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        if self._model is None or audio_f32.size < 2400:
            return ASRResult(engine=self.name)
        if is_partial and os.environ.get("QWENDIVE_ASR_STREAM_PARTIALS", "0") != "1":
            return ASRResult(engine=self.name)
        audio, sr = _resample_16k(audio_f32, sample_rate)
        t0 = time.perf_counter()
        with self._lock:
            results = self._model.transcribe(audio=(audio, sr), language=None)
        asr_ms = (time.perf_counter() - t0) * 1000.0
        if not results:
            return ASRResult(asr_ms=asr_ms, engine=self.name)
        r = results[0]
        text = (getattr(r, "text", "") or "").strip()
        lang = (getattr(r, "language", "") or "zh")
        segments = []
        for st in (getattr(r, "time_stamps", None) or []):
            segments.append({"start": getattr(st, "start", None), "end": getattr(st, "end", None), "text": getattr(st, "text", text)})
        if not segments and text:
            segments.append({"start": None, "end": None, "text": text})
        return ASRResult(text=text, lang=lang.lower(), segments=segments, asr_ms=asr_ms, engine=self.name)


def _resolve_asr_api_key() -> str:
    return (
        os.environ.get("QWENDIVE_ASR_API_KEY")
        or os.environ.get("QWENDIVE_API_KEY")
        or os.environ.get("DASHSCOPE_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()


class CloudASRBackend(ASRBackend):
    """Cloud/gateway ASR: OpenAI-compatible `/audio/transcriptions` with automatic DashScope `input_audio` fallback.

    Uses `QWENDIVE_ASR_API_KEY` if set, otherwise reuses `QWENDIVE_API_KEY` / `DASHSCOPE_API_KEY` / `OPENAI_API_KEY`
    so both hosted-beta testers and local-gateway users can enable high-accuracy Zh/En cloud ASR with 0 GPU.
    """

    name = "cloud"

    def __init__(self) -> None:
        super().__init__()
        self.base_url = (
            os.environ.get("QWENDIVE_ASR_CLOUD_URL")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ).strip().rstrip("/")
        self.model = (os.environ.get("QWENDIVE_ASR_CLOUD_MODEL") or "qwen3-asr-flash").strip()
        self.api_key = _resolve_asr_api_key()
        try:
            self.timeout_s = max(3.0, min(60.0, float(os.environ.get("QWENDIVE_ASR_CLOUD_TIMEOUT", "12"))))
        except ValueError:
            self.timeout_s = 12.0
        self._prefer_chat_audio = False
        self.last_error = ""

    @property
    def ready(self) -> bool:
        return bool(self.api_key)

    @staticmethod
    def _encode_wav(audio_f32: np.ndarray, sample_rate: int = 16000) -> bytes:
        audio, sr = _resample_16k(audio_f32, sample_rate)
        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
        import io

        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def _post_transcriptions(self, wav_bytes: bytes) -> tuple[str, str]:
        boundary = "----QwenDiveASR7a3f2b"
        body = b"".join([
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="model"\r\n\r\n',
            self.model.encode(),
            b"\r\n",
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="file"; filename="edge.wav"\r\n',
            b"Content-Type: audio/wav\r\n\r\n",
            wav_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ])
        req = urllib.request.Request(
            f"{self.base_url}/audio/transcriptions",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return (data.get("text") or "").strip(), (data.get("language") or "zh")

    def _post_chat_input_audio(self, wav_bytes: bytes) -> tuple[str, str]:
        """Fallback for DashScope/multimodal endpoints serving `qwen3-asr-flash` on `/chat/completions`."""
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        payload = json.dumps({
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {"data": f"data:audio/wav;base64,{b64}", "format": "wav"},
                        }
                    ],
                }
            ],
            "temperature": 0.0,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        choices = data.get("choices") or []
        msg = (choices[0].get("message") or {}) if choices else {}
        content = msg.get("content", "")
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict)]
            content = "".join(parts)
        return str(content or "").strip(), "zh"

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        self.last_error = ""
        if not self.api_key:
            print("[ASR:cloud] no QWENDIVE_ASR_API_KEY/QWENDIVE_API_KEY/DASHSCOPE_API_KEY/OPENAI_API_KEY set; backend idle", flush=True)
            return ASRResult(engine=self.name)
        if is_partial and os.environ.get("QWENDIVE_ASR_STREAM_PARTIALS", "0") != "1":
            return ASRResult(engine=self.name)
        if not self.base_url.lower().startswith(("http://", "https://")):
            print(f"[ASR:cloud] invalid QWENDIVE_ASR_CLOUD_URL scheme: {self.base_url!r}", flush=True)
            return ASRResult(engine=self.name)
        wav_bytes = self._encode_wav(audio_f32, sample_rate)
        t0 = time.perf_counter()
        try:
            if self._prefer_chat_audio:
                text, lang = self._post_chat_input_audio(wav_bytes)
            else:
                try:
                    text, lang = self._post_transcriptions(wav_bytes)
                except urllib.error.HTTPError as he:
                    if he.code in (400, 404, 405):
                        # Automatically adapt to multimodal `/chat/completions` `input_audio` (e.g. DashScope qwen3-asr-flash)
                        text, lang = self._post_chat_input_audio(wav_bytes)
                        self._prefer_chat_audio = True
                    else:
                        raise
        except Exception as e:
            self.last_error = str(e)
            print(f"[ASR:cloud] transcription request failed: {e}", flush=True)
            return ASRResult(asr_ms=(time.perf_counter() - t0) * 1000.0, engine=self.name)
        asr_ms = (time.perf_counter() - t0) * 1000.0
        return ASRResult(text=text, lang=lang, asr_ms=asr_ms, engine=self.name)


class _SkeletonBackend(ASRBackend):
    """Reserved slot for next-gen open-source ASR (issue #8): code path + .env docs, weights not bundled."""

    pip_hint = ""

    @property
    def ready(self) -> bool:
        return False

    def transcribe(self, audio_f32: np.ndarray, sample_rate: int = 16000, is_partial: bool = False) -> ASRResult:
        raise RuntimeError(
            f"{self.name} backend is a reserved slot in this PR. Install & wire it up: {self.pip_hint}"
        )


class FunASRNanoBackend(_SkeletonBackend):
    """Fun-ASR-Nano (Alibaba LLM-speech architecture): better noise/code-switch generalization.

    Wire-up: `pip install funasr`, load `FunAudioLLM/Fun-ASR-Nano` via the funasr pipeline,
    feed 16k float32, return ASRResult. Kept as a documented .env switch slot for now.
    """

    name = "funasr"
    pip_hint = "pip install funasr && weights: FunAudioLLM/Fun-ASR-Nano (ModelScope)"


class FireRedASRBackend(_SkeletonBackend):
    """FireRedASR / FireRedASR2 (AED branch): industrial-grade Chinese CER,自带 VAD/标点.

    Wire-up: `pip install fireredasr`, load FireRedASR-AED-L, feed 16k float32.
    """

    name = "firered"
    pip_hint = "pip install fireredasr && weights: FireRedTeam/FireRedASR-AED-L"


_BACKEND_CLASSES = {
    "sherpa": SherpaSenseVoiceBackend,
    "faster-whisper": FasterWhisperBackend,
    "qwen3-asr": Qwen3ASRBackend,
    "cloud": CloudASRBackend,
    "funasr": FunASRNanoBackend,
    "firered": FireRedASRBackend,
}


def create_asr_backend(name: str | None = None, *, model_dir: Path | None = None) -> ASRBackend:
    """Factory used by the edge pipeline; unreadable backends degrade cleanly, never crash."""
    chosen = (name or resolve_backend_name()).strip().lower()
    cls = _BACKEND_CLASSES.get(chosen)
    if cls is None:
        print(f"[ASR] Unknown backend '{chosen}', using sherpa", flush=True)
        cls = _BACKEND_CLASSES["sherpa"]
    backend = cls(model_dir=model_dir) if cls is SherpaSenseVoiceBackend and model_dir is not None else cls()
    if not backend.ready and backend.name != "cloud":
        print(f"[ASR] Backend '{backend.name}' not ready (missing weights/deps); check scripts/download_models.py", flush=True)
    return backend