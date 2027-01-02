"""QwenDive P0 + P1 — Zero-Friction Adaptive Edge Audio Intelligence (0 KB/s voice WAN upload!):
  1. Silero VAD v5 (32 ms frames, 280 ms crisp end-of-speech, streaming mid-utterance partials)
  2. SenseVoice-Small int8 (`sherpa-onnx`, ~40-140 ms CPU):
       - Multilingual Zh/En/Yue/Ja/Ko ASR right on laptop CPU
       - Native Audio Event Detection (AED: BGM / Laughter / Cough / Applause) & Emotion (SER)
  3. Zero-Friction Adaptive 3-Zone Personal Voiceprint (`3dspeaker_campplus.onnx`, ~50 ms CPU):
       - NO manual 5-second recording required!
       - Silently self-calibrates owner's voiceprint from the first 2 verified real commands (EMA)
       - Flexible 3-zone gate (never rigidly locks out owner, blocks clear strangers/TV/roommates):
           * `score >= 0.48`        -> "owner" (confirmed owner + gentle EMA self-adaptation)
           * `0.30 <= score < 0.48` -> "uncertain" (passes to Qwen4 with stricter addressee hint)
           * `score < 0.30`         -> "stranger" (silently rejected locally in ~50 ms!)
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

if __package__:
    from .config import MODELS_DIR, PROFILE_DIR, SENSEVOICE_DIR
else:
    from config import MODELS_DIR, PROFILE_DIR, SENSEVOICE_DIR

SILERO_PATH = MODELS_DIR / "silero_vad.onnx"
CAMPPLUS_PATH = MODELS_DIR / "3dspeaker_campplus.onnx"

OWNER_VOICEPRINT_PATH = PROFILE_DIR / "owner_voiceprint.npy"

NON_SPEECH_AED = {"BGM", "Laughter", "Cough", "Applause", "Sneeze", "Cry"}

HALLUCINATION_EXACT = {
    "谢谢观看", "感谢观看", "请订阅", "字幕由", "谢谢大家", "thankyouforwatching",
}

# Common SenseVoice Chinese-English tech homophone fixes (observed in real sessions!)
TECH_HOMOPHONE_MAP: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"sky\s*代|斯凯代|思凯代|死开代", re.I), "Skydive"),
    (re.compile(r"qwen\s*代|千问代", re.I), "QwenDive"),
    (re.compile(r"ge\s*他\s*hub|给特哈布|给它哈布|git\s*哈布|给特\s*hub|基特哈布", re.I), "GitHub"),
    (re.compile(r"anti\s*gravity|ant\s*gravity|安\s*gravity", re.I), "Antigravity"),
    (re.compile(r"vs\s*扣的|vs\s*考的|v\s*s\s*code", re.I), "VS Code"),
    (re.compile(r"pyython|派森|拍森", re.I), "Python"),
    (re.compile(r"chorme|crome|克罗姆", re.I), "Chrome"),
    (re.compile(r"斯蒂姆|死蒂姆|司蒂姆", re.I), "Steam"),
    (re.compile(r"\bdot\s*pro\b", re.I), ".pro"),
    (re.compile(r"\bdot\s*com\b", re.I), ".com"),
    (re.compile(r"检锁", re.I), "检索"),
)


def normalize_tech_homophones(text: str) -> str:
    s = text
    for pat, repl in TECH_HOMOPHONE_MAP:
        s = pat.sub(repl, s)
    return s


@dataclass
class EdgeTranscript:
    text: str
    lang: str = "zh"
    emotion: str = "NEUTRAL"
    aed_tags: list[str] = field(default_factory=list)
    asr_ms: float = 0.0
    voiceprint_score: float | None = None
    voiceprint_zone: str = "uncalibrated"  # "uncalibrated" | "owner" | "uncertain" | "stranger"
    voiceprint_pass: bool = True
    voiceprint_ms: float = 0.0
    is_non_speech_event: bool = False
    embedding: np.ndarray | None = None


def parse_sensevoice_output(raw: str) -> tuple[str, str, str, list[str]]:
    tags = re.findall(r"<\|([^|]+)\|>", raw or "")
    clean = re.sub(r"<\|[^|]+\|>", "", raw or "").strip()
    lang = "zh"
    emotion = "NEUTRAL"
    aed: list[str] = []
    for t in tags:
        tl = t.lower()
        if tl in ("zh", "en", "yue", "ja", "ko", "nospeech"):
            lang = tl
        elif t.upper() in ("NEUTRAL", "HAPPY", "SAD", "ANGRY", "FEARFUL", "DISGUSTED", "SURPRISED", "EMO_UNKNOWN"):
            emotion = t.upper()
        elif t in ("Speech", "BGM", "Laughter", "Cough", "Applause", "Sneeze", "Cry", "Event_UNK"):
            aed.append(t)
    return clean, lang, emotion, aed


def is_junk_text(text: str) -> bool:
    cleaned = re.sub(r"[\W_]+", "", text).lower()
    if not cleaned:
        return True
    if re.search(r"(.)\1{4,}", cleaned):
        return True
    if len(cleaned) >= 4 and len(set(cleaned)) <= 1:
        return True
    return cleaned in HALLUCINATION_EXACT


class AdaptiveVoiceprintLock:
    """Zero-Friction Self-Learning 3-Zone Speaker Voiceprint (`3dspeaker_campplus.onnx`, ~50 ms CPU)."""

    def __init__(
        self,
        model_path: Path = CAMPPLUS_PATH,
        profile_path: Path = OWNER_VOICEPRINT_PATH,
        owner_threshold: float = 0.48,
        stranger_threshold: float = 0.30,
    ):
        self.model_path = model_path
        self.profile_path = profile_path
        self.owner_threshold = owner_threshold
        self.stranger_threshold = stranger_threshold
        self._lock = threading.Lock()
        self._extractor: Any = None
        self._owner_emb: np.ndarray | None = None
        self._seed_embs: list[np.ndarray] = []
        self._pending_embs: dict[str, np.ndarray] = {}
        self._pending_order: deque[str] = deque(maxlen=12)
        self.enabled: bool = True  # Flexible adaptive mode ON by default!
        self._samples_seen: int = 0
        self._init_model()
        self.load_profile()

    def _init_model(self) -> None:
        if not self.model_path.exists() or self.model_path.stat().st_size < 1_000_000:
            return
        try:
            import sherpa_onnx

            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(self.model_path),
                num_threads=2,
                debug=False,
                provider="cpu",
            )
            if cfg.validate():
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        except Exception as e:
            print(f"[Voiceprint] init skipped: {e}", flush=True)
            self._extractor = None

    @property
    def model_ready(self) -> bool:
        return self._extractor is not None

    @property
    def is_calibrated(self) -> bool:
        return self._owner_emb is not None

    @property
    def status_label(self) -> str:
        if __package__:
            from .i18n import tr
        else:
            from i18n import tr
        if not self.enabled:
            return tr("vp.paused")
        if self._owner_emb is not None:
            return tr("vp.locked", n=self._samples_seen)
        return tr("vp.learning", n=len(self._seed_embs))

    def load_profile(self) -> bool:
        if self.profile_path.exists():
            try:
                emb = np.load(str(self.profile_path)).astype(np.float32)
                norm = float(np.linalg.norm(emb))
                if norm > 1e-6:
                    self._owner_emb = emb / norm
                    self._samples_seen = max(self._samples_seen, 2)
                    return True
            except Exception:
                pass
        self._owner_emb = None
        return False

    def _save_profile(self) -> None:
        if self._owner_emb is None:
            return
        try:
            self.profile_path.parent.mkdir(parents=True, exist_ok=True)
            np.save(str(self.profile_path), self._owner_emb)
            os.chmod(self.profile_path, 0o600)
        except Exception:
            pass

    def compute_embedding(self, audio_f32: np.ndarray, sample_rate: int = 16000) -> tuple[np.ndarray | None, float]:
        if self._extractor is None or audio_f32.size < int(0.55 * sample_rate):
            return None, 0.0
        t0 = time.perf_counter()
        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(sample_rate, audio_f32.astype(np.float32))
            stream.input_finished()
            if not self._extractor.is_ready(stream):
                return None, (time.perf_counter() - t0) * 1000.0
            emb = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        norm = float(np.linalg.norm(emb))
        if norm < 1e-6:
            return None, (time.perf_counter() - t0) * 1000.0
        return emb / norm, (time.perf_counter() - t0) * 1000.0

    def stash_candidate(self, utt_id: str, emb: np.ndarray | None) -> None:
        """Keep candidate embedding briefly until server/shortcuts confirm this was a real owner command."""
        if emb is None:
            return
        with self._lock:
            self._pending_embs[utt_id] = emb
            self._pending_order.append(utt_id)
            while len(self._pending_embs) > 12:
                old = self._pending_order.popleft()
                self._pending_embs.pop(old, None)

    def confirm_owner_utterance(self, utt_id: str, emb: np.ndarray | None = None) -> bool:
        """Silently self-learn / EMA-refine owner voiceprint ONLY from verified real commands!"""
        if not self.enabled:
            return False
        with self._lock:
            vec = emb if emb is not None else self._pending_embs.pop(utt_id, None)
            if vec is None:
                return False
            if self._owner_emb is None:
                # Auto-calibrate cleanly after just 2 verified owner commands!
                self._seed_embs.append(vec)
                if len(self._seed_embs) >= 2:
                    mean_e = np.mean(np.stack(self._seed_embs, axis=0), axis=0).astype(np.float32)
                    mean_e /= max(1e-6, float(np.linalg.norm(mean_e)))
                    self._owner_emb = mean_e
                    self._samples_seen = len(self._seed_embs)
                    self._save_profile()
                    return True
                return False
            else:
                # Gentle EMA adaptation only when similarity is healthy (>= 0.45) so strangers never drift it!
                sim = float(np.dot(vec, self._owner_emb))
                if sim >= 0.45:
                    updated = (0.90 * self._owner_emb + 0.10 * vec).astype(np.float32)
                    updated /= max(1e-6, float(np.linalg.norm(updated)))
                    self._owner_emb = updated
                    self._samples_seen += 1
                    if self._samples_seen % 5 == 0:
                        self._save_profile()
                    return True
                return False

    def clear_profile(self) -> None:
        with self._lock:
            self._owner_emb = None
            self._seed_embs.clear()
            self._pending_embs.clear()
            self._samples_seen = 0
        try:
            if self.profile_path.exists():
                self.profile_path.unlink()
        except Exception:
            pass

    def evaluate(self, audio_f32: np.ndarray, sample_rate: int = 16000) -> tuple[bool, str, float | None, float, np.ndarray | None]:
        """Flexible 3-Zone Evaluation -> `(should_pass, zone, score, elapsed_ms, embedding)`."""
        if not self.enabled or self._extractor is None:
            return True, "disabled", None, 0.0, None
        # Ultra-short utterances (<0.55s, e.g. "停!") skip embedding to stay instant & never miss emergency stops
        if audio_f32.size < int(0.55 * sample_rate):
            return True, "short", None, 0.0, None

        emb, ms = self.compute_embedding(audio_f32, sample_rate)
        if emb is None:
            return True, "uncalibrated", None, ms, None

        if self._owner_emb is None:
            # Still auto-learning from first 2 verified commands -> pass & return emb for stashing!
            return True, "learning", None, ms, emb

        score = round(float(np.dot(emb, self._owner_emb)), 3)
        if score >= self.owner_threshold:
            return True, "owner", score, ms, emb
        if score >= self.stranger_threshold:
            # Soft middle zone: don't blindly lock out owner (e.g. leaning back / hoarse), pass with hint!
            return True, "uncertain", score, ms, emb
        return False, "stranger", score, ms, emb


class LocalSenseVoiceEngine:
    """On-Device Streaming ASR + AED + SER + Adaptive 3-Zone CAM++ Voiceprint.

    The ASR core is pluggable since issue #8: `QWENDIVE_ASR_BACKEND` selects
    `sherpa` (default SenseVoice-Small int8, zero-VRAM offline), `faster-whisper`,
    `qwen3-asr`, `cloud`, `funasr` or `firered` (see `client/asr_backends.py`).
    Voiceprint / AED gating stays engine-side and works with every backend.
    """

    def __init__(self, model_dir: Path = SENSEVOICE_DIR, backend: Any = None):
        self.model_dir = model_dir
        self._lock = threading.Lock()
        self.voiceprint = AdaptiveVoiceprintLock()
        self._fallback_sherpa: Any = None
        if backend is None:
            self.backend = self._build_backend(None)
        else:
            self.backend = backend

    def _build_backend(self, name: str | None = None) -> Any:
        # Lazy import: asr_backends imports parsing helpers from this module.
        if __package__:
            from .asr_backends import SherpaSenseVoiceBackend, create_asr_backend
        else:
            from asr_backends import SherpaSenseVoiceBackend, create_asr_backend

        backend = create_asr_backend(name=name, model_dir=self.model_dir)
        if getattr(backend, "name", "") != "sherpa":
            if self._fallback_sherpa is None:
                fb = SherpaSenseVoiceBackend(model_dir=self.model_dir)
                if fb.ready:
                    self._fallback_sherpa = fb
            if not backend.ready and self._fallback_sherpa is not None:
                print(
                    f"[ASR] Backend '{getattr(backend, 'name', '?')}' unavailable; falling back to offline sherpa",
                    flush=True,
                )
                return self._fallback_sherpa
        return backend

    def reload_backend(self, name: str | None = None) -> tuple[str, bool, str]:
        """Hot-reload ASR backend after Settings Center changes while preserving voiceprint state."""
        new_backend = self._build_backend(name)
        with self._lock:
            self.backend = new_backend
        bname = str(getattr(new_backend, "name", "sherpa"))
        ready = bool(getattr(new_backend, "ready", False))
        detail = bname if ready else f"{bname} (unavailable)"
        return bname, ready, detail

    @property
    def engine_name(self) -> str:
        return str(getattr(self.backend, "name", "sherpa"))

    @property
    def ready(self) -> bool:
        return bool(self.backend.ready or (self._fallback_sherpa is not None and self._fallback_sherpa.ready))

    def transcribe_and_verify(
        self,
        audio_f32: np.ndarray,
        sample_rate: int = 16000,
        is_partial: bool = False,
    ) -> EdgeTranscript:
        with self._lock:
            backend = self.backend
            fallback = self._fallback_sherpa
        if (not backend.ready and (fallback is None or not fallback.ready)) or audio_f32.size < 2400:
            return EdgeTranscript(text="")

        vp_pass, vp_zone, vp_score, vp_ms, emb = (True, "partial", None, 0.0, None)
        if not is_partial:
            vp_pass, vp_zone, vp_score, vp_ms, emb = self.voiceprint.evaluate(audio_f32, sample_rate)

        # Keep fast local sherpa streaming partials (e.g. instant mid-sentence "stop"!) even when final ASR is cloud/whisper
        if is_partial and getattr(backend, "name", "") != "sherpa" and fallback is not None and fallback.ready:
            res = fallback.transcribe(audio_f32, sample_rate, is_partial=True)
        else:
            res = backend.transcribe(audio_f32, sample_rate, is_partial=is_partial)
            # Runtime safety net: if cloud ASR hits a network/auth error, fall back to offline sherpa for this turn!
            if (
                not is_partial
                and not res.text
                and getattr(backend, "last_error", "")
                and fallback is not None
                and fallback.ready
            ):
                res = fallback.transcribe(audio_f32, sample_rate, is_partial=False)
        clean = res.text
        lang = res.lang
        emotion = res.emotion
        aed = res.aed_tags

        non_speech = lang == "nospeech" or (
            any(e in NON_SPEECH_AED for e in aed) and len(re.sub(r"[\W_]+", "", clean)) <= 4
        )
        if is_junk_text(clean):
            clean = ""

        return EdgeTranscript(
            text=clean,
            lang=lang,
            emotion=emotion,
            aed_tags=aed,
            asr_ms=res.asr_ms,
            voiceprint_score=vp_score,
            voiceprint_zone=vp_zone,
            voiceprint_pass=vp_pass,
            voiceprint_ms=vp_ms,
            is_non_speech_event=non_speech,
            embedding=emb,
        )


class LocalSileroVAD:
    """Lightweight local Silero VAD v5 wrapper."""

    def __init__(self, model_path: Path = SILERO_PATH, sample_rate: int = 16000, threshold: float = 0.48):
        self.sample_rate = sample_rate
        self._vad: Any = None
        if model_path.exists() and model_path.stat().st_size > 100_000:
            try:
                import sherpa_onnx

                cfg = sherpa_onnx.VadModelConfig()
                cfg.silero_vad.model = str(model_path)
                cfg.silero_vad.threshold = threshold
                cfg.silero_vad.min_silence_duration = 0.25
                # The Mac loop starts an utterance on this signal alone, and a quick 停 lasts about 180 ms.
                cfg.silero_vad.min_speech_duration = 0.064 if sys.platform == "darwin" else 0.14
                cfg.silero_vad.window_size = 512
                cfg.sample_rate = sample_rate
                cfg.num_threads = 1
                cfg.provider = "cpu"
                self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=12.0)
            except Exception:
                self._vad = None

    @property
    def ready(self) -> bool:
        return self._vad is not None

    def reset(self) -> None:
        if self._vad is not None:
            self._vad.reset()

    def is_speech_frame(self, frame_512_f32: np.ndarray) -> bool:
        if self._vad is None:
            return float(np.sqrt(np.mean(frame_512_f32 * frame_512_f32) + 1e-12)) > 0.011
        self._vad.accept_waveform(frame_512_f32)
        while not self._vad.empty():
            self._vad.pop()
        return bool(self._vad.is_speech_detected())
