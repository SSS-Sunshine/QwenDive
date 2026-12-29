#!/usr/bin/env python3
"""Download QwenDive edge ONNX models into `client/models/`:
  1. Silero VAD v5 (`silero_vad.onnx`, ~630 KB)
  2. SenseVoice-Small int8 (`sense-voice-int8/model.int8.onnx` + `tokens.txt`, ~228 MB)
  3. 3D-Speaker CAM++ Voiceprint (`3dspeaker_campplus.onnx`, ~27 MB)
"""
from __future__ import annotations

import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

# Direct script execution places scripts/ on sys.path instead of the repository root.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from client.config import MODELS_DIR, SENSEVOICE_DIR

SILERO_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
SENSEVOICE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"
)
# Note: upstream k2-fsa release tag intentionally uses `speaker-recongition-models`
CAMPPLUS_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
)


def _download(url: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    print(f"[Download] {url}\n        -> {dst}")

    def _progress(block_num: int, block_size: int, total_size: int) -> None:
        if total_size <= 0:
            return
        done = min(block_num * block_size, total_size)
        pct = done * 100.0 / total_size
        print(f"\r  {done / 1e6:6.1f} / {total_size / 1e6:6.1f} MB ({pct:5.1f}%)", end="", flush=True)

    urllib.request.urlretrieve(url, tmp, reporthook=_progress)
    print()
    tmp.replace(dst)


def _backend_weight_guidance() -> None:
    """Print download commands for the ASR backend selected via QWENDIVE_ASR_BACKEND (issue #8).

    The sherpa/SenseVoice + Silero + CAM++ ONNX models above are the zero-VRAM default and
    need nothing else. Heavier backends are opt-in:
      - faster-whisper: weights auto-download on first run from HF Hub (or set
        QWENDIVE_WHISPER_MODEL_DIR to a local snapshot). No manual step needed.
      - qwen3-asr: ~3.5 GB for 1.7B (or ~1.2 GB for 0.6B). Either let it auto-fetch:
          huggingface-cli download Qwen/Qwen3-ASR-1.7B --local-dir client/models/Qwen3-ASR-1.7B
        or use the domestic ModelScope mirror:
          modelscope download --model Qwen/Qwen3-ASR-1.7B --local_dir client/models/Qwen3-ASR-1.7B
        then set QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B in .env.
        Runtime needs the isolated `qwen-asr` package env: pip install -U qwen-asr
      - cloud: no local weights; just set QWENDIVE_API_KEY (DashScope/OpenAI-compatible).
      - funasr / firered: reserved slots, see client/asr_backends.py for wire-up hints.
    """
    import os

    backend = (os.environ.get("QWENDIVE_ASR_BACKEND") or "sherpa").strip().lower()
    if backend == "sherpa":
        return
    print(f"\n[ASR backend] QWENDIVE_ASR_BACKEND={backend}")
    if backend == "qwen3-asr":
        print("  Weights (pick one):")
        print("    huggingface-cli download Qwen/Qwen3-ASR-1.7B --local-dir client/models/Qwen3-ASR-1.7B")
        print("    modelscope download --model Qwen/Qwen3-ASR-1.7B --local_dir client/models/Qwen3-ASR-1.7B  # domestic mirror")
        print("  Then in .env: QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B")
        print("  Runtime: pip install -U qwen-asr  (isolated env recommended)")
    elif backend == "faster-whisper":
        print("  Weights auto-download on first run (QWENDIVE_WHISPER_MODEL=large-v3 by default).")
        print("  Offline/local snapshot: set QWENDIVE_WHISPER_MODEL_DIR in .env.")
        print("  Runtime: pip install faster-whisper")
    elif backend == "cloud":
        print("  No weights. Set QWENDIVE_API_KEY (or DASHSCOPE_API_KEY/OPENAI_API_KEY) in .env.")
        print("  Optional: QWENDIVE_ASR_CLOUD_URL / QWENDIVE_ASR_CLOUD_MODEL (default DashScope compatible-mode + qwen3-asr-flash).")
    else:
        print(f"  Reserved slot: see client/asr_backends.py ({backend} wire-up hints).")


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    SENSEVOICE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Silero VAD v5
    silero_dst = MODELS_DIR / "silero_vad.onnx"
    if not silero_dst.exists() or silero_dst.stat().st_size < 100_000:
        _download(SILERO_URL, silero_dst)
    else:
        print(f"[Skip] Already present: {silero_dst}")

    # 2. 3D-Speaker CAM++ Voiceprint
    campplus_dst = MODELS_DIR / "3dspeaker_campplus.onnx"
    if not campplus_dst.exists() or campplus_dst.stat().st_size < 10_000_000:
        _download(CAMPPLUS_URL, campplus_dst)
    else:
        print(f"[Skip] Already present: {campplus_dst}")

    # 3. SenseVoice-Small int8
    sv_model = SENSEVOICE_DIR / "model.int8.onnx"
    sv_tokens = SENSEVOICE_DIR / "tokens.txt"
    if not (sv_model.exists() and sv_tokens.exists() and sv_tokens.stat().st_size and sv_model.stat().st_size > 100_000_000):
        archive = MODELS_DIR / "sense-voice-int8.tar.bz2"
        _download(SENSEVOICE_URL, archive)
        print(f"[Extract] {archive} -> {SENSEVOICE_DIR}")
        with tarfile.open(archive, "r:bz2") as tf:
            for member in tf.getmembers():
                base = Path(member.name).name
                if base in ("model.int8.onnx", "tokens.txt") and member.isfile():
                    src_f = tf.extractfile(member)
                    if src_f is not None:
                        with open(SENSEVOICE_DIR / base, "wb") as out_f:
                            shutil.copyfileobj(src_f, out_f)
        if not all(path.is_file() and path.stat().st_size for path in (sv_model, sv_tokens)):
            raise RuntimeError(f"Missing SenseVoice model or tokens in {archive}")
        archive.unlink(missing_ok=True)
    else:
        print(f"[Skip] Already present: {sv_model}")

    print("\n[OK] All QwenDive edge ONNX models are ready in:", MODELS_DIR)
    _backend_weight_guidance()


if __name__ == "__main__":
    main()
