#!/usr/bin/env python3
"""Smoke-test one pluggable ASR backend against a real audio sample (issue #8 acceptance).

Usage (run inside the venv that has the backend's deps):
    python scripts/asr_backend_smoke.py --backend sherpa --audio sample.wav
    QWENDIVE_WHISPER_MODEL_DIR=... python scripts/asr_backend_smoke.py --backend faster-whisper --audio sample.wav
    QWENDIVE_QWEN3_ASR_MODEL_DIR=... CUDA_VISIBLE_DEVICES=1 python scripts/asr_backend_smoke.py --backend qwen3-asr --audio sample.wav
    QWENDIVE_API_KEY=*** python scripts/asr_backend_smoke.py --backend cloud --audio sample.wav

Prints the backend engine, latency and transcript as JSON; exit code 0 = transcript non-empty.
"""
from __future__ import annotations

import argparse
import json
import sys
import wave
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))

import numpy as np

from asr_backends import create_asr_backend


def load_wav_16k_f32(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        raw = w.readframes(n)
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 2:
        audio = audio.reshape(-1, 2).mean(axis=1)
    if sr != 16000:
        n_out = int(round(len(audio) * 16000 / sr))
        audio = np.interp(np.linspace(0, len(audio), n_out, endpoint=False), np.arange(len(audio)), audio).astype(np.float32)
    return audio


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", required=True, choices=("sherpa", "faster-whisper", "qwen3-asr", "cloud", "funasr", "firered"))
    ap.add_argument("--audio", required=True)
    args = ap.parse_args()

    backend = create_asr_backend(args.backend)
    audio = load_wav_16k_f32(Path(args.audio))
    print(f"[smoke] backend={backend.name} ready={backend.ready} audio={args.audio} ({len(audio)/16000:.2f}s)", flush=True)
    res = backend.transcribe(audio, 16000, is_partial=False)
    out = {
        "backend": res.engine or backend.name,
        "ready": backend.ready,
        "lang": res.lang,
        "asr_ms": round(res.asr_ms, 1),
        "text": res.text,
        "segments": res.segments[:5],
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if res.text.strip() else 1


if __name__ == "__main__":
    sys.exit(main())