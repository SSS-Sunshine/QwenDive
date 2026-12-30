# QwenDive Mobile — No-Root Android Client (GLM-Phone Workflow)

A native **No-Root Android 11+ (API 30+)** client for QwenDive modeled after the **GLM-Phone / Open-AutoGLM** perception-planning-action loop, connecting directly to the same **QwenDive-Gateway (`:8151`)** and **Qwen4-35B-A3B-FP8** backend used by Windows, Ubuntu, and macOS clients.

## Architecture (Zero Root, Zero ADB Cable Required)

| Capability | Desktop (Win/Linux/Mac) | Android No-Root (`android/`) |
| :--- | :--- | :--- |
| **Screen Observation** | `ffmpeg gdigrab` / `mss` / `CGWindow` | Android 11+ `AccessibilityService.takeScreenshot()` (no repeated `MediaProjection` nag) |
| **UI Tree Grounding** | Windows UIA / AT-SPI / AXUI | `AccessibilityNodeInfo` tree → normalized `[0..1000]` `uia` nodes (`u1..u60`) |
| **Touch & Navigation** | `SendInput` / `xdotool` | `AccessibilityService.dispatchGesture()` (`click`, `double_click`, `long_press`, `swipe`) + `performGlobalAction()` (`back`, `home`, `recents`, `notifications`, `quick_settings`) |
| **Unicode Text Input** | Clipboard + `SendInput` | Direct `ACTION_SET_TEXT` with automatic `Clipboard + ACTION_PASTE` fallback + `ACTION_IME_ENTER` (no ADBKeyboard needed) |
| **App Launching** | Start Menu / Taskbar catalog | Dynamic `PackageManager` launcher index + general English phonetic matching (`AppCatalog.kt`) |
| **Safety Checkpoints** | Approval Bar | **GLM-Phone `take_over` Human-in-the-Loop Bar** (pauses on login / payment / SMS OTP / CAPTCHA until user taps **Resume** or says *"Done / 好了"*) |
| **Overlay & Voice** | PyQt5 Orb + SenseVoice | Floating Orb + Dark Pill + Red-Circle `OverlayCanvasView` + Built-in SpeechRecognizer (English default, Page-1 `🌐 中文 / 🌐 EN` toggle) |

## Quick Setup on Phone (3 No-Root Steps)

1. Install the APK (from GitHub Actions artifact **`QwenDive-Android-NoRoot-APK`** or build locally).
2. Open **QwenDive**, enter your **Gateway URL** (`wss://<host>:8151/ws/skydive-native`) and **Beta Invite Code / Token**, and tap **🔍 Verify Code**.
3. Enable the 3 standard No-Root permissions right from Page 1:
   - **Accessibility Service** (`QwenDive No-Root Co-Pilot`)
   - **Display Over Other Apps** (Floating Orb & Red Circle overlay)
   - **Microphone** (Voice commands; quick text command box also works without mic)
4. Tap **🎙️ Wake QwenDive (Show Orb)** and speak or type commands over any app!

## Build Locally

```bash
cd android
gradle testDebugUnitTest assembleDebug
# APK output: android/app/build/outputs/apk/debug/app-debug.apk
```
