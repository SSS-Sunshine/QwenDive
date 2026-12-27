# Contributing to QwenDive

Thank you for your interest in contributing to **QwenDive**!

## Development & Testing

Run the unit test suite from the repository root (Python 3.10–3.12):

```bash
python -m unittest discover -s tests -v
```

- Windows client, gesture executor, and workflow approval tests run with `requirements-client.txt` installed (no live desktop input is emitted during tests).
- Gateway protocol tests (`tests/test_batch_timeout.py`) run when `requirements-server.txt` is installed.

## Pull Request Guidelines

1. Keep changes focused and modular; avoid adding heavy third-party dependencies unless clearly justified.
2. Add or update unit tests in `tests/` for new actions, protocol changes, or bug fixes.
3. Update `README.md`, `README_zh.md`, or `docs/` when changing user-facing behavior or action schemas.

## Cross-Platform Roadmap (macOS / Linux Client)

The server (`server/gateway.py` + `vLLM`) is cross-platform. Community contributions for a macOS client adapter are welcome — the four Windows-specific layers to abstract/replace are:

- Input injection: `Win32 SendInput` -> `Quartz CGEvent` (Accessibility permission)
- Control tree inspection: `COM UIAutomation` -> `AXUIElement`
- Speech synthesis: `SAPI5` -> `AVSpeechSynthesizer` or edge ONNX TTS
- Screen capture: Windows BitBlt / capture -> `ScreenCaptureKit`
