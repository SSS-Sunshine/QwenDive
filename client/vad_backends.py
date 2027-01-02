"""Pluggable VAD backends for the QwenDive edge voice front-end (issue #8, item 4).

Switch via `.env`:

    QWENDIVE_VAD_BACKEND=silero    # default: Silero VAD v5 ONNX, 280 ms-class low latency
    QWENDIVE_VAD_BACKEND=energy    # dependency-free RMS fallback (no ONNX needed)

Tunables (silero):
    QWENDIVE_VAD_THRESHOLD=0.48        # speech probability threshold
    QWENDIVE_VAD_MIN_SILENCE=0.25      # seconds of silence that end an utterance
    QWENDIVE_VAD_MIN_SPEECH=0.14       # seconds of speech that start one (0.064 on macOS)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

if __package__:
    from .config import MODELS_DIR, resolve_models_dir
else:
    from config import MODELS_DIR, resolve_models_dir

SILERO_PATH = MODELS_DIR / "silero_vad.onnx"

VAD_BACKENDS = ("silero", "energy")


class VADBackend:
    """Base interface: `ready` + `reset()` + `is_speech_frame(frame_512_f32) -> bool`."""

    name = "base"

    @property
    def ready(self) -> bool:
        return False

    def reset(self) -> None:
        pass

    def is_speech_frame(self, frame_512_f32: np.ndarray) -> bool:
        raise NotImplementedError


class SileroVADBackend(VADBackend):
    """Default: Silero VAD v5 via sherpa-onnx (CPU, ~1 ms/frame), same config as the old LocalSileroVAD."""

    name = "silero"

    def __init__(self, model_path: Path | None = None, sample_rate: int = 16000):
        self.model_path = Path(model_path or (resolve_models_dir() / "silero_vad.onnx"))
        self.sample_rate = sample_rate
        self._vad: Any = None
        self._init()

    def _init(self) -> None:
        if not (self.model_path.exists() and self.model_path.stat().st_size > 100_000):
            return
        try:
            import sherpa_onnx

            threshold = float(os.environ.get("QWENDIVE_VAD_THRESHOLD", "0.48"))
            min_silence = float(os.environ.get("QWENDIVE_VAD_MIN_SILENCE", "0.25"))
            min_speech = float(os.environ.get("QWENDIVE_VAD_MIN_SPEECH", "0.064" if sys.platform == "darwin" else "0.14"))
            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = str(self.model_path)
            cfg.silero_vad.threshold = threshold
            cfg.silero_vad.min_silence_duration = min_silence
            # The Mac loop starts an utterance on this signal alone, and a quick 停 lasts about 180 ms.
            cfg.silero_vad.min_speech_duration = min_speech
            cfg.silero_vad.window_size = 512
            cfg.sample_rate = self.sample_rate
            cfg.num_threads = 1
            cfg.provider = "cpu"
            self._vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=12.0)
        except Exception as e:
            print(f"[VAD:silero] init failed: {e}", flush=True)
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


class EnergyVADBackend(VADBackend):
    """Dependency-free RMS fallback with adaptive noise floor so steady fan/AC hum never traps VAD."""

    name = "energy"

    def __init__(self, threshold: float | None = None):
        self.threshold = float(
            threshold if threshold is not None else os.environ.get("QWENDIVE_VAD_ENERGY_THRESHOLD", "0.011")
        )
        self._noise_floor: float = 0.0
        self._ema_rms: float = 0.0
        self._steady_frames: int = 0

    @property
    def ready(self) -> bool:
        return True

    def reset(self) -> None:
        self._noise_floor = 0.0
        self._ema_rms = 0.0
        self._steady_frames = 0

    def is_speech_frame(self, frame_512_f32: np.ndarray) -> bool:
        rms = float(np.sqrt(np.mean(frame_512_f32 * frame_512_f32) + 1e-12))
        eff_gate = max(self.threshold, self._noise_floor * 1.65)
        is_speech = rms > eff_gate
        if not is_speech:
            self._steady_frames = 0
            if self._noise_floor <= 0.0:
                self._noise_floor = rms
            elif rms < self._noise_floor:
                self._noise_floor = self._noise_floor * 0.85 + rms * 0.15
            else:
                self._noise_floor = self._noise_floor * 0.95 + rms * 0.05
            self._ema_rms = rms
            return False

        # Steady flat-amplitude hum (fan/AC/mic-boost hiss) lacks speech modulation:
        # if RMS stays flat for ~0.8s, fold it into the ambient noise floor instead of hanging open.
        if self._ema_rms <= 0.0:
            self._ema_rms = rms
        else:
            self._ema_rms = self._ema_rms * 0.90 + rms * 0.10
        if abs(rms - self._ema_rms) <= max(0.004, self._ema_rms * 0.18):
            self._steady_frames += 1
            if self._steady_frames >= 25:
                self._noise_floor = max(self._noise_floor, min(0.15, self._ema_rms * 0.95))
                if rms <= max(self.threshold, self._noise_floor * 1.65):
                    return False
        else:
            self._steady_frames = 0
        return True


def create_vad_backend(name: str | None = None) -> VADBackend:
    """Factory: silero default, energy fallback; silero-not-ready degrades to energy automatically."""
    chosen = (name or os.environ.get("QWENDIVE_VAD_BACKEND") or "silero").strip().lower()
    if chosen not in VAD_BACKENDS:
        print(f"[VAD] Unknown QWENDIVE_VAD_BACKEND='{chosen}', using silero", flush=True)
        chosen = "silero"
    if chosen == "energy":
        return EnergyVADBackend()
    vad = SileroVADBackend()
    if not vad.ready:
        print("[VAD] silero_vad.onnx missing or sherpa-onnx unavailable; falling back to energy VAD", flush=True)
        return EnergyVADBackend()
    return vad