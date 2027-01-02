<h1 align="center"><img src="assets/hero.svg" width="100%" alt="QwenDive · 千跃"></h1>

<p align="center">
  <a href="https://github.com/SSS-Sunshine/QwenDive/releases"><img src="https://img.shields.io/github/downloads/SSS-Sunshine/QwenDive/total?style=flat-square&label=Downloads&color=0284C7" height="24" alt="Total Downloads"></a>
  <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8"><img src="assets/model-weights.svg" height="24" alt="Hugging Face · Qwen4-35B-A3B-FP8"></a>
  <a href="https://www.bilibili.com/video/BV19vSJz9ERh"><img src="assets/bilibili.svg" height="24" alt="Bilibili Demo"></a>
  <img src="assets/lang-en-active.svg" height="24" alt="English">
  <a href="README_zh.md"><img src="assets/lang-zh.svg" height="24" alt="简体中文"></a>
  <a href="README_ru.md"><img src="https://img.shields.io/badge/RU-%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-475569?labelColor=334155" height="24" alt="Русский"></a>
</p>

**QwenDive is a Windows copilot you can interrupt.** Press `Alt+D`, circle a button, and ask what it does. QwenDive shows an explanation beside it. While a task runs, you can correct the target, say stop, or queue the next step.

| Advantage | How it works |
| --- | --- |
| Talk while it works | On-device recognition keeps listening in Chinese and English with mid-sentence partial prefill, auto-scaling up to 8 parallel inference lanes (`QWENDIVE_MAX_LANES`), and shared cross-lane context (`SharedDuplexContext`), so you can ask new questions while another task acts or streams. |
| Windows power-user OS interface | High-level semantic primitives (`click_text` via built-in Windows WinRT OCR, `window_op`, `browser_op`, `system_op` / `ms-settings:*`), local Start Menu app discovery, dynamic per-app Windows skill playbooks, Alt+Tab-grade foreground activation, and UIPI detection with one-click UAC elevation — teaching unmodified open-weight VLMs to operate Windows reliably. |
| Skip the model for everyday actions | Windows handles shortcuts such as opening local apps/websites, Calculator keypad entry, volume, settings URIs, and scrolling locally. |
| Point to a control | Qwen4 combines 1080p video with the Windows UI Automation tree and native WinRT OCR word-span grounding. Video and control use separate WSS connections on one TCP port, 8151. |
| Continuous input & drag | Bounded keyboard/mouse holds, smooth drag, and relative mouse motion with automatic focus-loss, timeout, and emergency key release. |

**Feedback & regression harness** Right-click the orb or tray icon and open *Local Feedback* to record failures or spoken corrections, inspect recurring issue categories, and export sanitized drafts without raw user payloads. See [docs/DESKTOP_FEEDBACK_zh.md](docs/DESKTOP_FEEDBACK_zh.md).

**Privacy** The client starts asleep in the tray. When awake, it streams the screen to your gateway. Microphone audio stays on your PC unless you set `QWENDIVE_DEV_CAPTURE_MEDIA=1` to share raw diagnostics with your gateway. Model requests include transcripts, window and control details, speaker scores, and a summary of recent activity.

[Callout preview](assets/callout_preview.png) · [Architecture and benchmarks (Chinese)](docs/ARCHITECTURE.md) · [Multi-lane full-duplex](docs/FULL_DUPLEX.md) · [Multi-user beta hosting & portable client (Chinese)](docs/MULTI_USER_BETA_zh.md) · [Timed & relative input](docs/INPUT.md) · [MIT license](LICENSE)

## Free Beta Trial & Community Group (Zero-Setup Installers)

Want to try **QwenDive** without installing Python or renting a GPU? Download the pre-packaged installer from [**GitHub Releases (Latest)**](https://github.com/SSS-Sunshine/QwenDive/releases/latest) (bundles an isolated Python 3.11 runtime, on-device SenseVoice/Silero ONNX models, FFmpeg, 8-thread fast install & built-in auto-updater) and paste any **public rotating trial code** below on first launch — or click **⚙️ Advanced Settings** to use your own Alibaba Cloud DashScope / OpenAI-compatible API key.

- **Windows 10/11 (x64)**: Download `QwenDive-Beta-Setup-v*-Win64.exe` (8-thread turbo single-file wizard, no admin UAC required, auto-updates on future releases).
- **Ubuntu (x64, X11)**: Download `qwendive-beta_*_amd64.deb` (`sudo apt install ./qwendive-beta_*_amd64.deb`).
- **macOS 14+ (Apple Silicon)**: See the Releases page and [macOS guide](macos/qt/README.md) (standalone `.dmg` builder in `scripts/build_beta_macos.sh`).

### 🎫 Public Rotating Trial Codes (Valid until `2027-01-13`, Unlimited Usage)

> Codes rotate periodically; each code supports up to 4 concurrent devices and 3 parallel lanes. If one code's slots are full, try another below:
>
> | Slot | Public Trial Code | Valid Until | Quota |
> | :--- | :--- | :---: | :---: |
> | `pub-01` | `qd-pub-bJJ3zRBIxBOXnNEP` | `2027-01-13` | Unlimited during trial |
> | `pub-02` | `qd-pub-At-V8pXlY9vmaZre` | `2027-01-13` | Unlimited during trial |
> | `pub-03` | `qd-pub-x_ZrSBxvtRUll4FR` | `2027-01-13` | Unlimited during trial |
> | `pub-04` | `qd-pub-ZHlwkoC7_Sf-z65Y` | `2027-01-13` | Unlimited during trial |
> | `pub-05` | `qd-pub-QQkUKOs_2Ucskeqk` | `2027-01-13` | Unlimited during trial |

### ✉️ Continue Using / Contact & Community

- **Renewals, personal invite codes, or feedback**: email **[yangguang.sun@outlook.com](mailto:yangguang.sun@outlook.com)** (subject: `[QwenDive Trial]`);
- **QQ Community Group**: **`1135886453`** (scan or search the group number for updated trial codes and feedback):

<p align="center"><img src="assets/qq-group-qr.jpg" width="240" alt="QwenDive Open-Source Trial QQ Group 1135886453"></p>

## What's New in [v0.5.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.5.0)

- **Multi-User Hosted Gateway & Invite Code Control**: adds `server/access_control.py` and `server/beta_admin.py` (hot-reloaded `invites.json`, per-user invite codes with configurable expiry/daily quota/RPM/max devices/lanes, one-command unlimited mode & instant revocation); upgrades `server/gateway.py` (`v5.4.0`) to **32 concurrent sessions**, **16 in-flight VLM fair semaphore scheduling**, 128-connection pooling, idle session reclamation (`4408`), strict cross-user session/video isolation, plus `/api/beta/verify` and `/api/admin/*` endpoints.
- **Zero-Setup Cross-Platform Beta Packaging & Onboarding**: adds `client/beta_onboarding.py` first-run invite activation dialog and `~/.qwendive/.env` read-only install directory support; ships single-file Windows Setup `.exe` installer (`QwenDive-Beta-Setup-Win64.exe` with native console-free `QwenDive.exe` & `QwenDive配置中心.exe`), Ubuntu `.deb`/`.tar.gz` builder (`scripts/build_beta_ubuntu.sh`), relocatable Apple Silicon macOS `.dmg` builder (`scripts/build_beta_macos.sh`), and 3-OS GitHub Actions workflow template (`scripts/ci/build-beta-installers.yml`). See [docs/MULTI_USER_BETA_zh.md](docs/MULTI_USER_BETA_zh.md).

> Previous release highlights: [v0.4.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.4.0) (Visual Settings Center, Pluggable ASR/VAD, Server Neural TTS & macOS MLX/16:10 Accuracy) · [v0.3.1](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.1) (Save-As & Long-Horizon Reliability, macOS Local Mode & Ubuntu X11 Client) · [v0.3.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.0) (Zero-GPU Cloud APIs, BBox Circles & Self-Verification) · [v0.2.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.2.0) (Auto-8-Lane Full-Duplex & Windows OS Interface).

## Performance

In project tests, transcription took **80–240 ms** on a Windows laptop CPU. A warm 1080p planning step took **550–1,100 ms** on two 48 GB RTX 4090 GPUs. These are per-stage measurements. Network and task complexity also affect response time.

## Quick start

Clone the repository on both machines and run the following steps from the project root with Python 3.10–3.12.

```bash
git clone https://github.com/SSS-Sunshine/QwenDive.git
cd QwenDive
```

### Linux server

Install a Qwen4-compatible vLLM separately. The launcher loads weights from [Hugging Face](https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8) by default. Set `MODEL_PATH` to use a local copy.

```bash
cp .env.example .env
# Set a strong random QWENDIVE_TOKEN in .env
pip install -r requirements-server.txt
./server/scripts/serve_qwen4_vlm.sh 0,1 8145 2 32768
# Start the gateway in a second terminal from the repository root
./server/scripts/start_gateway.sh 8151 0.0.0.0
```

### Windows 10 / 11 · PowerShell

```powershell
Copy-Item .env.example .env
# In .env, replace YOUR_SERVER_HOST and set the same QWENDIVE_TOKEN
pip install -r requirements-client.txt
winget install Gyan.FFmpeg
python scripts/download_models.py
.\client\start_qwendive.bat
```

Click the tray icon to wake or sleep. Right-click for listening and approval settings; prefer not to edit `.env` by hand? Double-click `.\client\open_settings.bat` (or open **⚙️ Visual Settings Center** from the tray menu / console / `python -m client.settings_ui`) to pick presets, validate fields, and test connectivity cleanly. Press `Esc` to clear annotations or stop an action, or move the pointer to the top-left corner to stop.

On Windows, right-click the tray icon or floating orb and enable **Show QwenDive in screenshots and recordings** to record a demo. This also lets the vision model see the orb, annotations, console and update banner. The option defaults to off and persists across restarts.

### Zero-GPU Quick Start · Cloud API (Alibaba Cloud Bailian / DashScope & OpenAI-Compatible)

No GPU server? Point `.env` directly to DashScope (`qwen3.8-flash`, `qwen3-vl-plus`) or any OpenAI-compatible vision API and run everything on a single Windows machine:

```powershell
copy .env.example .env
# In .env, set:
#   QWENDIVE_SERVER=ws://127.0.0.1:8151/ws/skydive-native
#   QWENDIVE_VLLM_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
#   QWENDIVE_VLLM_MODEL=qwen3.8-flash
#   QWENDIVE_API_KEY=sk-your-dashscope-api-key
pip install -r requirements-client.txt -r requirements-server.txt
python scripts/download_models.py
.\server\scripts\start_gateway_win.bat   # Start local 0-GPU gateway
.\client\start_qwendive.bat              # Start tray client
```

### Pluggable Edge ASR / VAD Backends (`.env` switch, no code change)

The Windows client voice front-end used to be hard-wired to SenseVoice-Small int8 + Silero VAD.
It is now a pluggable backend layer (issue #8), switched entirely through `.env`:

| `QWENDIVE_ASR_BACKEND` | Engine | Hardware | Notes |
|---|---|---|---|
| `sherpa` (default) | SenseVoice-Small int8 (sherpa-onnx) | CPU, zero VRAM | ~40-140 ms/utterance, pure offline; keeps the `TECH_HOMOPHONE_MAP` homophone fixes as its private crutch |
| `faster-whisper` | faster-whisper `large-v3` (default) | CPU int8 or GPU fp16 | `QWENDIVE_WHISPER_MODEL_DIR` for a local snapshot; weights auto-download otherwise |
| `qwen3-asr` | Qwen3-ASR-0.6B / 1.7B | GPU (bf16) | Best Zh/En code-switching & tech vocabulary; needs isolated `pip install -U qwen-asr` env + weights (`huggingface-cli` / ModelScope, see `scripts/download_models.py` output) |
| `cloud` | OpenAI-compatible `/audio/transcriptions` (DashScope included) | none | Reuses `QWENDIVE_API_KEY`; zero-GPU users get high-accuracy ASR instantly |
| `funasr` / `firered` | Fun-ASR-Nano / FireRedASR2 | — | Reserved slots: code path + docs, weights not bundled yet |

```powershell
# Example: Qwen3-ASR on a local GPU
# .env:
#   QWENDIVE_ASR_BACKEND=qwen3-asr
#   QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B
#   QWENDIVE_QWEN3_ASR_DEVICE=cuda:0
python scripts/asr_backend_smoke.py --backend qwen3-asr --audio some_sample.wav   # verify before use
```

VAD is decoupled the same way: `QWENDIVE_VAD_BACKEND=silero` (default, 280 ms-class low latency,
tunable via `QWENDIVE_VAD_THRESHOLD` / `QWENDIVE_VAD_MIN_SILENCE`) or `energy` (dependency-free
RMS fallback). The adaptive voiceprint lock and AED gating work with every ASR backend.

### macOS 14+ · Apple Silicon (experimental)

```bash
cp .env.example .env
# In .env, replace YOUR_SERVER_HOST and set the same QWENDIVE_TOKEN
pip install -r requirements-macos.txt
python scripts/download_models.py
bash macos/qt/build.sh --native-only
python -m client.qwendive_app
```

The interface and voice flow match the Windows client. On first use, tick 仅画圈指路 (point only, no control) before waking it. See the [macOS guide](macos/qt/README.md) for permissions, differences and packaging.

## Acknowledgments

Qwen · vLLM · XGrammar · sherpa-onnx · SenseVoice · Silero VAD · 3D-Speaker · OpenAI Skydive · MiniSkydive · OpenSkydive · FlashCUA · Agent S2 · StructAgent

## Star History

<a href="https://star-history.com/#SSS-Sunshine/QwenDive&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
 </picture>
</a>
