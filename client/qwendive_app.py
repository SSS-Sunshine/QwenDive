"""QwenDive (千跃) v1.0 — Full-Duplex Edge-Speech + Vision + UIA Desktop Co-Pilot powered by Qwen4-35B.

All 6 Architectural Pillars Integrated:
  [P0.1] On-Device Streaming SenseVoice-Small int8 + Silero VAD v5 (~20-45 ms CPU, 0 KB/s voice WAN, native AED/SER!)
  [P0.2] Zero-LLM Local Everyday Shortcuts (<20 ms local OS actions without touching WAN/35B)
  [P1.1] 5-Second Personal Voiceprint Lock (CAM++ 3D-Speaker ONNX, ~15 ms CPU, blocks strangers/TV/roommates!)
  [P1.2] Vision + Windows Native UI Automation (UIA) Control Tree Fusion (exact clickable coordinates!)
  [P2.1] Fast Mode vs Planning Mode + Non-Blocking Background Sub-Tasks (safe local Shell/CLI!)
  [P2.2] Bidirectional User-and-Agent Screen Draw Mode (Alt+D draw red ink -> composite onto frame -> Qwen4!)
  [P2.3] Persistent Local SQLite Episodic Computer Memory (~/.qwendive/memory.db, time-range & keyword recall!)
  + Privacy-First Tray Standby Default (OS mic handle CLOSED & ffmpeg OFF until woken) + Zero-Drift 1:1 Skydive UI!
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import ctypes.wintypes as wt
import glob
import html
import io
import json
import math
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = not IS_WIN and not IS_MAC
# Start the Mac launcher before importing modules that open per-user storage.
if __name__ == "__main__" and IS_MAC:
    if not __package__:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from macos.qt.launch import main as launch
    launch()
    raise SystemExit

import numpy as np
try:
    import sounddevice as sd
    _SD_IMPORT_ERR = ""
except Exception as _sd_exc:
    sd = None  # type: ignore[assignment]
    _SD_IMPORT_ERR = str(_sd_exc)
import websockets
from PIL import Image, ImageDraw, ImageGrab
from PyQt5 import QtCore, QtGui, QtWidgets

# Support launching directly (`python qwendive_app.py`) or as module (`python -m client.qwendive_app`)
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

# Apply --models-dir / --max-lanes BEFORE importing config/edge_audio (critical for UAC elevated relaunch!)
for _i, _arg in enumerate(sys.argv[1:], 1):
    if _arg == "--models-dir" and _i + 1 < len(sys.argv):
        os.environ["QWENDIVE_MODELS_DIR"] = sys.argv[_i + 1]
    elif _arg.startswith("--models-dir="):
        os.environ["QWENDIVE_MODELS_DIR"] = _arg.split("=", 1)[1]
    elif _arg == "--max-lanes" and _i + 1 < len(sys.argv):
        os.environ["QWENDIVE_MAX_LANES"] = sys.argv[_i + 1]
    elif _arg.startswith("--max-lanes="):
        os.environ["QWENDIVE_MAX_LANES"] = _arg.split("=", 1)[1]

# Under pythonw.exe (e.g. UAC elevated launch), sys.stdout/stderr are None — redirect safely to ~/.qwendive/client.log
_CLIENT_LOG_PATH = Path.home() / ".qwendive" / "client.log"


def _private_opener(path: str, flags: int) -> int:
    fd = os.open(path, flags, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    return fd


def _append_client_log(line: str) -> None:
    try:
        _CLIENT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(_CLIENT_LOG_PATH, "a", encoding="utf-8", opener=_private_opener) as fh:
            fh.write(f"[{ts}] {line}\n")
    except Exception:
        pass


if sys.stdout is None or sys.stderr is None:
    try:
        _CLIENT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        _log_f = open(_CLIENT_LOG_PATH, "a", encoding="utf-8", buffering=1, opener=_private_opener)
        if sys.stdout is None:
            sys.stdout = _log_f
        if sys.stderr is None:
            sys.stderr = _log_f
    except Exception:
        pass

_ORIG_EXCEPTHOOK = sys.excepthook


def _qwendive_excepthook(exc_type, exc_value, exc_tb):
    import traceback

    _append_client_log("UNCAUGHT EXCEPTION:\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    try:
        _ORIG_EXCEPTHOOK(exc_type, exc_value, exc_tb)
    except Exception:
        pass


sys.excepthook = _qwendive_excepthook

from gestures import GESTURES, MAX_BATCH_MS, MAX_COORD, Gestures, duration_ms
from edge_audio import EdgeTranscript, LocalSenseVoiceEngine, LocalSileroVAD
from tls_pinning import make_ssl_context as _make_tls_ctx, resolve_pinned_cert_sha256, verify_ws_cert_pin
from vad_backends import create_vad_backend
from local_shortcuts import installed_apps, launch_known_app, launch_local_app, prewarm_app_catalog, try_execute_local_shortcut, parse_open_request
from feedback import FeedbackStore, feedback_signal, command_after_feedback
from feedback_ui import FeedbackDialog
from env_config import GATEWAY_ONLY_KEYS, needs_invite_onboarding, save_env_file
from config import dev_capture_media_enabled
if __package__:
    from .beta_onboarding import BetaInviteDialog
    from .settings_ui import SettingsDialog
    from .ui_theme import (
        FONT_BODY,
        FONT_CAPTION,
        FONT_TITLE,
        FONT_UI,
        UI_FONT_FAMILY,
        apply_app_font,
        apply_win11_dark_frame as _apply_win11_dark_frame,
    )
    from .version import APP_VERSION
    from .i18n import get_lang, subscribe_lang, toggle_lang, tr
else:
    from beta_onboarding import BetaInviteDialog
    from settings_ui import SettingsDialog
    from ui_theme import (
        FONT_BODY,
        FONT_CAPTION,
        FONT_TITLE,
        FONT_UI,
        UI_FONT_FAMILY,
        apply_app_font,
        apply_win11_dark_frame as _apply_win11_dark_frame,
    )
    from version import APP_VERSION
    from i18n import get_lang, subscribe_lang, toggle_lang, tr
from auto_updater import AutoUpdateMonitor, apply_downloaded_update
from stop_intent import is_stop_intent
from clause_coalescer import (
    MAX_COALESCE_MERGES,
    MAX_SPEECH_EXTENDED_HOLD_S,
    is_incomplete_clause,
    resolve_coalesce_ms,
    stitch_clauses,
)
from memory_store import LocalMemoryStore
from subtask_runner import BackgroundSubtaskRunner
from uia_inspector import extract_foreground_uia, click_uia_target, match_uia_by_text, normalize_control_text, verify_uia_focus
from grounding import has_keypad


class _NullScreenOCR:
    """Safe cross-platform OCR no-op shim for Linux/non-Windows runtimes."""

    def find_text(self, *_args: Any, **_kwargs: Any) -> Any:
        return None

    def close(self) -> None:
        pass

    def _ensure_started(self) -> None:
        pass


if IS_WIN:
    from win_ocr import WIN_OCR
else:
    try:
        from win_ocr import WIN_OCR
    except ImportError:
        WIN_OCR = _NullScreenOCR()  # type: ignore[assignment]
from win_os_interface import (
    _get_clipboard_text,
    _set_clipboard_text,
    check_file_artifact,
    execute_browser_op,
    execute_system_op,
    execute_window_op,
    expand_dialog_path_text,
    get_standard_user_dirs,
    is_desktop_or_shell_hwnd,
    is_shutdown_dialog_hwnd,
    score_window_candidate,
)

# ---- 64-Bit Safe Win32 DPI-Aware + Screen Exclusion + Fast BitBlt + Direct Unicode Input ----
if IS_MAC:
    import mac_desktop as mac
    from mac_desktop import user32
elif IS_LINUX:
    import linux_x11 as _lx
    user32 = None
    gdi32 = None
    kernel32 = None
else:
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    try:
        kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        kernel32.OpenProcess.restype = wt.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
    except Exception:
        pass
WDA_EXCLUDEFROMCAPTURE = 0x00000011

if user32 is not None:
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
_EXTENDED_VKS: frozenset[int] = frozenset({
    0x21, 0x22, 0x23, 0x24,  # PgUp, PgDn, End, Home
    0x25, 0x26, 0x27, 0x28,  # Arrow keys
    0x2C, 0x2D, 0x2E,        # PrintScreen, Insert, Delete
    0x5B, 0x5C, 0x5D,        # LWin, RWin, Apps
    0x6F, 0x90, 0xA3, 0xA5,  # NumpadDiv, NumLock, RCtrl, RAlt
})
_HEAD_UNIT_HWNDS: set[int] = set()

VK_MAP: dict[str, int] = {
    "backspace": 0x08, "bs": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "lctrl": 0x11, "rctrl": 0x11,
    "alt": 0x12, "menu": 0x12, "option": 0x12,
    "pause": 0x13, "capslock": 0x14,
    "esc": 0x1B, "escape": 0x1B, "space": 0x20, "spacebar": 0x20,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "end": 0x23, "home": 0x24,
    "left": 0x25, "arrowleft": 0x25, "up": 0x26, "arrowup": 0x26,
    "right": 0x27, "arrowright": 0x27, "down": 0x28, "arrowdown": 0x28,
    "printscreen": 0x2C, "prtsc": 0x2C, "snapshot": 0x2C,
    "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "super": 0x5B, "meta": 0x5B, "cmd": 0x5B, "command": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "numlock": 0x90, "scrolllock": 0x91,
    "semicolon": 0xBA, ";": 0xBA, "plus": 0xBB, "equal": 0xBB, "+": 0xBB, "=": 0xBB,
    "comma": 0xBC, ",": 0xBC, "minus": 0xBD, "-": 0xBD, "period": 0xBE, ".": 0xBE,
    "slash": 0xBF, "/": 0xBF, "backtick": 0xC0, "`": 0xC0,
    "bracketleft": 0xDB, "[": 0xDB, "backslash": 0xDC, "\\": 0xDC,
    "bracketright": 0xDD, "]": 0xDD, "quote": 0xDE, "'": 0xDE,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK_MAP[_c] = ord(_c.upper())

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
        ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]


def _capture_ui_enabled() -> bool:
    return QtCore.QSettings("QwenDive", "Desktop").value("capture/showUi", False, type=bool)


def exclude_hwnd_from_capture(hwnd: int) -> None:
    try:
        affinity = 0 if _capture_ui_enabled() else WDA_EXCLUDEFROMCAPTURE
        user32.SetWindowDisplayAffinity(wt.HWND(hwnd), wt.DWORD(affinity))
    except Exception:
        pass


def _register_head_unit_hwnd(hwnd: int) -> None:
    """Register QwenDive's floating head-unit HWND and enforce WS_EX_NOACTIVATE on Windows."""
    if not IS_WIN or not isinstance(hwnd, int) or hwnd <= 0:
        return
    _HEAD_UNIT_HWNDS.add(hwnd)
    try:
        ex = int(user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE))
        if not (ex & WS_EX_NOACTIVATE):
            user32.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, ex | WS_EX_NOACTIVATE)
    except Exception:
        pass


_CONSOLE_HWNDS: set[int] = set()
_TERMINAL_PROCS: frozenset[str] = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe",
    "conhost.exe", "mintty.exe", "putty.exe", "alacritty.exe", "wezterm-gui.exe",
})


def _register_console_hwnd(hwnd: int) -> None:
    if not IS_WIN or not hwnd:
        return
    _CONSOLE_HWNDS.add(int(hwnd))


def _minimize_visible_console_if_needed() -> bool:
    """Auto-minimize QwenDive's own Console before executing desktop GUI actions (including voice commands)
    so it never blocks underlying windows or steals clicks/focus."""
    if not IS_WIN or not _CONSOLE_HWNDS or user32 is None:
        return False
    SW_MINIMIZE = 6
    minimized = False
    for hwnd in list(_CONSOLE_HWNDS):
        try:
            if not user32.IsWindow(wt.HWND(hwnd)):
                _CONSOLE_HWNDS.discard(hwnd)
                continue
            if user32.IsWindowVisible(wt.HWND(hwnd)) and not user32.IsIconic(wt.HWND(hwnd)):
                user32.ShowWindow(wt.HWND(hwnd), SW_MINIMIZE)
                minimized = True
        except Exception:
            pass
    if minimized:
        time.sleep(0.08)
    return minimized


def _ensure_target_window_active(tgt_hwnd: int) -> bool:
    """Activate an inactive background application window BEFORE clicking it so Windows/Chromium/Qt/Electron
    does not swallow the first WM_LBUTTONDOWN as a focus-only WM_MOUSEACTIVATE."""
    if not IS_WIN or not isinstance(tgt_hwnd, int) or tgt_hwnd <= 0 or user32 is None:
        return False
    try:
        if not user32.IsWindow(wt.HWND(tgt_hwnd)):
            return False
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(wt.HWND(tgt_hwnd), ctypes.byref(pid))
        if pid.value == os.getpid():
            return False
        blocked_d, _ = is_desktop_or_shell_hwnd(tgt_hwnd, user32)
        if blocked_d:
            return False
        if _same_process_foreground(tgt_hwnd):
            return False
        if _activate_hwnd(tgt_hwnd):
            time.sleep(0.06)
            return True
    except Exception:
        pass
    return False


def _is_terminal_foreground() -> bool:
    if not IS_WIN or user32 is None:
        return False
    try:
        fg = user32.GetForegroundWindow()
        if not isinstance(fg, int) or fg <= 0:
            return False
        return _get_proc_name_for_hwnd(fg).lower() in _TERMINAL_PROCS
    except Exception:
        return False


def _has_clipboard_unicode_text() -> bool:
    if not IS_WIN or user32 is None:
        return False
    try:
        return bool(user32.IsClipboardFormatAvailable(13))  # CF_UNICODETEXT
    except Exception:
        return False


def _type_via_clipboard_paste(text: str, check: Callable[[], None] | None = None) -> bool:
    """Reliable clipboard-preserving Ctrl+V paste for WebView2/Electron/Chromium/Qt rich editors on Windows.
    KEYEVENTF_UNICODE is frequently dropped for CJK/multi-char text in modern web editors; Ctrl+V succeeds universally."""
    if not IS_WIN or not text:
        return False
    had_text = _has_clipboard_unicode_text()
    prev_text = _get_clipboard_text(max_chars=65536) if had_text else None
    if not _set_clipboard_text(text):
        return False
    try:
        time.sleep(0.025)
        if check:
            check()
        press_hotkey(["ctrl", "v"])
        time.sleep(0.06)
        return True
    finally:
        if prev_text is not None:
            try:
                _set_clipboard_text(prev_text)
            except Exception:
                pass


class _HeadUnitClickThrough:
    """Temporarily make QwenDive's floating orb click-through during automated input batches.

    Prevents automated clicks near top-center (e.g. browser address bars or fullscreen toolbars)
    from hitting QwenDive's own invisible-to-VLM floating pill and stealing foreground focus.
    """

    def __init__(self) -> None:
        self._saved: list[tuple[int, int]] = []

    def __enter__(self):
        if not IS_WIN or not _HEAD_UNIT_HWNDS:
            return self
        for hwnd in list(_HEAD_UNIT_HWNDS):
            try:
                if not user32.IsWindow(wt.HWND(hwnd)):
                    _HEAD_UNIT_HWNDS.discard(hwnd)
                    continue
                ex = int(user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE))
                new_ex = ex | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
                if new_ex != ex:
                    user32.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, new_ex)
                    self._saved.append((hwnd, ex))
            except Exception:
                pass
        return self

    def __exit__(self, *_exc) -> None:
        for hwnd, old_ex in reversed(self._saved):
            try:
                user32.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, old_ex)
            except Exception:
                pass
        self._saved.clear()


def build_win_gdigrab_args(sw: int, sh: int, *, use_primary_crop: bool = True) -> list[str]:
    """Build Windows ffmpeg gdigrab args locked to the primary monitor (0,0)-(sw,sh).

    Without explicit `-offset_x 0 -offset_y 0 -video_size {sw}x{sh}`, ffmpeg `gdigrab -i desktop`
    captures the entire multi-monitor virtual desktop and squashes it into 1920x1080, causing
    2x horizontal coordinate drift against primary-monitor `GetSystemMetrics` / `click()` / UIA.
    """
    args = ["-f", "gdigrab", "-framerate", "2", "-draw_mouse", "1"]
    if use_primary_crop and int(sw) > 0 and int(sh) > 0:
        args.extend(["-offset_x", "0", "-offset_y", "0", "-video_size", f"{int(sw)}x{int(sh)}"])
    args.extend(["-i", "desktop"])
    return args


def get_screen_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def get_cursor_pos() -> tuple[int, int]:
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def is_failsafe_corner() -> bool:
    x, y = get_cursor_pos()
    return x <= 4 and y <= 4


def _get_proc_name_for_hwnd(hwnd: int) -> str:
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            sz = wt.DWORD(260)
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def _same_process_foreground(hwnd: int) -> bool:
    fg = int(user32.GetForegroundWindow() or 0)
    if not fg:
        return False
    if fg == hwnd:
        return True
    p1, p2 = wt.DWORD(0), wt.DWORD(0)
    user32.GetWindowThreadProcessId(wt.HWND(fg), ctypes.byref(p1))
    user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(p2))
    if p1.value and p1.value == p2.value:
        return True
    # Multi-process apps (Edge/Chrome/Electron/UWP) may foreground another window of the same executable
    n1 = _get_proc_name_for_hwnd(fg).lower()
    n2 = _get_proc_name_for_hwnd(hwnd).lower()
    return bool(n1 and n1 == n2)


def _activate_hwnd(hwnd: int) -> bool:
    """Reliably bring a window to foreground on Windows 10/11 even from a background tray/overlay process."""
    if not hwnd:
        return False
    SW_RESTORE = 9
    try:
        if user32.IsIconic(wt.HWND(hwnd)):
            user32.ShowWindow(wt.HWND(hwnd), SW_RESTORE)
        try:
            user32.AllowSetForegroundWindow(wt.DWORD(0xFFFFFFFF))  # ASFW_ANY
        except Exception:
            pass
        # Pass 1: Windows built-in Alt-Tab switcher + SetForegroundWindow
        try:
            user32.SwitchToThisWindow(wt.HWND(hwnd), True)
        except Exception:
            pass
        user32.BringWindowToTop(wt.HWND(hwnd))
        user32.SetForegroundWindow(wt.HWND(hwnd))
        if _same_process_foreground(hwnd) and user32.IsWindowVisible(wt.HWND(hwnd)) and not user32.IsIconic(wt.HWND(hwnd)):
            return True

        # Pass 1.5: If a topmost Windows Search / Start flyout currently owns foreground capture,
        # dismiss it cleanly with Esc so SetForegroundWindow can transfer focus to the target app!
        fg_pre = user32.GetForegroundWindow()
        if fg_pre and int(fg_pre) != int(hwnd):
            fg_proc = _get_proc_name_for_hwnd(int(fg_pre)).lower()
            tgt_proc = _get_proc_name_for_hwnd(int(hwnd)).lower()
            if fg_proc in ("searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe") and tgt_proc != fg_proc:
                try:
                    _send_vk(0x1B, up=False)  # VK_ESCAPE
                    _send_vk(0x1B, up=True)
                    time.sleep(0.06)
                except Exception:
                    pass

        # Pass 2: Unlock Windows Foreground Lock via harmless Alt tap + AttachThreadInput
        try:
            _send_vk(0x12, up=False)  # VK_MENU (Alt)
            _send_vk(0x12, up=True)
        except Exception:
            pass
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(wt.HWND(fg), None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(wt.HWND(hwnd), None)
        attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
        attached_tgt = bool(tgt_tid and tgt_tid != cur_tid and user32.AttachThreadInput(cur_tid, tgt_tid, True))
        try:
            if user32.IsIconic(wt.HWND(hwnd)):
                user32.ShowWindow(wt.HWND(hwnd), SW_RESTORE)
            user32.BringWindowToTop(wt.HWND(hwnd))
            user32.SetForegroundWindow(wt.HWND(hwnd))
        finally:
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
        time.sleep(0.05)
        return bool(_same_process_foreground(hwnd) and user32.IsWindowVisible(wt.HWND(hwnd)) and not user32.IsIconic(wt.HWND(hwnd)))
    except Exception:
        return False


def _is_own_process_hwnd(hwnd: int) -> bool:
    """True strictly when `hwnd` belongs to this QwenDive process (PID check), never hiding 3rd-party tabs mentioning 'QwenDive'."""
    if not hwnd:
        return False
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        return bool(pid.value and pid.value == os.getpid())
    except Exception:
        return False


def _window_intersects_primary_monitor(hwnd: int) -> bool:
    """True when `hwnd` visibly overlaps the captured primary monitor `[0, 0, sw, sh]`."""
    if not hwnd or not IS_WIN or user32 is None:
        return True
    try:
        if user32.IsIconic(wt.HWND(hwnd)):
            return False
        rc = wt.RECT()
        if not user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rc)):
            return True
        sw, sh = get_screen_size()
        inter_w = min(int(rc.right), int(sw)) - max(int(rc.left), 0)
        inter_h = min(int(rc.bottom), int(sh)) - max(int(rc.top), 0)
        return inter_w >= 80 and inter_h >= 60
    except Exception:
        return True


_BROWSER_PROC_OR_TITLE_RE = re.compile(
    r"chrome|msedge|edge|firefox|browser|brave|opera|vivaldi|safari|arc|360se|360chrome|"
    r"qqbrowser|sogouexplorer|liebao|quark|ucbrowser|2345explorer|centbrowser|waterfox|librewolf|floorp|zen\.exe",
    re.I,
)


def _is_browser_process_or_window(proc_name: str, win_title: str = "") -> bool:
    """Generic foreground browser detector (works across all Chromium/Gecko/WebKit browsers)."""
    p = (proc_name or "").strip().lower()
    if p and _BROWSER_PROC_OR_TITLE_RE.search(p):
        return True
    t = (win_title or "").strip().lower()
    return bool(t and any(tok in t for tok in ("google chrome", "microsoft edge", "firefox", "极速浏览器", "安全浏览器", "浏览器")))


def focus_open_window(query: str, *, exact: bool = False, require_primary_monitor: bool = False) -> tuple[bool, str]:
    """Bring ANY already-open/minimized Windows desktop app to foreground in ~5 ms by process name OR title!"""
    q = (query or "").strip().lower()
    if not q:
        return False, "空窗口名"
    # Normalize common OS/process aliases while ALWAYS preserving the original query & normalized
    # localized title (critical for UWP apps like ApplicationFrameHost.exe | 计算器!).
    q_norm = re.sub(r"[\s\-_\.]+", "", q)
    alias_map = {
        "antigravity": ("antigravity",),
        "安gravity": ("antigravity",),
        "edge": ("msedge", "edge"),
        "msedge": ("msedge", "edge"),
        "浏览器": ("msedge", "chrome", "firefox", "brave", "opera"),
        "browser": ("msedge", "chrome", "firefox", "brave", "opera"),
        "chrome": ("chrome", "googlechrome"),
        "谷歌浏览器": ("chrome", "googlechrome"),
        "火狐": ("firefox", "mozillafirefox"),
        "火狐浏览器": ("firefox", "mozillafirefox"),
        "firefox": ("firefox", "火狐"),
        "vscode": ("code", "visual studio code"),
        "记事本": ("notepad",),
        "notepad": ("记事本", "notepad"),
        "计算器": ("calculator", "calc"),
        "calculator": ("计算器", "calc"),
        "calc": ("计算器", "calculator"),
        "画图": ("mspaint", "paint"),
        "资源管理器": ("explorer", "文件资源管理器"),
        "文件资源管理器": ("explorer", "资源管理器"),
        "explorer": ("资源管理器", "文件资源管理器"),
        "微信": ("wechat", "weixin"),
        "wechat": ("微信", "weixin"),
        "weixin": ("微信", "wechat"),
        "终端": ("windowsterminal", "powershell", "cmd"),
        "terminal": ("windowsterminal", "powershell", "cmd"),
    }
    extra = alias_map.get(q_norm, ())
    needles = tuple(dict.fromkeys(x for x in (q, q_norm, *extra) if x))

    matches: list[tuple[int, int, str]] = []
    fallback_matches: list[tuple[int, int, str]] = []
    cur_fg = int(user32.GetForegroundWindow() or 0)
    dwmapi = getattr(ctypes, "windll", None)
    dwmapi = getattr(dwmapi, "dwmapi", None) if dwmapi else None
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _norm_win_text(s: str) -> str:
        return re.sub(r"[\s\-_\.\u200b\u200c\u200d\ufeff]+", "", (s or "").lower())

    # Fast-path: if the ALREADY-foreground visible window matches `query`, return success immediately!
    if cur_fg and user32.IsWindowVisible(wt.HWND(cur_fg)) and not user32.IsIconic(wt.HWND(cur_fg)):
        try:
            fg_n = user32.GetWindowTextLengthW(wt.HWND(cur_fg))
            fg_title = ""
            if 1 <= fg_n <= 200:
                fb = ctypes.create_unicode_buffer(fg_n + 1)
                user32.GetWindowTextW(wt.HWND(cur_fg), fb, fg_n + 1)
                fg_title = fb.value.strip()
            fg_pname = _get_proc_name_for_hwnd(cur_fg)
            if fg_title and not _is_own_process_hwnd(cur_fg) and fg_title not in ("Program Manager", "Default IME"):
                fg_score = score_window_candidate(q, needles, fg_pname, fg_title, exact=exact, is_fg=True)
                if fg_score is not None and fg_score >= 6:
                    desc_fg = f"{fg_pname} | {fg_title[:40]}"
                    if require_primary_monitor and not _window_intersects_primary_monitor(cur_fg):
                        return False, f"目标窗口({desc_fg})已激活但位于副屏（不在当前采集的主屏画面内），请勿重复 focus_window，可调用 window_op(op='move_to_primary') 移回主屏或提醒用户"
                    return True, desc_fg
        except Exception:
            pass

    def _cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _is_own_process_hwnd(int(hwnd)):
            return True
        is_tool = False
        # Skip DWM-cloaked background UWP/virtual-desktop ghost windows; defer tool windows to fallback pass!
        try:
            is_tool = bool(user32.GetWindowLongW(hwnd, -20) & 0x00000080)
            if dwmapi is not None:
                cloaked = wt.DWORD(0)
                if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                    return True
        except Exception:
            pass
        n = user32.GetWindowTextLengthW(hwnd)
        if n < 1 or n > 200:
            return True
        # Skip tiny hidden/helper windows and off-screen parked windows unless iconic (minimized)
        area_bonus = 0
        if not user32.IsIconic(hwnd):
            rc = wt.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                w_px = rc.right - rc.left
                h_px = rc.bottom - rc.top
                if w_px < 120 or h_px < 80 or rc.right <= -10000 or rc.bottom <= -10000:
                    return True
                if w_px >= 400 and h_px >= 300:
                    area_bonus = 1
        b = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, b, n + 1)
        title = b.value.strip()
        if not title or title in ("Program Manager", "Default IME"):
            return True
        pname = _get_proc_name_for_hwnd(int(hwnd))
        score = score_window_candidate(
            q, needles, pname, title, exact=exact, is_fg=(int(hwnd) == cur_fg), area_bonus=area_bonus,
        )
        if score is not None:
            bucket = fallback_matches if is_tool else matches
            bucket.append((score, int(hwnd), f"{pname} | {title[:40]}"))
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass

    if not matches and fallback_matches:
        matches = fallback_matches
    if not matches:
        return False, f"未找到已打开窗口:{query}"
    matches.sort(key=lambda x: x[0], reverse=True)
    last_hwnd = matches[0][1]
    try:
        for _, hwnd, desc in matches[:4]:
            last_hwnd = hwnd
            if _activate_hwnd(hwnd):
                if require_primary_monitor and not _window_intersects_primary_monitor(hwnd):
                    return False, f"目标窗口({desc})已激活但位于副屏（不在当前采集的主屏画面内），请勿重复 focus_window，可调用 window_op(op='move_to_primary') 移回主屏或提醒用户"
                return True, desc
        if is_uipi_blocked(last_hwnd):
            return False, "当前前台窗口受系统保护，无法直接切换"
        return False, "窗口未切换到前台"
    except Exception as e:
        return False, f"切换窗口失败:{e}"


def get_window_context(include_uia: bool = False) -> dict[str, Any]:
    sw, sh = get_screen_size()
    fg_hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(fg_hwnd, buf, 256)
    fg_proc = _get_proc_name_for_hwnd(int(fg_hwnd))
    fg_title = buf.value.strip()
    if fg_proc:
        fg_title = f"{fg_proc} | {fg_title}"

    wins: list[str] = []
    dwmapi = getattr(ctypes, "windll", None)
    dwmapi = getattr(dwmapi, "dwmapi", None) if dwmapi else None
    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            if _is_own_process_hwnd(int(hwnd)):
                return True
            try:
                if dwmapi is not None:
                    cloaked = wt.DWORD(0)
                    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                        return True
            except Exception:
                pass
            n = user32.GetWindowTextLengthW(hwnd)
            if 1 <= n < 140:
                b = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, b, n + 1)
                t = b.value.strip()
                if t and t not in ("Program Manager", "Default IME"):
                    pn = _get_proc_name_for_hwnd(int(hwnd))
                    entry = f"{pn} | {t[:56]}" if pn else t[:64]
                    if entry not in wins:
                        wins.append(entry)
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    cx, cy = get_cursor_pos()
    mon_count = 1
    try:
        mc = int(user32.GetSystemMetrics(80))  # SM_CMONITORS
        if mc >= 1:
            mon_count = mc
    except Exception:
        mon_count = 1
    ctx: dict[str, Any] = {
        "screen_w": sw,
        "screen_h": sh,
        "monitor_count": mon_count,
        "capture_monitor": 1,
        "foreground_title": fg_title,
        "foreground_id": str(fg_hwnd),
        "client_is_admin": is_client_admin(),
        "uipi_blocked": is_uipi_blocked(int(fg_hwnd) if isinstance(fg_hwnd, int) else 0),
        "open_windows": wins[:14],
        "os_dirs": get_standard_user_dirs(),
        "cursor_xy": [cx, cy],
    }
    if include_uia:
        ctx["uia"] = extract_foreground_uia(max_elements=60, time_budget_ms=150.0, expected_hwnd=fg_hwnd)
    return ctx


def _inject(count: int, inputs: Any) -> None:
    sent = user32.SendInput(count, inputs, ctypes.sizeof(INPUT))
    if sent != count:
        admin = is_client_admin()
        raise OSError(f"SendInput {sent}/{count}，客户端管理员权限={admin}。请检查目标窗口权限及输入限制。")


if IS_WIN:
    _k32_err = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32_err.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32_err.OpenProcess.restype = wt.HANDLE
    _k32_err.CloseHandle.argtypes = [wt.HANDLE]
    _k32_err.CloseHandle.restype = wt.BOOL

    _adv32_err = ctypes.WinDLL("advapi32", use_last_error=True)
    _adv32_err.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    _adv32_err.OpenProcessToken.restype = wt.BOOL
    _adv32_err.GetTokenInformation.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    _adv32_err.GetTokenInformation.restype = wt.BOOL
    _adv32_err.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    _adv32_err.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    _adv32_err.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wt.DWORD]
    _adv32_err.GetSidSubAuthority.restype = ctypes.POINTER(wt.DWORD)


def build_admin_relaunch_command(
    *,
    script_path: Path | str,
    py_executable: Path | str,
    server_wss: str,
    token: str,
    models_dir: str = "",
    max_lanes: int = 8,
    wake: bool = True,
) -> tuple[str, list[str], str]:
    """Build UAC-safe elevated relaunch `(exe, arg_list, workdir)`.

    Prefers the packaged native `QwenDive.exe` launcher when installed so the elevated
    process keeps `-s` user-site isolation and clean `PYTHONPATH`/`PYTHONHOME`/`CONDA_*`
    sanitization (preventing silent `pythonw.exe` crashes on developer machines!).
    """
    sp = Path(script_path).resolve()
    app_root = sp.parent.parent
    launcher_exe = app_root / "QwenDive.exe"
    tail: list[str] = ["--server", server_wss, "--token", token]
    if wake:
        tail.append("--wake")
    if models_dir:
        tail += ["--models-dir", models_dir]
    if max_lanes > 0:
        tail += ["--max-lanes", str(max_lanes)]
    if launcher_exe.is_file():
        return str(launcher_exe), tail, str(app_root)
    py_exe = Path(py_executable)
    pyw = py_exe.with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else py_exe)
    return exe, ["-s", str(sp), *tail], str(app_root)


def is_client_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


_SELF_INTEGRITY_LEVEL: int | None = None
_SELF_INTEGRITY_CHECKED: bool = False


def _get_process_integrity_level(pid: int) -> int | None:
    """Query Windows Mandatory Integrity Level RID via TokenIntegrityLevel (class 25).

    Standard RIDs: Low=0x1000, Medium=0x2000, High/Admin=0x3000, System=0x4000.
    Returns None if unreadable (never falsely assumes Admin on hardened/sandboxed apps).
    """
    if not IS_WIN or pid <= 0:
        return None
    hproc = _k32_err.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hproc:
        return None
    try:
        tok = wt.HANDLE()
        if not _adv32_err.OpenProcessToken(hproc, 0x0008, ctypes.byref(tok)):  # TOKEN_QUERY
            return None
        try:
            buf = (ctypes.c_ubyte * 256)()
            sz = wt.DWORD(0)
            # TokenIntegrityLevel = 25 -> TOKEN_MANDATORY_LABEL { SID_AND_ATTRIBUTES Label; }
            if not _adv32_err.GetTokenInformation(tok, 25, buf, ctypes.sizeof(buf), ctypes.byref(sz)):
                return None
            sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            if not sid_ptr:
                return None
            cnt_ptr = _adv32_err.GetSidSubAuthorityCount(sid_ptr)
            if not cnt_ptr or cnt_ptr[0] == 0:
                return None
            rid_ptr = _adv32_err.GetSidSubAuthority(sid_ptr, int(cnt_ptr[0]) - 1)
            return int(rid_ptr[0]) if rid_ptr else None
        finally:
            _k32_err.CloseHandle(tok)
    except Exception:
        return None
    finally:
        _k32_err.CloseHandle(hproc)


def _get_self_integrity_level() -> int | None:
    global _SELF_INTEGRITY_LEVEL, _SELF_INTEGRITY_CHECKED
    if not _SELF_INTEGRITY_CHECKED:
        _SELF_INTEGRITY_LEVEL = _get_process_integrity_level(os.getpid())
        _SELF_INTEGRITY_CHECKED = True
    return _SELF_INTEGRITY_LEVEL


def is_uipi_blocked(hwnd: Any) -> bool:
    """Detect Windows UIPI privilege boundary via exact kernel Mandatory Integrity Level (class 25).

    Windows UIPI blocks SendInput strictly when `target_integrity_level > self_integrity_level`
    (e.g. Medium 0x2000 targeting High/Admin 0x3000). Comparing Integrity Levels avoids false
    positives on UAC-off systems where TokenElevation (class 20) returns 1 for normal apps.
    """
    if not IS_WIN or not isinstance(hwnd, int) or hwnd <= 0:
        return False
    pid = wt.DWORD(0)
    try:
        user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    except Exception:
        return False
    if not pid.value or pid.value == os.getpid():
        return False
    self_il = _get_self_integrity_level()
    if (self_il is not None and self_il >= 0x3000) or is_client_admin():
        return False
    target_il = _get_process_integrity_level(int(pid.value))
    if target_il is None or self_il is None:
        return False
    return target_il > self_il


def _target_hwnd_for_point(px: int, py: int) -> int:
    try:
        hit = user32.WindowFromPoint(wt.POINT(int(px), int(py)))
        if isinstance(hit, int) and hit > 0:
            root = user32.GetAncestor(wt.HWND(hit), 2)  # GA_ROOT
            return int(root) if isinstance(root, int) and root > 0 else int(hit)
    except Exception:
        pass
    fg = user32.GetForegroundWindow()
    return int(fg) if isinstance(fg, int) else 0


def _click_mouse(
    button: str = "left",
    *,
    hold_s: float = 0.042,
    settle_s: float = 0.025,
    check: Callable[[], None] | None = None,
) -> None:
    """Send a frame-safe physical mouse click (hover settle + >2-frame press hold for Qt/CEF/DirectUI/Game UIs)."""
    if settle_s > 0:
        time.sleep(settle_s)
    if check:
        check()
    _button(button, False)
    try:
        time.sleep(hold_s)
    finally:
        _button(button, True)


def _send_mouse(flags: int, abs_x: int = 0, abs_y: int = 0, data: int = 0) -> None:
    inp = INPUT(type=INPUT_MOUSE, union=_INPUT_UNION(mi=MOUSEINPUT(abs_x, abs_y, data, flags, 0, 0)))
    _inject(1, ctypes.byref(inp))


def _send_vk(vk: int, up: bool = False) -> None:
    # Populate real hardware scan code + extended-key flag so DirectInput / RawInput / SDL /
    # fullscreen graphics engines & remote-desktop windows receive synthetic keys reliably.
    scan = 0
    try:
        raw_scan = user32.MapVirtualKeyW(int(vk), 0)
        if isinstance(raw_scan, int) and 0 <= raw_scan <= 0xFFFF:
            scan = raw_scan
    except Exception:
        scan = 0
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if int(vk) in _EXTENDED_VKS else 0)
    inp = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))
    _inject(1, ctypes.byref(inp))


def type_unicode_direct(text: str, check: Callable[[], None] | None = None) -> None:
    if (
        IS_WIN
        and text
        and not _is_terminal_foreground()
        and (any(ord(ch) > 127 for ch in text) or "\n" in text or len(text) >= 12)
    ):
        try:
            if _type_via_clipboard_paste(text, check):
                return
        except Exception:
            pass
    batch: list[INPUT] = []

    def _flush() -> None:
        if not batch:
            return
        arr = (INPUT * len(batch))(*batch)
        _inject(len(batch), arr)
        batch.clear()
        time.sleep(0.004)

    for ch in text:
        if check and not batch:
            check()
        if ch == "\n":
            _flush()
            _send_vk(0x0D, up=False)
            _send_vk(0x0D, up=True)
            time.sleep(0.006)
            continue
        code = ord(ch)
        if code <= 0xFFFF:
            batch.append(INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, 0))))
            batch.append(INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0))))
            if len(batch) >= 32:
                _flush()
    _flush()


def move_cursor_smooth(tx: int, ty: int, steps: int = 5) -> None:
    sx, sy = get_cursor_pos()
    sw, sh = get_screen_size()
    for i in range(1, steps + 1):
        if is_failsafe_corner():
            raise RuntimeError("已急停 (鼠标移至左上角)")
        px = int(sx + (tx - sx) * (i / steps))
        py = int(sy + (ty - sy) * (i / steps))
        nx = int(px * 65535 / max(1, sw - 1))
        ny = int(py * 65535 / max(1, sh - 1))
        _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny)
        time.sleep(0.004)


def press_hotkey(keys: list[str]) -> None:
    vks = [VK_MAP[k.lower().strip()] for k in keys if k.lower().strip() in VK_MAP]
    if not vks or len(vks) != len(keys):
        raise ValueError("无法识别快捷键")
    pressed = []
    try:
        for vk in vks:
            _send_vk(vk, up=False)
            pressed.append(vk)
            time.sleep(0.008)
        time.sleep(0.016)
    finally:
        failures = []
        for vk in reversed(pressed):
            try:
                _send_vk(vk, up=True)
            except OSError as exc:
                failures.append(str(exc))
            time.sleep(0.008)
        if failures:
            raise OSError(", ".join(failures))


def capture_frame_with_user_ink(strokes_norm: list[list[tuple[float, float]]]) -> tuple[str, Image.Image]:
    """Capture crisp 1920x1080 desktop frame and composite the user's hand-drawn coral-red ink onto it."""
    im = ImageGrab.grab(all_screens=False).convert("RGB")
    if im.size != (1920, 1080):
        im = im.resize((1920, 1080), Image.Resampling.BILINEAR)
    if strokes_norm:
        dr = ImageDraw.Draw(im)
        w, h = im.size
        for stroke in strokes_norm:
            if len(stroke) >= 2:
                pts = [(int(px * w), int(py * h)) for px, py in stroke]
                dr.line(pts, fill=(239, 68, 68), width=5)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode("ascii"), im


def _button(button: str, up: bool) -> None:
    flags = ((MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP) if button == "left"
             else (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP))
    _send_mouse(flags[up])


_input_lock = threading.Lock()


def execute_action_batch(
    actions: list[dict[str, Any]],
    abort_event: threading.Event,
    subtask_runner: BackgroundSubtaskRunner | None = None,
    memory: LocalMemoryStore | None = None,
    *,
    budget_ms: int = MAX_BATCH_MS,
    received_at: float | None = None,
) -> dict[str, Any]:
    if type(budget_ms) is not int or budget_ms <= 0:
        return {"ok": False, "error": "Invalid input batch budget"}
    budget_ms = min(budget_ms, MAX_BATCH_MS)
    start = time.monotonic() if received_at is None else received_at
    deadline = start + budget_ms / 1000
    lock_wait = min(0.35, max(0.0, deadline - time.monotonic()))
    if not _input_lock.acquire(timeout=lock_wait):
        return {"ok": False, "error": "已有操作正在执行"}
    try:
        planned_ms = sum(duration_ms(str(a.get("act", "")).lower(), a) for a in actions)
        if time.monotonic() + planned_ms / 1000 >= deadline:
            raise ValueError(f"输入批次预计耗时 {planned_ms}ms，剩余时间不足，请拆分动作")
        gestures = Gestures(
            abort_event, is_failsafe_corner, user32.GetForegroundWindow, VK_MAP,
            _send_vk, _button, lambda dx, dy: _send_mouse(MOUSEEVENTF_MOVE, dx, dy),
            lambda x, y: _send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                                      round(x * 65535 / MAX_COORD), round(y * 65535 / MAX_COORD)),
            batch_deadline=deadline,
        )
        if IS_MAC:
            with mac.batch(gestures.check_batch, actions):
                return _execute(actions, subtask_runner, memory, gestures)
        with _HeadUnitClickThrough():
            return _execute(actions, subtask_runner, memory, gestures)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        _input_lock.release()


def _execute(
    actions: list[dict[str, Any]],
    subtask_runner: BackgroundSubtaskRunner | None,
    memory: LocalMemoryStore | None,
    gestures: Gestures,
) -> dict[str, Any]:
    sw, sh = get_screen_size()
    details: list[str] = []
    extra_notes: list[str] = []
    ocr_missed_texts: list[str] = []
    launch_hwnd = None
    artifact_check_result: dict[str, Any] | None = None
    readonly_check_only = bool(actions) and all(
        str(a.get("act", "")).lower() == "system_op" and str(a.get("op", "")).lower() in ("check_file", "volume_get")
        for a in actions
    )
    if not readonly_check_only and any(
        str(a.get("act", "")).lower()
        in (
            "click", "double_click", "right_click", "click_text", "type", "hotkey",
            "scroll", "window_op", "browser_op", "keypad", "open_app", "focus_window",
        )
        or str(a.get("act", "")).lower() in GESTURES
        for a in actions
    ):
        _minimize_visible_console_if_needed()
    try:
        for a in actions:
            gestures.check_batch()
            act = str(a.get("act", "")).lower()
            expected = a.get("_foreground_id")

            def check_target():
                gestures.check_batch()

            check_target()
            if "target_id" in a and act != "click":
                raise ValueError("只有单击支持指定控件")
            if act in GESTURES:
                gestures.run(act, a)
                details.append(act)
                continue
            if gestures.held and act != "wait":
                raise ValueError("Release held inputs before other desktop actions")
            if act in ("click", "double_click", "right_click", "hover", "scroll") or (
                act == "type" and a.get("click_first", True)
            ):
                if "target_id" not in a and any(type(a.get(k)) is not int or not 0 <= a[k] <= 1000 for k in ("x", "y")):
                    raise ValueError("缺少有效的目标坐标")
            # macOS ROI Retina OCR snap: refine labeled click (x, y) locally (~50ms) to exact text center.
            if (
                IS_MAC
                and act in ("click", "double_click", "right_click")
                and "target_id" not in a
                and a.get("label")
            ):
                try:
                    snapped = mac.native("roiSnap", label=str(a["label"]), x=int(a["x"]), y=int(a["y"]))
                    if isinstance(snapped, list) and len(snapped) == 2:
                        a = dict(a, x=int(snapped[0]), y=int(snapped[1]))
                except Exception:
                    pass
            px = min(sw - 1, round(a.get("x", 0) * sw / 1000))
            py = min(sh - 1, round(a.get("y", 0) * sh / 1000))

            # First-principles Windows UIPI check: never silently drop clicks/keys/window_ops on an elevated window!
            tgt_hwnd = 0
            if (
                act in ("click", "double_click", "right_click", "scroll", "type", "hotkey", "keypad", "browser_op")
                or (act == "window_op" and not str(a.get("app", "")).strip() and str(a.get("op", "")).strip().lower() not in ("show_desktop", "task_view", "switch_prev"))
                or act in GESTURES
            ):
                if act in ("click", "double_click", "right_click", "scroll") or (act == "type" and a.get("click_first", True)):
                    tgt_hwnd = _target_hwnd_for_point(px, py)
                else:
                    fg_now = user32.GetForegroundWindow()
                    tgt_hwnd = int(fg_now) if isinstance(fg_now, int) else 0
                if is_uipi_blocked(tgt_hwnd):
                    return {
                        "ok": False,
                        "uipi_blocked": True,
                        "error": "当前目标窗口受系统保护（高完整性级别），Windows 会拦截普通进程的输入注入。",
                    }
                # Hard OS Safety Guard: NEVER click/confirm inside Windows "Shut Down Windows / 关闭 Windows" dialog!
                if IS_WIN and is_shutdown_dialog_hwnd(tgt_hwnd, user32):
                    if act != "hotkey" or not any(str(k).lower() in ("esc", "escape") for k in (a.get("keys") or [])):
                        try:
                            press_hotkey(["esc"])
                        except Exception:
                            pass
                        return {
                            "ok": False,
                            "error": "检测到系统「关闭 Windows」关机对话框，已自动拦截并按 Esc 取消以防误关机！",
                        }
                # Prevent first-click hover-swallow (WM_MOUSEACTIVATE) on inactive background windows!
                if act in ("click", "double_click", "right_click") or (act == "type" and a.get("click_first", True)):
                    _ensure_target_window_active(tgt_hwnd)

            if act == "focus_window":
                target = str(a.get("app") or a.get("title") or a.get("label") or "").strip()
                ok_f, desc_f = focus_open_window(target, require_primary_monitor=True)
                if not ok_f:
                    mk = "window_on_secondary_monitor" if "位于副屏" in desc_f else "window_not_found"
                    return {
                        "ok": False,
                        "recoverable": True,
                        "miss_kind": mk,
                        "error": desc_f,
                        "win_ctx": get_window_context(include_uia=False),
                    }
                details.append(f"focus:{desc_f}")
                time.sleep(0.18)
            elif act == "open_app":
                app_spec = str(a.get("app", "")).strip()
                previous_hwnd = user32.GetForegroundWindow()
                previous_title = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(previous_hwnd, previous_title, 256)
                focused = False
                # Grant foreground activation right BEFORE spawning a new app/URL so it doesn't open behind!
                try:
                    user32.AllowSetForegroundWindow(wt.DWORD(0xFFFFFFFF))
                except Exception:
                    pass
                if app_spec.lower().startswith(("https://", "http://")):
                    if not launch_known_app(app_spec):
                        raise ValueError("网址无效")
                    details.append("open:web")
                else:
                    focused, desc = focus_open_window(app_spec, exact=False)
                    if not focused:
                        result = launch_local_app(app_spec)
                        if result.status != "launched":
                            return {
                                "ok": False,
                                "error": result.message,
                                "launch_status": result.status,
                                "candidates": list(result.candidates),
                                "installed_hints": installed_apps.catalog_hints(app_spec, limit=20),
                            }
                        details.append(f"launch:{result.name}")
                    else:
                        details.append(f"focus:{desc}")
                # Wait briefly for newly opened window/tab to settle and bring it to front if it opened behind.
                until = time.monotonic() + 1.5
                while time.monotonic() < until:
                    gestures.pause(0.12, watch_focus=False)
                    current = user32.GetForegroundWindow()
                    if not current:
                        continue
                    title = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(current, title, 256)
                    if focused or current != previous_hwnd or (title.value and title.value != previous_title.value):
                        gestures.pause(0.18, watch_focus=False)
                        launch_hwnd = str(user32.GetForegroundWindow() or current)
                        break
                if not launch_hwnd:
                    # If the newly launched app/tab opened in the background, actively pull it to foreground!
                    pull_q = "浏览器" if app_spec.lower().startswith(("http://", "https://")) else app_spec
                    ok_pull, _ = focus_open_window(pull_q, exact=False)
                    if ok_pull:
                        launch_hwnd = str(user32.GetForegroundWindow() or 0)
                    else:
                        time.sleep(0.20)
                    details.append("launch_dispatched")
            elif act == "keypad":
                # Physical keystrokes for an observed numeric keypad. No arbitrary hotkeys.
                value = a.get("text", "")
                if not re.fullmatch(r"[0-9]{1,12}[+*/-][0-9]{1,12}", value):
                    raise ValueError("算式格式无效")
                operators = {"+": 0x6B, "-": 0x6D, "*": 0x6A, "/": 0x6F}
                QwenDiveWorker._clear_keypad(check_target)
                gestures.pause(0.025, watch_focus=False)
                for key in [*(operators.get(c, ord(c)) for c in value), 0x0D]:
                    check_target()
                    _send_vk(key)
                    try:
                        time.sleep(0.012)
                    finally:
                        _send_vk(key, up=True)
                    gestures.pause(0.025, watch_focus=False)
                details.append("keypad")
            elif act == "bg_subtask":
                cmd = str(a.get("cmd", "")).strip()
                title = str(a.get("title") or a.get("label") or "后台子任务")[:36]
                if cmd and subtask_runner is not None:
                    tid = subtask_runner.submit_shell(title=title, command=cmd)
                    details.append(f"bg_subtask:{title}({tid})")
            elif act == "recall_memory":
                if memory is not None:
                    q = str(a.get("query", ""))
                    mins = a.get("minutes")
                    hits = memory.search(query=q, minutes_ago=float(mins) if mins else None, limit=5)
                    summary = "; ".join(f"[{h['time_str'][11:16]} {h['fg_window'][:14]}] {h['user_text'][:28]}" for h in hits)
                    extra_notes.append(summary or "无匹配记录")
                    details.append(f"recall:{len(hits)}")
            elif act == "wait":
                ms = duration_ms(act, a)
                gestures.pause(ms / 1000, watch_focus=bool(gestures.held))
                details.append(f"wait:{ms}ms")
            elif act == "click_text":
                query_txt = str(a.get("text") or a.get("label") or "").strip()
                if not query_txt:
                    raise ValueError("click_text 缺少目标文字")
                occ = max(1, int(a.get("occurrence", 1) or 1))
                # Support slash/pipe composite button labels (e.g. "过牌/弃牌", "OK / Confirm"):
                # try full string first, then each distinct token cleanly.
                query_variants = [query_txt]
                if "/" in query_txt or "|" in query_txt:
                    for part in re.split(r"[/|｜]+", query_txt):
                        p_clean = part.strip()
                        if p_clean and p_clean not in query_variants:
                            query_variants.append(p_clean)
                hit_xy: tuple[int, int] | None = None
                hit_src = "ocr"
                # Fast path: check foreground UIA controls first (with accelerator normalization AND spatial hint_xy
                # so duplicate button labels like background header '登录' vs foreground modal '登录' pick the right layer!)
                uia_hint_xy = (
                    (int(round(float(a["x"]))), int(round(float(a["y"]))))
                    if all(isinstance(a.get(k), (int, float)) and 0 <= a[k] <= 1000 for k in ("x", "y"))
                    else None
                )
                try:
                    uia_now = extract_foreground_uia(max_elements=80, time_budget_ms=130.0)
                    for qv in query_variants:
                        uia_matches = match_uia_by_text(uia_now, qv, hint_xy=uia_hint_xy)
                        if uia_matches:
                            chosen = uia_matches[min(len(uia_matches) - 1, occ - 1)]
                            hit_xy = (
                                min(sw - 1, round(int(chosen["x"]) * sw / 1000)),
                                min(sh - 1, round(int(chosen["y"]) * sh / 1000)),
                            )
                            hit_src = f"uia:{str(chosen.get('n') or '')[:16]}"
                            break
                except Exception:
                    pass
                # Universal visual path: native Windows WinRT OCR word-span center
                # Scope OCR hits to the active foreground app window + model (x, y) hint so generic labels
                # like "搜索" inside an app never accidentally click the Windows Taskbar search button!
                if hit_xy is None:
                    screen_im = ImageGrab.grab(all_screens=False)
                    fg_rect: tuple[int, int, int, int] | None = None
                    if IS_WIN and user32 is not None:
                        try:
                            fg_h = user32.GetForegroundWindow()
                            blocked_d, _ = is_desktop_or_shell_hwnd(fg_h, user32)
                            if fg_h and not blocked_d:
                                rc = wt.RECT()
                                if user32.GetWindowRect(wt.HWND(fg_h), ctypes.byref(rc)):
                                    l, t, r, b = max(0, rc.left), max(0, rc.top), min(sw, rc.right), min(sh, rc.bottom)
                                    if (r - l) >= 160 and (b - t) >= 120:
                                        fg_rect = (l, t, r, b)
                        except Exception:
                            fg_rect = None
                    hint_xy = (
                        (px, py)
                        if all(isinstance(a.get(k), (int, float)) and 0 <= a[k] <= 1000 for k in ("x", "y"))
                        else None
                    )
                    def _ocr_find(q_str: str):
                        try:
                            return WIN_OCR.find_text(screen_im, q_str, occurrence=occ, max_age_s=0.35, fg_rect=fg_rect, hint_xy=hint_xy)
                        except TypeError:
                            return WIN_OCR.find_text(screen_im, q_str, occurrence=occ, max_age_s=0.35)
                    found = None
                    for qv in query_variants:
                        found = _ocr_find(qv)
                        if found is None:
                            stripped_q = normalize_control_text(qv)
                            if stripped_q and stripped_q != qv.strip().lower():
                                found = _ocr_find(stripped_q)
                        if found is not None:
                            break
                    if found is not None:
                        hit_xy = (found[0], found[1])
                        hit_src = f"ocr:{found[2][:16]}"
                # Graceful fallback to model-provided coordinates if text wasn't recognized
                if hit_xy is None and all(isinstance(a.get(k), (int, float)) and 0 <= a[k] <= 1000 for k in ("x", "y")):
                    hit_xy = (px, py)
                    hit_src = "coord_fallback"
                    ocr_missed_texts.append(query_txt)
                if hit_xy is None:
                    return {
                        "ok": False,
                        "recoverable": True,
                        "miss_kind": "click_text_not_found",
                        "error": f"屏幕上未识别到文字「{query_txt}」，请改用 UIA target_id 或坐标点击",
                        "win_ctx": get_window_context(include_uia=True),
                    }
                tx, ty = hit_xy
                ct_hwnd = _target_hwnd_for_point(tx, ty)
                if is_uipi_blocked(ct_hwnd):
                    return {
                        "ok": False,
                        "uipi_blocked": True,
                        "error": "当前目标窗口受系统保护（高完整性级别），Windows 会拦截普通进程的输入注入。",
                    }
                _ensure_target_window_active(ct_hwnd)
                move_cursor_smooth(tx, ty)
                btn_kind = "right" if a.get("right") else "left"
                if a.get("double"):
                    for idx in range(2):
                        _click_mouse("left", hold_s=0.035, settle_s=0.025 if idx == 0 else 0.0, check=check_target)
                        time.sleep(0.035)
                else:
                    _click_mouse(btn_kind, check=check_target)
                details.append(f"click_text({query_txt[:14]}@{tx},{ty},{hit_src})")
                time.sleep(0.06)
            elif act == "window_op":
                ok_w, desc_w = execute_window_op(
                    str(a.get("op", "")),
                    app=str(a.get("app", "")),
                    focus_window_fn=focus_open_window,
                    hotkey_fn=press_hotkey,
                    user32=user32,
                    uipi_check_fn=is_uipi_blocked,
                )
                if not ok_w:
                    out_err: dict[str, Any] = {"ok": False, "error": desc_w}
                    if "受系统保护" in desc_w or "高完整性级别" in desc_w:
                        out_err["uipi_blocked"] = True
                    elif "前台为桌面" in desc_w or "未找到已打开窗口" in desc_w:
                        out_err["recoverable"] = True
                        out_err["miss_kind"] = "window_not_found"
                        out_err["win_ctx"] = get_window_context(include_uia=False)
                    return out_err
                details.append(desc_w)
            elif act == "browser_op":
                fg_browser_now = ""
                fg_title_now = ""
                if IS_WIN:
                    try:
                        fg_h_b = int(user32.GetForegroundWindow() or 0)
                        fg_browser_now = _get_proc_name_for_hwnd(fg_h_b).lower()
                        b_buf = ctypes.create_unicode_buffer(256)
                        user32.GetWindowTextW(wt.HWND(fg_h_b), b_buf, 256)
                        fg_title_now = b_buf.value.strip()
                    except Exception:
                        fg_browser_now = ""
                is_browser_fg = _is_browser_process_or_window(fg_browser_now, fg_title_now)
                ok_b, desc_b = execute_browser_op(
                    str(a.get("op", "")),
                    url=str(a.get("url") or a.get("value") or ""),
                    query=str(a.get("query") or a.get("text") or ""),
                    tab_index=int(a.get("tab_index", 0) or 0),
                    hotkey_fn=press_hotkey,
                    type_fn=lambda t: type_unicode_direct(t, check_target),
                    open_url_fn=launch_known_app,
                    prefer_address_bar=is_browser_fg,
                )
                if not ok_b:
                    return {
                        "ok": False,
                        "recoverable": True,
                        "miss_kind": "browser_op_failed",
                        "error": desc_b,
                        "win_ctx": get_window_context(include_uia=False),
                    }
                details.append(desc_b)
            elif act == "system_op":
                op_name = str(a.get("op", "")).strip().lower()
                val_str = str(a.get("value") or a.get("text") or "")
                if op_name == "check_file":
                    min_mt = 0.0
                    try:
                        min_mt = float(a.get("min_mtime") or 0.0)
                    except (TypeError, ValueError):
                        min_mt = 0.0
                    artifact_check_result = check_file_artifact(val_str, min_mtime=min_mt)
                    if artifact_check_result["exists"]:
                        details.append(f"system:check_file(FOUND:{artifact_check_result['size']}B)")
                        extra_notes.append(f"文件已落盘: {artifact_check_result['path']} ({artifact_check_result['size']} bytes)")
                    else:
                        details.append("system:check_file(MISSING)")
                        extra_notes.append(f"文件不存在: {artifact_check_result['path']}")
                else:
                    ok_s, desc_s, note_s = execute_system_op(
                        op_name,
                        value=val_str,
                        hotkey_fn=press_hotkey,
                        send_vk_fn=_send_vk,
                    )
                    if not ok_s:
                        if op_name == "explorer_path":
                            return {
                                "ok": False,
                                "error": desc_s,
                                "recoverable": True,
                                "miss_kind": "path_not_found",
                                "os_dirs": get_standard_user_dirs(),
                            }
                        return {"ok": False, "error": desc_s}
                    if note_s:
                        extra_notes.append(note_s)
                    details.append(desc_s)
            elif act == "click" and "target_id" in a:
                try:
                    click_uia_target(a["target_id"], move_cursor_smooth, lambda up: _button("left", up), check_target)
                    details.append("click:control")
                except (RuntimeError, ValueError):
                    if all(isinstance(a.get(k), (int, float)) and 0 <= a[k] <= 1000 for k in ("x", "y")):
                        move_cursor_smooth(px, py)
                        _click_mouse("left", check=check_target)
                        details.append(f"click:fallback({px},{py})")
                    else:
                        raise
                gestures.pause(0.09, watch_focus=False)
            elif act == "hover":
                move_cursor_smooth(px, py)
                details.append(f"hover({px},{py})")
                time.sleep(0.32)
            elif act == "click":
                move_cursor_smooth(px, py)
                _click_mouse("left", check=check_target)
                details.append(f"click({px},{py})")
                time.sleep(0.05)
            elif act == "double_click":
                move_cursor_smooth(px, py)
                for idx in range(2):
                    _click_mouse("left", hold_s=0.035, settle_s=0.025 if idx == 0 else 0.0, check=check_target)
                    time.sleep(0.035)
                details.append(f"dblclick({px},{py})")
                time.sleep(0.06)
            elif act == "right_click":
                move_cursor_smooth(px, py)
                _click_mouse("right", check=check_target)
                details.append(f"rclick({px},{py})")
                time.sleep(0.06)
            elif act == "type":
                click_first = bool(a.get("click_first", True))
                if click_first:
                    move_cursor_smooth(px, py)
                    _click_mouse("left", check=check_target)
                    # Allow modern React/Vue/contenteditable web editors (~100ms) to acquire focus before typing
                    time.sleep(0.10)
                check_target()
                if a.get("clear"):
                    press_hotkey(["ctrl", "a"])
                    time.sleep(0.02)
                    check_target()
                    press_hotkey(["backspace"])
                    time.sleep(0.02)
                txt = str(a.get("text", ""))
                if txt:
                    fg_title_now = ""
                    if IS_WIN and user32 is not None:
                        try:
                            fg_h = user32.GetForegroundWindow()
                            tbuf = ctypes.create_unicode_buffer(256)
                            user32.GetWindowTextW(fg_h, tbuf, 256)
                            fg_title_now = tbuf.value.strip()
                        except Exception:
                            fg_title_now = ""
                    txt = expand_dialog_path_text(txt, fg_title_now)
                    type_unicode_direct(txt, check_target)
                    time.sleep(0.025)
                if a.get("press_enter"):
                    check_target()
                    press_hotkey(["enter"])
                    time.sleep(0.04)
                details.append(f"type:{txt[:20]!r}")
            elif act == "hotkey":
                ks = [str(k) for k in (a.get("keys") or [])]
                norm_ks = frozenset(k.strip().lower() for k in ks if k.strip())
                if IS_WIN and {"alt", "f4"} <= norm_ks:
                    fg_now = user32.GetForegroundWindow()
                    blocked_desk, why_desk = is_desktop_or_shell_hwnd(fg_now, user32)
                    if blocked_desk:
                        return {
                            "ok": False,
                            "error": f"当前前台已是桌面({why_desk})，已安全拦截 Alt+F4 防止弹出 Windows 关机窗口！",
                        }
                    if is_shutdown_dialog_hwnd(fg_now, user32):
                        try:
                            press_hotkey(["esc"])
                        except Exception:
                            pass
                        return {
                            "ok": False,
                            "error": "检测到系统关机弹窗，已安全拦截并取消以防误关机！",
                        }
                try:
                    press_hotkey(ks)
                except ValueError as exc:
                    return {
                        "ok": False,
                        "recoverable": True,
                        "miss_kind": "invalid_hotkey",
                        "error": f"{exc}: {'+'.join(ks)}",
                        "win_ctx": get_window_context(include_uia=False),
                    }
                details.append(f"hotkey:{'+'.join(ks)}")
                time.sleep(0.06)
            elif act == "scroll":
                move_cursor_smooth(px, py, steps=3)
                check_target()
                dy = int(a.get("dy", -400))
                _send_mouse(MOUSEEVENTF_WHEEL, data=ctypes.c_uint32(dy).value)
                details.append(f"scroll:{dy}")
            else:
                raise ValueError("未知桌面操作")
                time.sleep(0.06)

    finally:
        gestures.release_all()
    if not readonly_check_only:
        fast_dynamic = bool(actions) and all(
            str(a.get("act", "")).lower() in ("click", "double_click", "right_click", "drag", "scroll", "mouse_move_relative", "mouse_hold", "key_hold", "wait")
            for a in actions
        )
        time.sleep(0.11 if fast_dynamic else 0.20)
    context = get_window_context(include_uia=not readonly_check_only)
    out: dict[str, Any] = {
        "ok": True,
        "verified": True,
        "detail": ", ".join(details),
        "memory_notes": " | ".join(extra_notes),
        "win_ctx": context,
    }
    if artifact_check_result is not None:
        out["artifact_check"] = artifact_check_result
    if ocr_missed_texts:
        out["ocr_missed_texts"] = ocr_missed_texts
    return out


def _decode_tts_audio(raw: bytes, mime: str):
    """Decode server-synthesized tts_audio bytes (WAV or MP3) into (float32 mono, sample_rate)."""
    import io as _io
    import wave as _wave
    is_mp3 = bool(mime and "mpeg" in mime) or raw[:3] == b"ID3" or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0)
    if is_mp3:
        import av
        chunks = []
        sr = 24000
        with av.open(_io.BytesIO(raw)) as container:
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format="s16", layout="mono")
            for frame in container.decode(stream):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray().flatten())
                    sr = rf.sample_rate
        if not chunks:
            return np.zeros(0, dtype=np.float32), sr
        return np.concatenate(chunks).astype(np.float32) / 32768.0, sr
    with _wave.open(_io.BytesIO(raw), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        pcm = w.readframes(w.getnframes())
    arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1 and arr.size >= ch:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr, sr


# ---- Instant Native Windows SAPI5 Speaker (<20 ms Chinese voice, zero garble!) ----
class InstantWindowsSpeaker:
    def __init__(self, on_state_cb):
        self._on_state = on_state_cb
        self._q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._voice: Any = None
        self._voice_zh: Any = None
        self._voice_en: Any = None
        self._lang: str = get_lang()
        self._stop_playback = threading.Event()
        self._speaking = False
        threading.Thread(target=self._run_sta, daemon=True).start()

    def set_language(self, lang: str) -> None:
        self._lang = "zh" if (lang or "").strip().lower().startswith(("zh", "cn")) else "en"

    def _run_sta(self):
        try:
            import pythoncom
            import win32com.client

            pythoncom.CoInitialize()
            v = win32com.client.Dispatch("SAPI.SpVoice")
            voices = v.GetVoices()
            for i in range(voices.Count):
                vo = voices.Item(i)
                desc = (vo.GetDescription() or "")
                dlow = desc.lower()
                if self._voice_zh is None and any(k in dlow for k in ("huihui", "xiaoxiao", "yaoyao", "kangkang", "chinese", "zh-cn")):
                    self._voice_zh = vo
                if self._voice_en is None and any(k in dlow for k in ("zira", "jenny", "aria", "david", "mark", "english", "en-us", "en-gb")):
                    self._voice_en = vo
            if self._lang == "en" and self._voice_en is not None:
                v.Voice = self._voice_en
            elif self._voice_zh is not None:
                v.Voice = self._voice_zh
            elif self._voice_en is not None:
                v.Voice = self._voice_en
            v.Rate = 2
            v.Volume = 95
            self._voice = v
        except Exception:
            self._voice = None
        # The queue loop also serves server-synthesized audio (tts_audio) via sounddevice,
        # which does not need SAPI — keep it alive even when SAPI is unavailable.

        while True:
            cmd, text = self._q.get()
            if cmd == "stop":
                try:
                    if self._voice is not None:
                        self._voice.Speak("", 1 | 2)
                except Exception:
                    pass
                if self._speaking:
                    self._speaking = False
                    self._on_state(False)
            elif cmd == "speak" and text:
                if self._voice is None:
                    continue  # no SAPI — client-side speech unavailable; server audio still works
                self._stop_playback.clear()
                self._speaking = True
                self._on_state(True)
                try:
                    # Dynamically match SAPI voice to active UI language (falling back to text script if needed)
                    want_zh = self._lang == "zh" or any("\u4e00" <= ch <= "\u9fff" for ch in str(text))
                    if want_zh and self._voice_zh is not None:
                        self._voice.Voice = self._voice_zh
                    elif not want_zh and self._voice_en is not None:
                        self._voice.Voice = self._voice_en
                    # SAPI is owned by this COM apartment. An interrupt must not wait
                    # behind synchronous speech or invoke a COM object on the mic thread.
                    self._voice.Speak(text, 1 | 2 | 16)
                    while not self._voice.WaitUntilDone(25):
                        if self._stop_playback.is_set():
                            self._voice.Speak("", 1 | 2)
                            break
                except Exception:
                    pass
                finally:
                    self._speaking = False
                    self._on_state(False)
            elif cmd == "audio" and text:
                raw, mime = text
                self._stop_playback.clear()
                self._speaking = True
                self._on_state(True)
                try:
                    x, sr = _decode_tts_audio(raw, mime)
                    if len(x) and sd is not None:
                        sd.play(x, sr, blocking=True)
                except Exception:
                    pass
                finally:
                    self._speaking = False
                    self._on_state(False)

    def speak(self, text: str) -> None:
        self._q.put(("speak", text))

    def play_audio(self, raw: bytes, mime: str) -> None:
        # Server-synthesized audio (tts_audio) — pushed through the same queue/worker so
        # stop()/barge-in cuts it exactly like client-side SAPI speech.
        self._q.put(("audio", (raw, mime)))

    def stop(self) -> None:
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._stop_playback.set()
        try:
            if sd is not None:
                sd.stop()  # cut any in-progress blocking server-audio playback (barge-in)
        except Exception:
            pass
        self._q.put(("stop", ""))


# ---- Full-Screen Sky-Blue Border Glow + Bidirectional User/Agent Screen Draw Overlay ----
if IS_MAC:
    # Same names, same Windows key codes. The shared code above and below stays as it is.
    from mac_desktop import (
        VK_MAP, _button, _send_mouse, _send_vk, click_uia_target, exclude_hwnd_from_capture, extract_foreground_uia,
        focus_open_window, get_cursor_pos, get_screen_size, get_window_context, is_client_admin, is_uipi_blocked,
        move_cursor_smooth, press_hotkey, type_unicode_direct,
    )
    ImageGrab, WIN_OCR, InstantWindowsSpeaker = mac, mac.ScreenOCR, mac.MacSpeaker
elif IS_LINUX:
    _VK_TO_NAME = {v: k for k, v in VK_MAP.items() if len(k) > 1 or k.isalnum()}

    class _LinuxUser32Shim:
        @staticmethod
        def GetForegroundWindow() -> int:
            return 0

        @staticmethod
        def GetWindowTextW(_hwnd: int, buf: Any, _n: int) -> int:
            if hasattr(buf, "value"):
                buf.value = ""
            return 0

        @staticmethod
        def AllowSetForegroundWindow(_pid: Any) -> int:
            return 1

        @staticmethod
        def WindowFromPoint(_pt: Any) -> int:
            return 0

        @staticmethod
        def GetAncestor(_hwnd: Any, _flags: int) -> int:
            return 0

        @staticmethod
        def GetAsyncKeyState(vk: int) -> int:
            esc, alt_d = _lx.poll_hotkey_state()
            if vk == 0x1B:
                return 0x8000 if esc else 0
            if vk in (0x12, 0x44):
                return 0x8000 if alt_d else 0
            return 0

    class _LinuxImageGrabShim:
        @staticmethod
        def grab(all_screens: bool = False) -> Image.Image:  # noqa: ARG004
            return _lx.grab_screen_pil()

    user32 = _LinuxUser32Shim()
    ImageGrab = _LinuxImageGrabShim()
    InstantWindowsSpeaker = _lx.LinuxSpeechSpeaker
    exclude_hwnd_from_capture = _lx.exclude_hwnd_from_capture
    get_screen_size = _lx.get_screen_size
    get_cursor_pos = _lx.get_cursor_pos
    is_failsafe_corner = _lx.is_failsafe_corner
    move_cursor_smooth = _lx.move_cursor_smooth
    press_hotkey = _lx.press_hotkey

    def focus_open_window(query: str, exact: bool = False, require_primary_monitor: bool = False) -> tuple[bool, str]:  # noqa: ARG001
        return _lx.focus_open_window(query)

    def get_window_context(include_uia: bool = False) -> dict[str, Any]:
        sw, sh = get_screen_size()
        fg_title, wins = _lx.list_and_active_windows()
        cx, cy = get_cursor_pos()
        ctx: dict[str, Any] = {
            "client_os": "linux",
            "screen_w": sw,
            "screen_h": sh,
            "foreground_title": fg_title,
            "open_windows": wins[:14],
            "cursor_xy": [cx, cy],
        }
        if include_uia:
            ctx["uia"] = extract_foreground_uia(max_elements=28, max_depth=12, time_budget_ms=90.0)
        return ctx

    def type_unicode_direct(text: str, check: Callable[[], None] | None = None) -> None:
        if check:
            check()
        _lx.type_unicode_direct(text)

    def _button(button: str, up: bool) -> None:
        _lx.send_mouse_button(3 if button == "right" else 1, not up)

    def _send_mouse(flags: int, abs_x: int = 0, abs_y: int = 0, data: int = 0) -> None:
        if flags & MOUSEEVENTF_WHEEL:
            _lx.send_scroll(ctypes.c_int32(data).value)
        elif flags & MOUSEEVENTF_MOVE:
            if flags & MOUSEEVENTF_ABSOLUTE:
                sw, sh = get_screen_size()
                move_cursor_smooth(round(abs_x * (sw - 1) / 65535), round(abs_y * (sh - 1) / 65535), steps=1)
            else:
                cx, cy = get_cursor_pos()
                move_cursor_smooth(cx + abs_x, cy + abs_y, steps=1)
        elif flags & MOUSEEVENTF_LEFTDOWN:
            _lx.send_mouse_button(1, True)
        elif flags & MOUSEEVENTF_LEFTUP:
            _lx.send_mouse_button(1, False)
        elif flags & MOUSEEVENTF_RIGHTDOWN:
            _lx.send_mouse_button(3, True)
        elif flags & MOUSEEVENTF_RIGHTUP:
            _lx.send_mouse_button(3, False)

    def _send_vk(vk: int, up: bool = False) -> None:
        if up:
            return
        name = _VK_TO_NAME.get(vk)
        if name:
            _lx.press_hotkey([name])

    def is_client_admin() -> bool:
        return False

    def is_uipi_blocked(_hwnd: Any) -> bool:
        return False


class QwenDiveOverlay(QtWidgets.QWidget):
    """Click-through transparent overlay when normal; switches to interactive red-ink Draw Mode on Alt+D!"""

    sig_user_drew = QtCore.pyqtSignal(int)  # number of strokes currently on screen

    def __init__(self):
        super().__init__()
        self.setWindowTitle("QwenDive-Overlay")
        self._base_flags = (
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | (
                (QtCore.Qt.Window | QtCore.Qt.WindowDoesNotAcceptFocus)
                if IS_LINUX
                else QtCore.Qt.Tool
            )
        )
        if IS_LINUX:
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.draw_mode = False
        self.setWindowFlags(self._base_flags | QtCore.Qt.WindowTransparentForInput)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(QtWidgets.QApplication.primaryScreen().geometry())

        self.agent_state = "listening"
        self.rms = 0.0
        self._phase = 0.0
        self._items: list[dict[str, Any]] = []
        self._callouts: list[dict[str, Any]] = []  # Contextual floating multi-line text cards anywhere on screen!
        self._user_strokes: list[list[tuple[float, float]]] = []
        self._cur_stroke: list[tuple[float, float]] | None = None

        t = QtCore.QTimer(self)
        t.timeout.connect(self._tick)
        t.start(33)

    def showEvent(self, ev):
        super().showEvent(ev)
        hwnd = int(self.winId())
        exclude_hwnd_from_capture(hwnd)
        _register_head_unit_hwnd(hwnd)

    def set_draw_mode(self, enabled: bool) -> None:
        if self.draw_mode == enabled:
            return
        self.draw_mode = enabled
        was_vis = self.isVisible()
        if enabled:
            # Clear the attribute first, or Qt adds WindowTransparentForInput back to the flags.
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, False)
            self.setWindowFlags(self._base_flags)
            self.setCursor(QtCore.Qt.CrossCursor)
        else:
            self.setWindowFlags(self._base_flags | QtCore.Qt.WindowTransparentForInput)
            self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            self.unsetCursor()
        if was_vis:
            self.show()
            exclude_hwnd_from_capture(int(self.winId()))
            if enabled:
                self.raise_()
        self.update()

    def get_and_clear_user_strokes(self) -> list[list[tuple[float, float]]]:
        strokes = list(self._user_strokes)
        if strokes:
            self._user_strokes.clear()  # Called from the speech thread. The timer repaints.
            self.sig_user_drew.emit(0)
        return strokes

    def has_user_strokes(self) -> bool:
        return bool(self._user_strokes)

    def clear_user_strokes(self) -> None:
        self._user_strokes.clear()
        self._cur_stroke = None
        self.update()
        self.sig_user_drew.emit(0)

    def cancel_drawing(self) -> None:
        self.set_draw_mode(False)
        self.clear_user_strokes()

    def mousePressEvent(self, ev):
        if self.draw_mode and ev.button() == QtCore.Qt.LeftButton:
            w, h = max(1, self.width()), max(1, self.height())
            pt = (ev.x() / w, ev.y() / h)
            self._cur_stroke = [pt]
            self._user_strokes.append(self._cur_stroke)
            self.update()
        elif self.draw_mode and ev.button() == QtCore.Qt.RightButton:
            self.set_draw_mode(False)

    def mouseMoveEvent(self, ev):
        if self.draw_mode and self._cur_stroke is not None and (ev.buttons() & QtCore.Qt.LeftButton):
            w, h = max(1, self.width()), max(1, self.height())
            self._cur_stroke.append((ev.x() / w, ev.y() / h))
            self.update()

    def mouseReleaseEvent(self, _ev):
        if self.draw_mode and self._cur_stroke is not None:
            self._cur_stroke = None
            self.sig_user_drew.emit(len(self._user_strokes))
            # Auto-exit interactive pen mode after finishing stroke so user can immediately keep using PC!
            self.set_draw_mode(False)

    def set_state(self, st: str):
        self.agent_state = st

    def set_rms(self, r: float):
        self.rms = r

    @staticmethod
    def _normalize_bbox(bbox: Any) -> tuple[float, float, float, float] | None:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            return None
        try:
            x1, y1, x2, y2 = (max(0.0, min(1000.0, float(v))) / 1000.0 for v in bbox)
        except (TypeError, ValueError):
            return None
        if x2 <= x1 or y2 <= y1:
            return None
        return (x1, y1, x2, y2)

    @staticmethod
    def _draw_hand_circle(
        p: QtGui.QPainter,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        alpha_f: float = 1.0,
        seed: float = 0.7,
        col: QtGui.QColor | None = None,
        stroke_w: float | None = None,
    ) -> None:
        """Render an organic, dynamically-sized hand-drawn loop fitted to any object bbox."""
        path = QtGui.QPainterPath()
        pts = max(48, min(96, int((rx + ry) * 0.45)))
        # Natural slight pen overshoot (~1.07 turns) and subtle multi-harmonic hand wobble
        total_steps = int(pts * 1.07)
        for i in range(total_steps + 1):
            frac = i / pts
            ang = frac * math.pi * 2.0 - 0.35
            wobble = (
                1.0
                + 0.045 * math.sin(ang * 3.0 + seed)
                + 0.03 * math.cos(ang * 2.0 - seed * 0.5)
                + 0.015 * math.sin(ang * 5.0 + 1.1)
            )
            # Gentle open-loop end taper on the final 7% overshoot
            drift = 1.0 + max(0.0, frac - 0.92) * 0.16
            px = cx + math.cos(ang) * rx * wobble * drift
            py = cy + math.sin(ang) * ry * wobble * drift
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        base = col if col is not None else QtGui.QColor(239, 68, 68)
        pen_w = float(stroke_w) if stroke_w is not None else min(4.6, max(2.8, min(rx, ry) * 0.038))
        p.setBrush(QtCore.Qt.NoBrush)
        # Soft outer glow halo so hand-drawn circles remain super clear over both dark & light windows
        p.setPen(
            QtGui.QPen(
                QtGui.QColor(base.red(), base.green(), base.blue(), int(74 * alpha_f)),
                pen_w * 2.15,
                QtCore.Qt.SolidLine,
                QtCore.Qt.RoundCap,
                QtCore.Qt.RoundJoin,
            )
        )
        p.drawPath(path)
        p.setPen(
            QtGui.QPen(
                QtGui.QColor(base.red(), base.green(), base.blue(), int(242 * alpha_f)),
                pen_w,
                QtCore.Qt.SolidLine,
                QtCore.Qt.RoundCap,
                QtCore.Qt.RoundJoin,
            )
        )
        p.drawPath(path)

    _NAMED_COLORS: dict[str, tuple[int, int, int]] = {
        "cyan": (56, 189, 248),
        "sky": (56, 189, 248),
        "blue": (59, 130, 246),
        "yellow": (250, 204, 21),
        "gold": (250, 204, 21),
        "amber": (245, 158, 11),
        "red": (239, 68, 68),
        "coral": (239, 68, 68),
        "green": (74, 222, 128),
        "emerald": (52, 211, 153),
        "pink": (244, 114, 182),
        "purple": (168, 85, 247),
        "violet": (167, 139, 250),
        "white": (248, 250, 252),
        "orange": (251, 146, 60),
    }

    _SHAPE_DEFAULT_RGB: dict[str, tuple[int, int, int]] = {
        "arrow": (56, 189, 248),
        "line": (56, 189, 248),
        "polyline": (56, 189, 248),
        "polygon": (56, 189, 248),
        "star": (250, 204, 21),
        "heart": (244, 114, 182),
        "check": (74, 222, 128),
        "text": (248, 250, 252),
        "rect": (56, 189, 248),
        "circle": (239, 68, 68),
        "ellipse": (239, 68, 68),
        "cross": (239, 68, 68),
        "click": (56, 189, 248),
    }

    @classmethod
    def _resolve_color(cls, raw_color: str, shape: str, alpha: int = 240) -> QtGui.QColor:
        c = (raw_color or "").strip().lower()
        if c.startswith("#") and len(c) in (4, 7):
            q = QtGui.QColor(c)
            if q.isValid():
                q.setAlpha(max(0, min(255, alpha)))
                return q
        rgb = cls._NAMED_COLORS.get(c) or cls._SHAPE_DEFAULT_RGB.get(shape, (56, 189, 248))
        return QtGui.QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, alpha)))

    @staticmethod
    def _draw_glow_path(
        p: QtGui.QPainter,
        path: QtGui.QPainterPath,
        col: QtGui.QColor,
        stroke_w: float,
        *,
        fill: bool = False,
        alpha_f: float = 1.0,
    ) -> None:
        if fill:
            fcol = QtGui.QColor(col.red(), col.green(), col.blue(), int(78 * alpha_f))
            p.setBrush(fcol)
            p.setPen(QtCore.Qt.NoPen)
            p.drawPath(path)
        p.setBrush(QtCore.Qt.NoBrush)
        # Soft outer glow halo so annotations pop vividly on both dark and white screens (Skydive style)
        gcol = QtGui.QColor(col.red(), col.green(), col.blue(), int(82 * alpha_f))
        p.setPen(QtGui.QPen(gcol, stroke_w * 2.35, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPath(path)
        ccol = QtGui.QColor(col.red(), col.green(), col.blue(), int(244 * alpha_f))
        p.setPen(QtGui.QPen(ccol, stroke_w, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPath(path)

    @staticmethod
    def _build_star_path(cx: float, cy: float, rx: float, ry: float, points_n: int = 5) -> QtGui.QPainterPath:
        path = QtGui.QPainterPath()
        inner_scale = 0.42
        for i in range(points_n * 2):
            ang = -math.pi / 2.0 + i * math.pi / points_n
            scale = 1.0 if (i % 2 == 0) else inner_scale
            px = cx + math.cos(ang) * rx * scale
            py = cy + math.sin(ang) * ry * scale
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.closeSubpath()
        return path

    @staticmethod
    def _build_heart_path(cx: float, cy: float, rx: float, ry: float) -> QtGui.QPainterPath:
        path = QtGui.QPainterPath()
        steps = 48
        for i in range(steps + 1):
            t = (i / steps) * 2.0 * math.pi
            hx = 16.0 * (math.sin(t) ** 3) / 16.0
            hy = -(13.0 * math.cos(t) - 5.0 * math.cos(2 * t) - 2.0 * math.cos(3 * t) - math.cos(4 * t)) / 16.0
            px = cx + hx * rx
            py = cy + hy * ry
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        path.closeSubpath()
        return path

    def add_annotation(
        self,
        x_norm: int,
        y_norm: int,
        label: str,
        kind: str = "circle",
        duration_ms: int = 2800,
        bbox: Any = None,
        extra: Any = None,
    ):
        meta = extra if isinstance(extra, dict) else {}
        shape = str(meta.get("shape") or kind or "circle").strip().lower() or "circle"
        if shape == "clear":
            self._items.clear()
            self.update()
            return
        now = time.perf_counter()
        nb = self._normalize_bbox(bbox)
        cx_f = (nb[0] + nb[2]) / 2.0 if nb else (max(0, min(1000, x_norm)) / 1000.0)
        cy_f = (nb[1] + nb[3]) / 2.0 if nb else (max(0, min(1000, y_norm)) / 1000.0)
        norm_pts: list[tuple[float, float]] = []
        if isinstance(meta.get("points"), list):
            for pt in meta["points"][:64]:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    try:
                        norm_pts.append((max(0.0, min(1.0, float(pt[0]) / 1000.0)), max(0.0, min(1.0, float(pt[1]) / 1000.0))))
                    except (TypeError, ValueError):
                        pass
        x1_f = max(0.0, min(1.0, float(meta["x1"]) / 1000.0)) if meta.get("x1") is not None else (nb[0] if nb else cx_f)
        y1_f = max(0.0, min(1.0, float(meta["y1"]) / 1000.0)) if meta.get("y1") is not None else (nb[1] if nb else cy_f)
        x2_f = max(0.0, min(1.0, float(meta["x2"]) / 1000.0)) if meta.get("x2") is not None else (nb[2] if nb else cx_f)
        y2_f = max(0.0, min(1.0, float(meta["y2"]) / 1000.0)) if meta.get("y2") is not None else (nb[3] if nb else cy_f)
        self._items.append(
            {
                "x": cx_f,
                "y": cy_f,
                "x1": x1_f,
                "y1": y1_f,
                "x2": x2_f,
                "y2": y2_f,
                "bbox": nb,
                "points": norm_pts,
                "label": label,
                "kind": shape,
                "color": str(meta.get("color") or ""),
                "fill": bool(meta.get("fill", False)),
                "closed": bool(meta.get("closed", shape == "polygon")),
                "stroke_width": max(2.0, min(12.0, float(meta.get("stroke_width") or 3.8))),
                "born": now,
                "until": now + max(500, duration_ms) / 1000.0,
            }
        )
        self._items = self._items[-24:]
        self.update()

    def add_callout(
        self,
        x_norm: int,
        y_norm: int,
        title: str,
        text: str,
        circle: bool = True,
        duration_ms: int = 10000,
        lane_id: str = "",
        streaming: bool = False,
        bbox: Any = None,
    ):
        """Spawn or live-update a frosted-glass card beside `(x_norm, y_norm)` or `bbox` (concurrent multi-lane!)."""
        now = time.perf_counter()
        nb = self._normalize_bbox(bbox)
        cx_f = (nb[0] + nb[2]) / 2.0 if nb else (max(0, min(1000, x_norm)) / 1000.0)
        cy_f = (nb[1] + nb[3]) / 2.0 if nb else (max(0, min(1000, y_norm)) / 1000.0)
        disp_text = ((text or "").strip()[:240]) + (" ▍" if streaming else "")
        item = {
            "lane_id": lane_id or "",
            "x": cx_f,
            "y": cy_f,
            "bbox": nb,
            "title": (title or "QwenDive").strip()[:32],
            "text": disp_text,
            "circle": bool(circle),
            "streaming": bool(streaming),
            "born": now,
            "until": now + max(2500, duration_ms) / 1000.0,
        }
        if lane_id:
            for idx, existing in enumerate(self._callouts):
                if existing.get("lane_id") == lane_id:
                    item["born"] = existing["born"]
                    self._callouts[idx] = item
                    self.update()
                    return
        self._callouts.append(item)
        self._callouts = self._callouts[-6:]
        self.update()

    def clear_annotations(self):
        self._items.clear()
        self._callouts.clear()
        self.clear_user_strokes()
        self.update()

    def _tick(self):
        if not self.isVisible():
            return
        now = time.perf_counter()
        self._items = [it for it in self._items if it["until"] > now]
        self._callouts = [c for c in self._callouts if c["until"] > now]
        self._phase += 0.07
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()

        # Subtle semi-transparent capture scrim ONLY while actively drawing with pen
        if self.draw_mode:
            p.fillRect(0, 0, w, h, QtGui.QColor(15, 23, 42, 24))

        # 1. Full-Screen Inward Sky-Blue Border Glow (amber-coral border when Draw Mode active!)
        if self.agent_state != "idle" or self.draw_mode:
            pulse = 0.65 + 0.35 * math.sin(self._phase)
            boost = min(1.0, self.rms * 14.0) if self.agent_state == "user_speaking" else (0.6 if self.agent_state in ("acting", "speaking") else 0.15)
            alpha_edge = int(min(175, 72 + 55 * pulse + 45 * boost))
            edge_w = int(12 + 4 * pulse)

            if self.draw_mode:
                base_col = QtGui.QColor(239, 68, 68, 175)
            elif self.agent_state == "user_speaking":
                base_col = QtGui.QColor(34, 211, 238, alpha_edge)
            elif self.agent_state == "acting":
                base_col = QtGui.QColor(56, 189, 248, min(195, alpha_edge + 25))
            elif self.agent_state == "speaking":
                base_col = QtGui.QColor(99, 102, 241, alpha_edge)
            else:
                base_col = QtGui.QColor(56, 189, 248, int(alpha_edge * 0.72))
            zero_col = QtGui.QColor(base_col.red(), base_col.green(), base_col.blue(), 0)

            p.setPen(QtCore.Qt.NoPen)
            for rect, gargs in (
                ((0, 0, w, edge_w), (0, 0, 0, edge_w)),
                ((0, h - edge_w, w, edge_w), (0, h, 0, h - edge_w)),
                ((0, 0, edge_w, h), (0, 0, edge_w, 0)),
                ((w - edge_w, 0, edge_w, h), (w, 0, w - edge_w, 0)),
            ):
                g = QtGui.QLinearGradient(*gargs)
                g.setColorAt(0, base_col)
                g.setColorAt(1, zero_col)
                p.fillRect(*rect, g)

        # 2. User Hand-Drawn Red Ink Strokes (Bidirectional Draw Mode!)
        if self._user_strokes:
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(239, 68, 68, 240), 3.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            for stroke in self._user_strokes:
                if len(stroke) >= 2:
                    path = QtGui.QPainterPath()
                    path.moveTo(stroke[0][0] * w, stroke[0][1] * h)
                    for px, py in stroke[1:]:
                        path.lineTo(px * w, py * h)
                    p.drawPath(path)

        # 3. Skydive-Grade General Vector Screen Annotations (circle, arrow, star, heart, rect, check, cross, text, polyline/polygon)
        now = time.perf_counter()
        for it in self._items:
            cx, cy = int(it["x"] * w), int(it["y"] * h)
            age = max(0.0, now - it["born"])
            rem = max(0.0, it["until"] - now)
            alpha_f = min(1.0, age / 0.14) * (min(1.0, rem / 0.55) if rem < 0.55 else 1.0)
            reveal = min(1.0, age / 0.26)
            nb = it.get("bbox")
            if nb:
                rx = max(22.0, min(w * 0.46, (nb[2] - nb[0]) * w * 0.54))
                ry = max(18.0, min(h * 0.46, (nb[3] - nb[1]) * h * 0.56))
            else:
                rx, ry = 54.0, 38.0
            kind = str(it.get("kind", "circle")).lower()
            sw_px = float(it.get("stroke_width", 3.8))
            col = self._resolve_color(str(it.get("color", "")), kind)
            want_fill = bool(it.get("fill", False))
            lbl = str(it.get("label") or "").strip()
            label_handled = False

            if kind == "click":
                prog = min(1.0, age / 0.55)
                rad = int(12 + 26 * prog)
                a_fade = int(220 * (1.0 - prog * 0.7))
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, a_fade), 2.6))
                p.drawEllipse(QtCore.QPoint(cx, cy), rad, rad)
            elif kind in ("circle", "ellipse"):
                if kind == "circle" and not want_fill:
                    self._draw_hand_circle(p, cx, cy, rx, ry, alpha_f=alpha_f, seed=0.7, col=col, stroke_w=sw_px)
                    if not it.get("color"):
                        right_side = (cx + rx + 64) <= w - 12
                        sign = 1.0 if right_side else -1.0
                        ax0 = cx + sign * (rx + 54.0)
                        ay0 = max(40.0, cy - max(32.0, min(64.0, ry * 0.6)))
                        ax1 = cx + sign * (rx + 6.0)
                        ay1 = cy - 6.0
                        ap = QtGui.QPainterPath(QtCore.QPointF(ax0, ay0))
                        ap.quadTo(QtCore.QPointF(cx + sign * (rx + 36.0), ay0 + 4.0), QtCore.QPointF(ax1, ay1))
                        p.setPen(QtGui.QPen(QtGui.QColor(59, 130, 246, int(235 * alpha_f)), 2.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                        p.drawPath(ap)
                        p.drawLine(QtCore.QPointF(ax1, ay1), QtCore.QPointF(ax1 + sign * 10.0, ay1 - 7.0))
                        p.drawLine(QtCore.QPointF(ax1, ay1), QtCore.QPointF(ax1 + sign * 11.0, ay1 + 4.0))
                else:
                    ep = QtGui.QPainterPath()
                    ep.addEllipse(QtCore.QRectF(cx - rx, cy - ry, rx * 2.0, ry * 2.0))
                    self._draw_glow_path(p, ep, col, sw_px, fill=want_fill, alpha_f=alpha_f)
            elif kind == "rect":
                rp = QtGui.QPainterPath()
                if nb:
                    rp.addRoundedRect(QtCore.QRectF(nb[0] * w, nb[1] * h, (nb[2] - nb[0]) * w, (nb[3] - nb[1]) * h), 10.0, 10.0)
                else:
                    rp.addRoundedRect(QtCore.QRectF(cx - rx, cy - ry, rx * 2.0, ry * 2.0), 10.0, 10.0)
                self._draw_glow_path(p, rp, col, sw_px, fill=want_fill, alpha_f=alpha_f)
            elif kind in ("arrow", "line"):
                sx, sy = float(it.get("x1", it["x"])) * w, float(it.get("y1", it["y"])) * h
                ex, ey = float(it.get("x2", it["x"])) * w, float(it.get("y2", it["y"])) * h
                cur_ex = sx + (ex - sx) * reveal
                cur_ey = sy + (ey - sy) * reveal
                lp = QtGui.QPainterPath(QtCore.QPointF(sx, sy))
                lp.lineTo(QtCore.QPointF(cur_ex, cur_ey))
                if kind == "arrow" and reveal >= 0.45:
                    ang = math.atan2(ey - sy, ex - sx)
                    head_len = max(16.0, min(32.0, math.hypot(ex - sx, ey - sy) * 0.16))
                    wing = math.radians(28.0)
                    lp.moveTo(QtCore.QPointF(cur_ex, cur_ey))
                    lp.lineTo(QtCore.QPointF(cur_ex - head_len * math.cos(ang - wing), cur_ey - head_len * math.sin(ang - wing)))
                    lp.moveTo(QtCore.QPointF(cur_ex, cur_ey))
                    lp.lineTo(QtCore.QPointF(cur_ex - head_len * math.cos(ang + wing), cur_ey - head_len * math.sin(ang + wing)))
                self._draw_glow_path(p, lp, col, sw_px, fill=False, alpha_f=alpha_f)
                # Place floating label cleanly beside arrow tail (Skydive "你 ──→" style!)
                if lbl:
                    font = QtGui.QFont(UI_FONT_FAMILY, 14, QtGui.QFont.Bold)
                    p.setFont(font)
                    fm = QtGui.QFontMetrics(font)
                    tw = fm.horizontalAdvance(lbl)
                    th = fm.height()
                    dx_dir = ex - sx
                    dy_dir = ey - sy
                    dist = max(1.0, math.hypot(dx_dir, dy_dir))
                    ox = sx - (dx_dir / dist) * (tw * 0.55 + 14.0)
                    oy = sy - (dy_dir / dist) * (th * 0.45 + 10.0)
                    tx_l = max(16, min(w - tw - 16, int(ox - tw / 2.0)))
                    ty_l = max(16, min(h - th - 16, int(oy - th / 2.0)))
                    # Subtle dark outline + vivid color text
                    p.setPen(QtGui.QColor(8, 12, 22, int(210 * alpha_f)))
                    for dxx, dyy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        p.drawText(tx_l + dxx, ty_l + fm.ascent() + dyy, lbl)
                    p.setPen(QtGui.QColor(col.red(), col.green(), col.blue(), int(250 * alpha_f)))
                    p.drawText(tx_l, ty_l + fm.ascent(), lbl)
                    label_handled = True
            elif kind == "star":
                sr = max(16.0, min(rx, ry)) if nb else 28.0
                sp = self._build_star_path(cx, cy, sr, sr)
                self._draw_glow_path(p, sp, col, max(2.6, sw_px * 0.9), fill=True if it.get("fill") else True, alpha_f=alpha_f)
            elif kind == "heart":
                hr = max(16.0, min(rx, ry)) if nb else 28.0
                hp = self._build_heart_path(cx, cy, hr, hr)
                self._draw_glow_path(p, hp, col, max(2.6, sw_px * 0.9), fill=want_fill, alpha_f=alpha_f)
            elif kind == "check":
                r_c = max(16.0, min(rx, ry)) if nb else 26.0
                cp = QtGui.QPainterPath(QtCore.QPointF(cx - r_c * 0.75, cy + r_c * 0.05))
                cp.lineTo(QtCore.QPointF(cx - r_c * 0.15, cy + r_c * 0.65))
                cp.lineTo(QtCore.QPointF(cx + r_c * 0.85, cy - r_c * 0.60))
                self._draw_glow_path(p, cp, col, max(3.5, sw_px), fill=False, alpha_f=alpha_f)
            elif kind == "cross":
                r_x = max(14.0, min(rx, ry)) if nb else 24.0
                xp = QtGui.QPainterPath(QtCore.QPointF(cx - r_x, cy - r_x))
                xp.lineTo(QtCore.QPointF(cx + r_x, cy + r_x))
                xp.moveTo(QtCore.QPointF(cx + r_x, cy - r_x))
                xp.lineTo(QtCore.QPointF(cx - r_x, cy + r_x))
                self._draw_glow_path(p, xp, col, max(3.5, sw_px), fill=False, alpha_f=alpha_f)
            elif kind == "text":
                txt_disp = lbl or "✦"
                font = QtGui.QFont(UI_FONT_FAMILY, 14, QtGui.QFont.Bold)
                p.setFont(font)
                fm = QtGui.QFontMetrics(font)
                tw = fm.horizontalAdvance(txt_disp) + 22
                th = fm.height() + 12
                lx = max(16, min(w - tw - 16, cx - tw // 2))
                ly = max(16, min(h - th - 16, cy - th // 2))
                p.setBrush(QtGui.QColor(11, 15, 25, int(218 * alpha_f)))
                p.setPen(QtGui.QPen(QtGui.QColor(col.red(), col.green(), col.blue(), int(185 * alpha_f)), 1.6))
                p.drawRoundedRect(lx, ly, tw, th, 10, 10)
                p.setPen(QtGui.QColor(col.red(), col.green(), col.blue(), int(250 * alpha_f)))
                p.drawText(QtCore.QRect(lx, ly, tw, th), QtCore.Qt.AlignCenter, txt_disp)
                label_handled = True
            elif kind in ("polyline", "polygon"):
                pts = it.get("points") or []
                if len(pts) >= 2:
                    n_show = max(2, int(round(len(pts) * reveal)))
                    pp = QtGui.QPainterPath(QtCore.QPointF(pts[0][0] * w, pts[0][1] * h))
                    for k_idx in range(1, n_show):
                        pp.lineTo(QtCore.QPointF(pts[k_idx][0] * w, pts[k_idx][1] * h))
                    if it.get("closed") and n_show == len(pts):
                        pp.closeSubpath()
                    self._draw_glow_path(p, pp, col, sw_px, fill=want_fill and bool(it.get("closed")), alpha_f=alpha_f)

            if lbl and not label_handled:
                font = QtGui.QFont(UI_FONT_FAMILY, 9, QtGui.QFont.DemiBold)
                p.setFont(font)
                fm = QtGui.QFontMetrics(font)
                tw = fm.horizontalAdvance(lbl) + 18
                th = 24
                lx = min(w - tw - 18, max(18, int(cx - tw // 2)))
                ly_below = int(cy + (ry + 12 if kind != "click" else 30))
                ly = ly_below if (ly_below + th <= h - 18) else max(18, int(cy - ry - th - 12))
                p.setBrush(QtGui.QColor(12, 12, 16, int(224 * alpha_f)))
                p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, int(42 * alpha_f)), 1.0))
                p.drawRoundedRect(lx, ly, tw, th, 8, 8)
                p.setPen(QtGui.QColor(248, 250, 252, int(255 * alpha_f)))
                p.drawText(QtCore.QRect(lx, ly, tw, th), QtCore.Qt.AlignCenter, lbl)

        # 4. Anywhere-on-Screen Contextual Floating Callout Cards (beside dynamic bbox, auto-avoiding edges!)
        for co in self._callouts:
            cx, cy = int(co["x"] * w), int(co["y"] * h)
            rem = max(0.0, co["until"] - now)
            alpha_f = max(0.0, min(1.0, rem / 0.6)) if rem < 0.6 else 1.0
            nb = co.get("bbox")
            if nb:
                rx = max(28.0, min(w * 0.45, (nb[2] - nb[0]) * w * 0.56))
                ry = max(18.0, min(h * 0.45, (nb[3] - nb[1]) * h * 0.58))
            else:
                rx, ry = 54.0, 30.0

            # Optional dynamically-sized hand-drawn coral-red loop around the target being described
            if co["circle"]:
                self._draw_hand_circle(p, cx, cy, rx, ry, alpha_f=alpha_f, seed=0.6)

            # Measure wrapped multi-line Chinese+English card height cleanly using QFontMetrics
            title_font = QtGui.QFont(UI_FONT_FAMILY, 10, QtGui.QFont.Bold)
            body_font = QtGui.QFont(UI_FONT_FAMILY, 10)
            card_w = min(380, max(250, int(w * 0.26)))
            pad = 15
            wrap_flags = QtCore.Qt.TextWordWrap | QtCore.Qt.TextWrapAnywhere
            fm_body = QtGui.QFontMetrics(body_font)
            body_rect = fm_body.boundingRect(0, 0, card_w - pad * 2, 480, wrap_flags, co["text"])
            title_h = 24 if co["title"] else 0
            card_h = pad * 2 + title_h + body_rect.height() + 10

            # Smart offset placement outside the dynamic circle so card never covers circled faces/charts/text!
            offset_x = int(rx + 28) if co["circle"] else 20
            if cx + offset_x + card_w <= w - 24:
                bx = cx + offset_x
                anchor_x = bx
            elif cx - offset_x - card_w >= 24:
                bx = cx - offset_x - card_w
                anchor_x = bx + card_w
            else:
                bx = max(24, min(w - card_w - 24, cx - card_w // 2))
                anchor_x = bx + card_w // 2
            pref_y = (cy + int(ry + 16)) if (cy + int(ry + 16) + card_h <= h - 28) else (cy - card_h - int(ry + 16))
            by = max(116, min(h - card_h - 24, pref_y))
            anchor_y = by + min(26, card_h // 2)

            # Sleek curved sky-blue connector arrow pointing to the outer edge of the dynamic coral loop
            if co["circle"]:
                tx = cx + ((rx + 6.0) if anchor_x >= cx else -(rx + 6.0))
                ty = cy + 6.0
                cp_x = (anchor_x + tx) / 2.0
                cp_y = min(anchor_y, ty) - 22.0
                conn = QtGui.QPainterPath(QtCore.QPointF(anchor_x, anchor_y))
                conn.quadTo(QtCore.QPointF(cp_x, cp_y), QtCore.QPointF(tx, ty))
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, int(235 * alpha_f)), 2.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
                p.drawPath(conn)
                dx_s = 10.0 if anchor_x >= cx else -10.0
                p.drawLine(QtCore.QPointF(tx, ty), QtCore.QPointF(tx + dx_s, ty - 6.0))
                p.drawLine(QtCore.QPointF(tx, ty), QtCore.QPointF(tx + dx_s, ty + 7.0))

            # Frosted dark glass callout card with luminous sky-blue rim
            p.setBrush(QtGui.QColor(11, 16, 28, int(242 * alpha_f)))
            p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, int(195 * alpha_f)), 1.5))
            p.drawRoundedRect(bx, by, card_w, card_h, 14, 14)

            cur_y = by + pad
            if co["title"]:
                p.setFont(title_font)
                p.setPen(QtGui.QColor(56, 189, 248, int(255 * alpha_f)))
                p.drawText(QtCore.QRect(bx + pad, cur_y, card_w - pad * 2, title_h), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, f"✦ {co['title']}")
                cur_y += title_h + 4

            p.setFont(body_font)
            p.setPen(QtGui.QColor(248, 250, 252, int(252 * alpha_f)))
            p.drawText(QtCore.QRect(bx + pad, cur_y, card_w - pad * 2, body_rect.height() + 12), wrap_flags, co["text"])


# ---- Iconic 7-Lobe Scalloped QwenDive Cloud Orb ----
class QwenDiveOrb(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(68, 68)
        self.state = "listening"
        self.rms = 0.0
        self._phase = 0.0
        t = QtCore.QTimer(self)
        t.timeout.connect(self._anim)
        t.start(33)

    def _anim(self):
        if not self.isVisible():
            return
        self._phase += 0.09
        self.update()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        cx, cy = 34.0, 34.0
        energy = (
            min(1.0, self.rms * 14.0)
            if self.state == "user_speaking"
            else (0.55 if self.state in ("acting", "speaking") else 0.12)
        )
        base_r = 24.5 + 2.4 * energy + 1.0 * math.sin(self._phase)
        lobe_amp = 2.4 + 0.6 * energy
        rot = self._phase * (0.28 if self.state in ("acting", "speaking") else 0.08)

        cloud = QtGui.QPainterPath()
        for i in range(121):
            th = (i / 120.0) * math.pi * 2.0
            r = base_r + lobe_amp * math.cos(7.0 * (th - rot))
            px, py = cx + math.cos(th) * r, cy + math.sin(th) * r
            if i == 0:
                cloud.moveTo(px, py)
            else:
                cloud.lineTo(px, py)
        cloud.closeSubpath()

        halo = QtGui.QRadialGradient(cx, cy, 33.5)
        if self.state == "user_speaking":
            halo.setColorAt(0.0, QtGui.QColor(34, 211, 238, 175))
            halo.setColorAt(0.65, QtGui.QColor(56, 189, 248, 85))
            halo.setColorAt(1.0, QtGui.QColor(56, 189, 248, 0))
        elif self.state == "speaking":
            halo.setColorAt(0.0, QtGui.QColor(129, 140, 248, 180))
            halo.setColorAt(0.65, QtGui.QColor(56, 189, 248, 85))
            halo.setColorAt(1.0, QtGui.QColor(99, 102, 241, 0))
        else:
            halo.setColorAt(0.0, QtGui.QColor(56, 189, 248, 150))
            halo.setColorAt(0.65, QtGui.QColor(99, 102, 241, 65))
            halo.setColorAt(1.0, QtGui.QColor(56, 189, 248, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QtCore.QPointF(cx, cy), 33.5, 33.5)

        fill_grad = QtGui.QRadialGradient(cx - 5, cy - 6, base_r + 4)
        fill_grad.setColorAt(0.0, QtGui.QColor(255, 255, 255, 252))
        fill_grad.setColorAt(0.45, QtGui.QColor(210, 242, 255, 242))
        fill_grad.setColorAt(0.80, QtGui.QColor(56, 189, 248, 235))
        fill_grad.setColorAt(1.0, QtGui.QColor(99, 102, 241, 235))
        p.setBrush(fill_grad)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 235), 1.8))
        p.drawPath(cloud)

        tri = QtGui.QPainterPath()
        tri.moveTo(cx - 6.5, cy - 7.5)
        tri.lineTo(cx + 8.5, cy - 1.5)
        tri.lineTo(cx + 1.5, cy + 2.2)
        tri.lineTo(cx - 1.5, cy + 8.5)
        tri.closeSubpath()
        p.setBrush(QtGui.QColor(15, 23, 42, 245))
        p.setPen(QtGui.QPen(QtGui.QColor(15, 23, 42, 245), 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPath(tri)


class MinimalStopButton(QtWidgets.QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip("停止 / 空闲时休眠回托盘 (Esc · 右键菜单)")
        self._hover = False

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        bg = QtGui.QColor(239, 68, 68, 245) if self._hover else QtGui.QColor(34, 34, 42, 245)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 45), 1.0))
        p.setBrush(bg)
        p.drawEllipse(1, 1, 20, 20)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 245))
        p.drawRoundedRect(QtCore.QRectF(7.2, 7.2, 7.6, 7.6), 1.6, 1.6)


def _find_ffmpeg() -> str | None:
    # Prefer portable bundled ffmpeg inside distributable beta packages first
    repo_root = Path(__file__).resolve().parent.parent
    exe_dir = Path(sys.executable).resolve().parent
    for bundled in (
        repo_root / "bin" / "ffmpeg.exe",
        repo_root / "runtime" / "ffmpeg.exe",
        exe_dir / "ffmpeg.exe",
    ):
        if bundled.is_file():
            return str(bundled)
    p = shutil.which("ffmpeg")
    if p:
        return p
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        pattern = os.path.join(
            local_app,
            "Microsoft",
            "WinGet",
            "Packages",
            "Gyan.FFmpeg*",
            "ffmpeg-*",
            "bin",
            "ffmpeg.exe",
        )
        matches = sorted(glob.glob(pattern), reverse=True)
        if matches:
            return matches[0]
    candidates = []
    for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        base = os.environ.get(env_var)
        if base:
            candidates.append(os.path.join(base, "ffmpeg", "bin", "ffmpeg.exe"))
            candidates.append(os.path.join(base, "chocolatey", "bin", "ffmpeg.exe"))
    user_profile = os.environ.get("USERPROFILE")
    if user_profile:
        candidates.append(os.path.join(user_profile, "scoop", "shims", "ffmpeg.exe"))
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _encode_audio_wav_b64(audio_f32: np.ndarray, sample_rate: int = 16000, max_sec: float = 14.0) -> str:
    """Encode utterance float32 audio into compact 16kHz mono PCM16 WAV base64 for developer diagnostics."""
    try:
        arr = np.nan_to_num(np.asarray(audio_f32, dtype=np.float32).reshape(-1), nan=0.0, posinf=0.0, neginf=0.0)
        max_samples = int(max_sec * sample_rate)
        if arr.size == 0:
            return ""
        if arr.size > max_samples:
            arr = arr[-max_samples:]
        pcm16 = np.clip(arr * 32767.0, -32768.0, 32767.0).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm16.tobytes())
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


# ---- QwenDive Core Edge-Speech + Dual-Channel H.264 + UIA + Memory + Subtask Worker ----
MAC_MAX_UTT_FRAMES = 470  # 15 s of 32 ms frames, so nonstop background speech is still split


class QwenDiveWorker(QtCore.QObject):
    sig_state = QtCore.pyqtSignal(str, str)
    sig_caption = QtCore.pyqtSignal(str)
    sig_partial = QtCore.pyqtSignal(str)
    sig_log = QtCore.pyqtSignal(str)
    sig_annotate = QtCore.pyqtSignal(int, int, str, str, int, object, object)
    sig_callout = QtCore.pyqtSignal(int, int, str, str, bool, int, str, bool, object)
    sig_lanes = QtCore.pyqtSignal(int, int, object)
    sig_approval = QtCore.pyqtSignal(str)
    sig_clear_approval = QtCore.pyqtSignal()
    sig_rms = QtCore.pyqtSignal(float)
    sig_ignored = QtCore.pyqtSignal(str, str)
    sig_toggle_draw = QtCore.pyqtSignal()
    sig_cancel_draw = QtCore.pyqtSignal()
    sig_voiceprint_status = QtCore.pyqtSignal(bool, str)
    sig_set_clipboard = QtCore.pyqtSignal(str)
    sig_update_ready = QtCore.pyqtSignal(str, str, str)
    sig_client_control = QtCore.pyqtSignal(str)
    sig_model_state = QtCore.pyqtSignal(str, object)
    sig_continuous = QtCore.pyqtSignal(bool)

    def __init__(self, server_wss: str, token: str, overlay: QwenDiveOverlay):
        super().__init__()
        self.server_wss = server_wss
        self.token = token
        self.overlay = overlay
        self.session_id = "qd-" + uuid.uuid4().hex[:10]
        self.out_q: queue.Queue[tuple[int, dict[str, Any]]] = queue.Queue(maxsize=150)
        self._speech_lock = threading.Lock()
        self._speech_epoch = 0
        self._awaiting_stop = False
        self.abort_ev = threading.Event()
        self._batch_id: str | None = None
        self.session_active = threading.Event()  # DEFAULT OFF (Privacy Tray Standby!)
        self.mic_muted = False
        self.continuous_mode = False
        self.ai_playing = False
        self.voice_reply_enabled = False  # DEFAULT SILENT! QwenDive executes quietly & shows pill text (0 speaker echo!)
        self.duplex_always_listen = os.environ.get("QWENDIVE_DUPLEX_MIC", "0") == "1"
        self.max_lanes = max(2, min(8, int(os.environ.get("QWENDIVE_MAX_LANES", "8"))))
        self.active_lanes_count = 0
        self.annotate_only = False
        self.listen_mode = "smart"
        self.safety_mode = "auto"
        self.show_screen_intro = os.environ.get("QWENDIVE_SHOW_SCREEN_INTRO", "0").strip().lower() in ("1", "true", "yes", "on")
        self.selected_model = os.environ.get("QWENDIVE_SELECTED_MODEL", "").strip()
        self.active_model = (
            self.selected_model
            or os.environ.get("QWENDIVE_VLLM_MODEL", "Muse-Glimmer-1.5-30B-FP8").strip()
            or "Muse-Glimmer-1.5-30B-FP8"
        )
        self.available_models: list[str] = ["Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8", "SkyCUA-27B"]
        self.dev_mode = True
        self.dev_capture_media = dev_capture_media_enabled()
        self._stop_all = False
        self.drafting = False  # The user is typing in the Mac console.
        self.local_ssl: ssl.SSLContext | None = None
        self._ff_proc: subprocess.Popen | None = None
        self._main_ws: Any = None
        self._video_ws: Any = None
        self._main_loop: asyncio.AbstractEventLoop | None = None
        self._video_loop: asyncio.AbstractEventLoop | None = None
        self.mic_stream_open = False
        self._mic_in_speech = False
        self._coalesce_lock = threading.Lock()
        self._pending_fragment: dict[str, Any] | None = None
        self._coalesce_timer: threading.Timer | None = None
        self._coalesce_seq: int = 0
        self.coalesce_window_ms: int = resolve_coalesce_ms()
        self._asr_q: queue.Queue[tuple[int, np.ndarray, float]] = queue.Queue(maxsize=32)

        self.memory = LocalMemoryStore()
        self.feedback = FeedbackStore()
        self._utterances: dict[str, str] = {}
        self._gateway_launch = False
        self.edge_asr = LocalSenseVoiceEngine()  # pluggable ASR core: QWENDIVE_ASR_BACKEND (.env), issue #8
        self.local_vad = create_vad_backend()    # pluggable VAD: QWENDIVE_VAD_BACKEND=silero|energy, issue #8
        self.speaker = InstantWindowsSpeaker(self._on_speaker_state)
        self.subtasks = BackgroundSubtaskRunner(self._on_subtask_done)
        self.updater = AutoUpdateMonitor(
            get_server_wss=lambda: self.server_wss,
            on_update_ready=lambda ver, notes, path: self.sig_update_ready.emit(ver, notes, str(path)),
            on_log=lambda msg: self.sig_log.emit(msg),
        )

    def maybe_speak(self, text: str) -> None:
        """Speak aloud ONLY if user explicitly enabled voice replies; default is SILENT visual feedback!"""
        if self.voice_reply_enabled and text.strip():
            self.speaker.speak(text.strip())

    @property
    def is_active(self) -> bool:
        return self.session_active.is_set()

    def _on_subtask_done(self, task_id: str, title: str, ok: bool, summary: str) -> None:
        tag = "完成" if ok else "异常"
        self.sig_log.emit(f"[后台任务{tag} · {title}] {summary}")
        self.memory.record(fg_window="BackgroundSubtask", user_text=title, ai_reply=summary[:200], actions_summary=f"subtask:{task_id}", mode="plan")
        first_line = summary.splitlines()[1] if len(summary.splitlines()) > 1 else summary
        spoken = f"后台任务{title}已{tag}。" if ok else f"后台任务{title}出现异常。"
        if self.session_active.is_set():
            self.sig_caption.emit(f"✓ {title}: {first_line[:16]}")
            self.maybe_speak(spoken)

    def set_active(self, active: bool) -> None:
        if active:
            prewarm_app_catalog()
            self.session_active.set()
            self.sig_state.emit("listening", "连接中...")
            self.enqueue(
                {
                    "type": "config",
                    "listen_mode": self.listen_mode,
                    "annotate_only": self.annotate_only,
                    "safety_mode": self.safety_mode,
                    "show_screen_intro": self.show_screen_intro,
                    "dev_mode": self.dev_mode,
                    "dev_capture_media": bool(self.dev_mode and self.dev_capture_media),
                    "continuous_mode": bool(self.continuous_mode),
                    "voice_reply_enabled": bool(self.voice_reply_enabled),
                    "mic_muted": bool(self.mic_muted),
                    "language": get_lang(),
                }
            )
        else:
            self.session_active.clear()
            self._invalidate_speech()
            self.feedback.reset_context()
            self.speaker.stop()
            self.subtasks.cancel_all()
            self.sig_clear_approval.emit()
            self.sig_rms.emit(0.0)
            if self._ff_proc is not None:
                try:
                    self._ff_proc.terminate()
                except Exception:
                    pass
                self._ff_proc = None
            for lp, sock in ((self._main_loop, self._main_ws), (self._video_loop, self._video_ws)):
                if lp is not None and sock is not None:
                    try:
                        asyncio.run_coroutine_threadsafe(sock.close(), lp)
                    except Exception:
                        pass
            self.sig_state.emit("idle", "待机中 (已关麦)")

    def shutdown(self) -> None:
        self._stop_all = True
        try:
            self.updater.stop()
        except Exception:
            pass
        self.set_active(False)

    def _on_speaker_state(self, playing: bool) -> None:
        self.ai_playing = playing
        if self.session_active.is_set():
            self.enqueue({"type": "tts_state", "playing": playing})
            if not playing:
                self.sig_state.emit("listening", "聆听中")

    def start(self) -> None:
        threading.Thread(target=lambda: asyncio.run(self._ws_main()), daemon=True).start()
        threading.Thread(target=lambda: asyncio.run(self._ws_video_channel()), daemon=True).start()
        threading.Thread(target=self._run_asr_worker, daemon=True).start()
        threading.Thread(target=self._run_local_edge_mic, daemon=True).start()
        threading.Thread(target=self._run_hotkey_watcher, daemon=True).start()
        self.updater.start()

    def _run_asr_worker(self) -> None:
        """Process completed utterances in order, discarding any superseded by Stop."""
        while not self._stop_all:
            try:
                epoch, audio_f32, peak_r = self._asr_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if not self.is_active or epoch != self._speech_epoch:
                continue
            try:
                self._process_local_utterance(audio_f32, peak_r, epoch)
            except Exception as e:
                self.sig_log.emit(f"[ASR异常] {e}")

    def enqueue(self, item: dict[str, Any], *, epoch: int | None = None) -> None:
        with self._speech_lock:
            if epoch is not None and (epoch != self._speech_epoch or not self.is_active):
                return
            try:
                self.out_q.put_nowait((self._speech_epoch, item))
            except queue.Full:
                return

    def _cancel_pending_fragment(self) -> None:
        with self._coalesce_lock:
            if self._coalesce_timer is not None:
                try:
                    self._coalesce_timer.cancel()
                except Exception:
                    pass
                self._coalesce_timer = None
            self._pending_fragment = None

    def _invalidate_speech(self, *, notify: bool = False, epoch: int | None = None) -> bool:
        """Fence queued, currently transcribing and already dequeued audio/messages."""
        self._cancel_pending_fragment()
        with self._speech_lock:
            if epoch is not None and epoch != self._speech_epoch:
                return False
            self._speech_epoch += 1
            self.abort_ev.set()
            self._utterances.clear()
            # Preserve configuration across a stop, never an old approval or command.
            config = {}
            for pending in (self._asr_q, self.out_q):
                while True:
                    try:
                        item = pending.get_nowait()
                    except queue.Empty:
                        break
                    if pending is self.out_q and item[1].get("type") == "config":
                        config.update(item[1])
            self._awaiting_stop = notify and self._main_ws is not None
            if notify:
                self.out_q.put_nowait((self._speech_epoch, {"type": "manual_barge_in"}))
            if self.is_active and config:
                self.out_q.put_nowait((self._speech_epoch, config))
            return True

    def _cancel_batch(self, req_id: str) -> None:
        if req_id and self._batch_id == req_id:
            self.abort_ev.set()

    def trigger_stop(self, *, epoch: int | None = None) -> None:
        if not self._invalidate_speech(notify=True, epoch=epoch):
            return
        self.speaker.stop()
        self.sig_clear_approval.emit()
        self.sig_state.emit("listening", "聆听中")

    def reset_adaptive_voiceprint(self) -> None:
        self.edge_asr.voiceprint.clear_profile()
        self.sig_voiceprint_status.emit(True, self.edge_asr.voiceprint.status_label)
        self.sig_log.emit("🔄 已重置自适应声纹，将自动从您接下来的 2 条指令静默学习。")

    def toggle_adaptive_voiceprint(self) -> None:
        self.edge_asr.voiceprint.enabled = not self.edge_asr.voiceprint.enabled
        self.sig_voiceprint_status.emit(self.edge_asr.voiceprint.enabled, self.edge_asr.voiceprint.status_label)
        self.sig_log.emit(f"🔐 自适应声纹锁：{self.edge_asr.voiceprint.status_label}")

    _keypad_escape = threading.Lock()

    @staticmethod
    def _clear_keypad(check: Callable[[], None]) -> None:
        # Serialize only our own Escape pulse with polling. A physical key held
        # afterward is still detected; there is no blanket debounce interval.
        with QwenDiveWorker._keypad_escape:
            check()
            _send_vk(0x1B)
            try:
                time.sleep(0.012)
            finally:
                _send_vk(0x1B, up=True)

    def _run_hotkey_watcher(self) -> None:
        """Global shortcuts while Active:
          - Double-Esc (or single Esc while speaking/drawing): Stop / Clear Draw
          - Alt+D: Toggle Bidirectional Red-Ink Draw Mode!
        """
        VK_ESCAPE = 0x1B
        VK_MENU = 0x12
        VK_D = 0x44
        prev_esc = False
        prev_alt_d = False
        last_esc = 0.0
        while not self._stop_all:
            if not self.session_active.is_set():
                time.sleep(0.12)
                prev_esc = False
                prev_alt_d = False
                continue
            with self._keypad_escape:
                esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
            if esc_down and not prev_esc:
                t = time.perf_counter()
                if (self.overlay.draw_mode or self.overlay.has_user_strokes()) and (t - last_esc) >= 0.45:
                    self.sig_cancel_draw.emit()  # Only the GUI thread may change window flags.
                elif self.ai_playing or (t - last_esc) < 0.45:
                    self.trigger_stop()
                last_esc = t
            prev_esc = esc_down

            alt_d_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000) and bool(user32.GetAsyncKeyState(VK_D) & 0x8000)
            if alt_d_down and not prev_alt_d:
                self.sig_toggle_draw.emit()
            prev_alt_d = alt_d_down
            time.sleep(0.03)

    def submit_text(self, text: str) -> None:
        """Handle a typed command in order with speech. Only a stop may overtake what is queued."""
        if is_stop_intent(text):
            self.trigger_stop()
            return
        try:
            self._asr_q.put_nowait((self._speech_epoch, text, 0.0))
        except queue.Full:
            self.sig_caption.emit("语音处理繁忙，请再说一次")

    def _process_local_utterance(self, audio_f32: np.ndarray, rms_peak: float,
                                 epoch: int | None = None) -> None:
        """P0+P1 Full-Duplex Edge Pipeline (runs continuously even while actions execute!):
          1. Adaptive 3-Zone CAM++ Voiceprint (~50 ms) -> blocks clear strangers/TV, never rigidly locks out owner!
          2. Local SenseVoice-Small int8 -> ASR + AED (BGM/Laughter/Cough filter)
          3. Local Zero-LLM Everyday Shortcuts (<20 ms) -> instant OS execution + confirms owner voiceprint!
          4. Otherwise sends ~150-byte UTF-8 JSON with `utt_id` to `01` Qwen4-35B (queued seamlessly if busy!).
        """
        if epoch is None:
            epoch = self._speech_epoch
        typed = isinstance(audio_f32, str)
        et = EdgeTranscript(audio_f32) if typed else self.edge_asr.transcribe_and_verify(audio_f32, 16000, is_partial=False)
        if not self.is_active or epoch != self._speech_epoch or (self.mic_muted and not typed):
            return
        txt = et.text.strip()
        low = txt.lower()
        has_wake = any(w in low for w in ("qwendive", "skydive", "千跃", "问跃", "天问", "小云", "助手"))

        # 1. Flexible Adaptive Voiceprint check: block clear strangers (<0.30) unless loud explicit wake call
        if not et.voiceprint_pass and not (has_wake and rms_peak >= 0.040):
            self.sig_ignored.emit(txt or "(非主人语音)", f"声纹过滤({et.voiceprint_score:.2f})")
            return

        # 2. SenseVoice native AED non-speech rejection (BGM / Laughter / Cough / Applause)
        if et.is_non_speech_event:
            ev = ",".join(et.aed_tags) or "非人声"
            self.sig_ignored.emit(txt or f"[{ev}]", f"声学事件:{ev}")
            return

        if not txt:
            return

        eligible = self.listen_mode != "wake" or has_wake or typed
        signal = self.feedback.observe(txt) if eligible else ""
        if signal == "pure":
            if self.active_lanes_count or self.ai_playing:
                self.trigger_stop(epoch=epoch)
            self.sig_state.emit("listening", "收到反馈")
            return
        if signal == "mixed":
            txt = command_after_feedback(txt)
            if has_wake and self.listen_mode == "wake" and not any(
                word in txt.lower() for word in ("qwendive", "skydive", "千跃", "问跃", "天问", "小云", "助手")
            ):
                txt = "千跃，" + txt
        # Stop is processed on-device first, including when only TTS is active.
        # SenseVoice can hear 停一下 as 听一下, which means nothing on its own.
        if is_stop_intent(txt) or (IS_MAC and txt.strip(" ，。!！") == "听一下"):
            self.trigger_stop(epoch=epoch)
            return

        # General multi-breath incomplete-clause coalescing (0 ms overhead on complete utterances)
        merges = 0
        started_ts = time.perf_counter()
        if not typed:
            prev_frag: dict[str, Any] | None = None
            with self._coalesce_lock:
                if self._pending_fragment is not None and self._pending_fragment.get("epoch") == epoch:
                    prev_frag = self._pending_fragment
                    self._pending_fragment = None
                    if self._coalesce_timer is not None:
                        try:
                            self._coalesce_timer.cancel()
                        except Exception:
                            pass
                        self._coalesce_timer = None
            if prev_frag is not None:
                txt = stitch_clauses(prev_frag["text"], txt)
                rms_peak = max(float(prev_frag["rms_peak"]), float(rms_peak))
                merges = int(prev_frag["merges"]) + 1
                started_ts = float(prev_frag["started_ts"])
                prev_et: EdgeTranscript = prev_frag["et"]
                best_zone = "owner" if (prev_et.voiceprint_zone == "owner" or et.voiceprint_zone == "owner") else et.voiceprint_zone
                best_score = et.voiceprint_score
                if prev_et.voiceprint_zone == "owner" and (et.voiceprint_zone != "owner" or (prev_et.voiceprint_score or 0.0) > (et.voiceprint_score or 0.0)):
                    best_score = prev_et.voiceprint_score
                best_emb = et.embedding if et.embedding is not None else prev_et.embedding
                merged_aed = list(dict.fromkeys(list(prev_et.aed_tags or []) + list(et.aed_tags or [])))
                et = EdgeTranscript(
                    text=txt,
                    lang=et.lang or prev_et.lang,
                    emotion=et.emotion or prev_et.emotion,
                    aed_tags=merged_aed,
                    asr_ms=float(prev_et.asr_ms) + float(et.asr_ms),
                    voiceprint_score=best_score,
                    voiceprint_zone=best_zone,
                    voiceprint_pass=bool(prev_et.voiceprint_pass or et.voiceprint_pass),
                    voiceprint_ms=float(prev_et.voiceprint_ms) + float(et.voiceprint_ms),
                    is_non_speech_event=False,
                    embedding=best_emb,
                )
                prev_audio = prev_frag.get("audio_f32")
                if isinstance(prev_audio, np.ndarray) and isinstance(audio_f32, np.ndarray):
                    gap = np.zeros(2560, dtype=np.float32)  # 160 ms silence separator
                    audio_f32 = np.concatenate([prev_audio, gap, audio_f32])[-192000:]
                has_wake = has_wake or bool(prev_frag.get("has_wake"))
                eligible = self.listen_mode != "wake" or has_wake

            if (
                self.coalesce_window_ms > 0
                and eligible
                and not self.overlay.has_user_strokes()
                and merges < MAX_COALESCE_MERGES
                and (time.perf_counter() - started_ts) < (MAX_SPEECH_EXTENDED_HOLD_S - 0.5)
                and is_incomplete_clause(txt)
            ):
                with self._coalesce_lock:
                    if not self.is_active or epoch != self._speech_epoch:
                        return
                    self._coalesce_seq += 1
                    seq = self._coalesce_seq
                    self._pending_fragment = {
                        "seq": seq,
                        "epoch": epoch,
                        "text": txt,
                        "et": et,
                        "audio_f32": audio_f32,
                        "rms_peak": rms_peak,
                        "has_wake": has_wake,
                        "eligible": eligible,
                        "merges": merges,
                        "started_ts": started_ts,
                    }
                    tmr = threading.Timer(self.coalesce_window_ms / 1000.0, self._on_coalesce_timeout, args=(epoch, seq))
                    tmr.daemon = True
                    self._coalesce_timer = tmr
                    tmr.start()
                try:
                    self.sig_partial.emit(f"{txt} …")
                except RuntimeError:
                    pass
                return

        self._finalize_local_utterance(
            txt=txt,
            et=et,
            audio_f32=audio_f32,
            rms_peak=rms_peak,
            epoch=epoch,
            typed=typed,
            eligible=eligible,
            coalesced=bool(typed or self.coalesce_window_ms > 0),
        )

    def _on_coalesce_timeout(self, epoch: int, seq: int) -> None:
        frag: dict[str, Any] | None = None
        with self._coalesce_lock:
            if self._stop_all or not self.is_active or epoch != self._speech_epoch:
                self._pending_fragment = None
                self._coalesce_timer = None
                return
            cur = self._pending_fragment
            if cur is None or cur.get("seq") != seq:
                return
            # If the user resumed speaking before timeout, extend cleanly until they finish their thought!
            if self._mic_in_speech and (time.perf_counter() - float(cur["started_ts"])) < MAX_SPEECH_EXTENDED_HOLD_S:
                tmr = threading.Timer(0.25, self._on_coalesce_timeout, args=(epoch, seq))
                tmr.daemon = True
                self._coalesce_timer = tmr
                tmr.start()
                return
            frag = cur
            self._pending_fragment = None
            self._coalesce_timer = None
        if frag is not None:
            try:
                self._finalize_local_utterance(
                    txt=frag["text"],
                    et=frag["et"],
                    audio_f32=frag["audio_f32"],
                    rms_peak=float(frag["rms_peak"]),
                    epoch=epoch,
                    typed=False,
                    eligible=bool(frag["eligible"]),
                    coalesced=True,
                )
            except Exception as exc:
                self.sig_log.emit(f"[Coalesce异常] {exc}")

    def _finalize_local_utterance(
        self,
        *,
        txt: str,
        et: EdgeTranscript,
        audio_f32: Any,
        rms_peak: float,
        epoch: int,
        typed: bool,
        eligible: bool,
        coalesced: bool = True,
    ) -> None:
        if not self.is_active or epoch != self._speech_epoch or (self.mic_muted and not typed):
            return
        # Clicking our console or pen makes this app frontmost on a Mac, and then nothing can be controlled.
        # Never move the focus under a running batch or away from someone typing.
        focused = True
        if IS_MAC and eligible and _input_lock.acquire(blocking=False):
            try:
                focused = mac.native("dismiss", keep=self.drafting)
            finally:
                _input_lock.release()
        utt_id = uuid.uuid4().hex[:8]
        # Stash owner embedding candidate (relaxed floor 0.015 so soft-spoken owners still auto-calibrate!)
        if et.embedding is not None and rms_peak >= 0.015:
            self.edge_asr.voiceprint.stash_candidate(utt_id, et.embedding)

        self.sig_log.emit(
            f"[端侧 {et.asr_ms:.0f}ms | 声纹:{et.voiceprint_zone}({et.voiceprint_score}) | aed={et.aed_tags}] {txt}"
        )

        # 3. Local <20 ms Everyday Shortcut check
        # Connected application launches use the same exclusive queue as other desktop input.
        # Keep offline shortcuts available without bypassing approval or an active batch.
        sc = None
        if (focused and eligible and not self.annotate_only and self.safety_mode != "strict"
                and not self.active_lanes_count and not self.overlay.has_user_strokes()
                and not (self._gateway_launch and parse_open_request(txt))
                and _input_lock.acquire(blocking=False)):
            try:
                if epoch != self._speech_epoch or not self.is_active:
                    return
                sc = try_execute_local_shortcut(txt)
            finally:
                _input_lock.release()
        if epoch != self._speech_epoch or not self.is_active:
            return
        if sc and sc.matched:
            if sc.launch:
                self.feedback.outcome("launch", "ok" if sc.launch.status == "launched" else sc.launch.status)
            else:
                self.feedback.outcome("shortcut", "ok")
            if self.edge_asr.voiceprint.confirm_owner_utterance(utt_id):
                self.sig_voiceprint_status.emit(True, self.edge_asr.voiceprint.status_label)
            self.sig_state.emit("acting", f"[{sc.elapsed_ms:.0f}ms] {sc.label}")
            self.sig_log.emit(f"⚡ [本地快捷 {sc.elapsed_ms:.1f}ms · 0大模型] {sc.label}")
            fg = get_window_context(include_uia=False).get("foreground_title", "")
            self.memory.record(fg_window=fg, user_text=txt, ai_reply=sc.speak, actions_summary=sc.label, mode="shortcut")
            self.maybe_speak(sc.speak)
            self.sig_state.emit("listening", sc.speak or sc.label)
            return

        # Send the transcript, UI context and recent activity without microphone audio.
        ctx = get_window_context(include_uia=True)
        with self._speech_lock:
            if epoch != self._speech_epoch or not self.is_active:
                return
            self._utterances[utt_id] = txt
            if len(self._utterances) > 64:
                self._utterances.pop(next(iter(self._utterances)), None)
        payload: dict[str, Any] = {
            "type": "text_input" if typed else "local_transcript",
            "utt_id": utt_id,
            "text": txt,
            "asr_ms": round(et.asr_ms, 1),
            "aed_tags": et.aed_tags,
            "emotion": et.emotion,
            "voiceprint_score": et.voiceprint_score,
            "voiceprint_zone": et.voiceprint_zone,
            "rms_peak": round(rms_peak, 4),
            "coalesced": bool(coalesced),
            "win_ctx": ctx,
            "memory_recent": self.memory.recent_summary(limit=5),
        }
        if self.dev_mode and self.dev_capture_media and not typed:
            wav_b64 = _encode_audio_wav_b64(audio_f32, 16000)
            if wav_b64:
                payload["raw_audio_wav_b64"] = wav_b64
        if self.overlay.has_user_strokes():
            strokes = self.overlay.get_and_clear_user_strokes()
            b64_ink, _im = capture_frame_with_user_ink(strokes)
            payload["draw_overlay_b64"] = b64_ink
            self.sig_log.emit(f"✏️ 已叠加 {len(strokes)} 笔手绘红圈并发送至 Qwen4-35B")

        self.enqueue(payload, epoch=epoch)

    def _run_local_edge_mic(self) -> None:
        """TRUE Full-Duplex On-Device VAD + Continuous Recording Loop:
          - NEVER drops user speech while QwenDive is thinking, clicking, typing, or running subtasks!
          - Even if optional voice playback is enabled, loud user barge-in immediately ducks TTS & keeps recording!
        """
        MAX_UTT_FRAMES = 375  # ~12.0s at 512 samples / 16kHz (prevents unbounded SenseVoice O(T^2) RAM growth)
        MAX_PARTIAL_FRAMES = 188  # ~6.0s tail for mid-utterance stop-word partials
        partial_busy = threading.Lock()
        while not self._stop_all:
            if not self.session_active.wait(timeout=0.15):
                continue
            if self.mic_muted:
                time.sleep(0.1)
                continue

            pre_roll: deque[np.ndarray] = deque(maxlen=8)
            utt_chunks: list[np.ndarray] = []
            in_utt = [False]
            speech_frames = [0]
            utt_rms_peak = [0.0]
            active_until = [0.0]
            last_partial_t = [0.0]
            barge_frames = [0]
            capture_epoch = self._speech_epoch
            discard_until = 0.0
            vad_name = getattr(self.local_vad, "name", "")
            silero_ready = (vad_name == "silero") and bool(self.local_vad.ready)
            # Trust neural Silero VAD on ALL desktop OSes (Windows/macOS/Linux) so steady mic/fan
            # noise above fixed RMS gates never traps an utterance open without dispatching final ASR.
            vad_only = silero_ready or ((IS_MAC or IS_LINUX) and bool(self.local_vad.ready) and vad_name != "energy")
            energy_backend = (vad_name == "energy") and bool(self.local_vad.ready)
            max_utt_frames = MAX_UTT_FRAMES if IS_LINUX else MAC_MAX_UTT_FRAMES
            noise_floor = [0.005]
            self.local_vad.reset()

            def _dispatch_final(chunks: list[np.ndarray], peak_r: float, epoch: int) -> None:
                audio_f32 = np.concatenate(chunks[-max_utt_frames:]).astype(np.float32)
                try:
                    if self.is_active and epoch == self._speech_epoch:
                        self._asr_q.put_nowait((epoch, audio_f32, peak_r))
                except queue.Full:
                    try:
                        self.sig_caption.emit("语音处理繁忙，请再说一次")
                    except RuntimeError:
                        pass

            last_partial_sent = [""]

            def _dispatch_partial(chunks: list[np.ndarray], epoch: int) -> bool:
                # Each partial decodes a bounded tail window. Retry on a later frame rather than queue behind one.
                if not self.edge_asr.ready or not partial_busy.acquire(blocking=False):
                    return False
                audio_f32 = np.concatenate(chunks[-MAX_PARTIAL_FRAMES:]).astype(np.float32)

                def _run_p():
                    try:
                        et = self.edge_asr.transcribe_and_verify(audio_f32, 16000, is_partial=True)
                    finally:
                        partial_busy.release()
                    if not self.is_active or epoch != self._speech_epoch or self._stop_all:
                        return
                    if et.text and not et.is_non_speech_event:
                        try:
                            self.sig_partial.emit(et.text)
                        except RuntimeError:
                            return
                        if is_stop_intent(et.text, partial=True):
                            self.trigger_stop(epoch=epoch)
                            return
                        if feedback_signal(et.text) == "pure":
                            return
                        if len(et.text) >= 3 and et.text != last_partial_sent[0]:
                            last_partial_sent[0] = et.text
                            self.enqueue({"type": "local_transcript_partial", "text": et.text}, epoch=epoch)

                threading.Thread(target=_run_p, daemon=True).start()
                return True

            def _cb(indata, frames, _t, status):
                nonlocal capture_epoch, discard_until
                epoch = self._speech_epoch
                if not self.is_active or self.mic_muted or capture_epoch != epoch:
                    # Ignore the rest of an utterance interrupted in the middle.
                    if in_utt[0]:
                        discard_until = time.perf_counter() + 0.20
                    capture_epoch = epoch
                    last_partial_sent[0] = ""
                    pre_roll.clear()
                    utt_chunks.clear()
                    in_utt[0] = False
                    self._mic_in_speech = False
                    speech_frames[0] = 0
                    utt_rms_peak[0] = 0.0
                    active_until[0] = 0.0
                    barge_frames[0] = 0
                    try:
                        self.sig_rms.emit(0.0)
                    except RuntimeError:
                        pass  # Qt object already deleted during shutdown
                    if not self.is_active or self.mic_muted:
                        return

                f32 = indata[:, 0].astype(np.float32) / 32768.0
                rms = float(np.sqrt(np.mean(f32 * f32) + 1e-12))

                # If optional voice reply happens to be playing:
                # - In headphone/AEC true-duplex mode (`duplex_always_listen`), NEVER drop normal user speech!
                # - Otherwise apply loud-barge-in echo guard so laptop speakers don't self-trigger.
                if self.ai_playing and not self.duplex_always_listen:
                    if rms > 0.048:
                        barge_frames[0] += 1
                        if barge_frames[0] >= 3:
                            self.speaker.stop()
                            barge_frames[0] = 0
                    else:
                        barge_frames[0] = 0
                        pre_roll.append(f32.copy())
                        return

                self.sig_rms.emit(rms)
                now = time.perf_counter()

                # Always feed EVERY 512-sample frame to Silero VAD so its RNN state never starves!
                vad_sp = self.local_vad.is_speech_frame(f32)
                if not vad_only and not energy_backend and not in_utt[0]:
                    if rms < noise_floor[0]:
                        noise_floor[0] = noise_floor[0] * 0.85 + rms * 0.15
                    else:
                        noise_floor[0] = noise_floor[0] * 0.985 + min(rms, 0.12) * 0.015
                start_gate = max(0.022, noise_floor[0] * 2.2)
                hold_gate = max(0.012, noise_floor[0] * 1.45)
                use_raw_rms_gate = (not vad_only) and (not energy_backend)
                is_sp = (vad_sp and rms > 0.007) or (use_raw_rms_gate and rms > start_gate)
                if now < discard_until:
                    if is_sp:
                        discard_until = now + 0.20
                    return
                # Universal max utterance cap across Windows/macOS/Linux so continuous noise/speech
                # always flushes final ASR instead of growing unboundedly.
                full = len(utt_chunks) >= max_utt_frames
                if not full and (is_sp or (in_utt[0] and use_raw_rms_gate and rms > hold_gate)):
                    if not in_utt[0]:
                        in_utt[0] = True
                        self._mic_in_speech = True
                        speech_frames[0] = 0
                        utt_rms_peak[0] = rms
                        last_partial_t[0] = now
                        if self.ai_playing and self.duplex_always_listen:
                            self.speaker.stop()
                        self.sig_state.emit("user_speaking", "正在听…")
                        utt_chunks.extend(pre_roll)
                        pre_roll.clear()
                    if rms > utt_rms_peak[0]:
                        utt_rms_peak[0] = rms
                    speech_frames[0] += 1
                    active_until[0] = now + 0.48
                    utt_chunks.append(f32.copy())
                    if (speech_frames[0] >= 12 and (now - last_partial_t[0]) >= 0.35
                            and _dispatch_partial(list(utt_chunks), epoch)):
                        last_partial_t[0] = now
                elif in_utt[0] and now <= active_until[0] and not full:
                    utt_chunks.append(f32.copy())
                else:
                    if in_utt[0]:
                        done_chunks = list(utt_chunks)
                        peak_r = utt_rms_peak[0]
                        sf = speech_frames[0]
                        utt_chunks.clear()
                        in_utt[0] = False
                        self._mic_in_speech = False
                        speech_frames[0] = 0
                        utt_rms_peak[0] = 0.0
                        last_partial_sent[0] = ""
                        if full:
                            self.local_vad.reset()
                        if sf >= 4 or vad_only:  # Silero already required enough speech.
                            _dispatch_final(done_chunks, peak_r, epoch)
                        else:
                            self.sig_state.emit("listening", "聆听中")
                    pre_roll.append(f32.copy())

            if sd is None:
                self.sig_caption.emit(f"麦克风不可用（缺少音频库 PortAudio: {_SD_IMPORT_ERR[:60]}）")
                self.sig_log.emit(
                    "⚠️ 未检测到 PortAudio（Ubuntu 请运行 sudo apt install -y libportaudio2），语音采集暂不可用，可继续打字操控。"
                )
                time.sleep(3.0)
                continue
            try:
                with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=512, callback=_cb):
                    self.mic_stream_open = True
                    while not self._stop_all and self.session_active.is_set() and not self.mic_muted:
                        time.sleep(0.08)
            except Exception as e:
                self.sig_caption.emit(f"麦克风不可用: {e}")
                time.sleep(1.0)
            finally:
                self.mic_stream_open = False
                self._mic_in_speech = False
                try:
                    self.sig_rms.emit(0.0)
                except RuntimeError:
                    pass  # Qt object already deleted during shutdown

    async def _mac_stream(self, sock: Any) -> None:
        control = codec = None
        failed = False
        while self.is_active and not self._stop_all:
            start = time.monotonic()
            if self._gateway_launch and control is not self._main_ws:
                # The gateway drops video until its session is ready, and a new one has to start on a keyframe.
                control, codec = self._main_ws, mac.Encoder()
            try:
                packet = codec and codec.encode(await asyncio.to_thread(mac.grab))
                failed = False
            except RuntimeError as exc:
                packet = None
                if not failed:
                    self.sig_log.emit(f"屏幕采集暂停：{exc}")
                    self.sig_caption.emit("屏幕不可用，请检查权限")
                failed = True
            if packet and self.is_active:
                await sock.send(packet)
            await asyncio.sleep(max(0.0, 0.5 - (time.monotonic() - start)))

    async def _ws_video_channel(self) -> None:
        """Dedicated Parallel Full-HD 1920x1080 AUD H.264 + Windows UIA Channel (Active ONLY when woken!)."""
        self._video_loop = asyncio.get_running_loop()
        ssl_ctx = self.local_ssl
        cert_pin = "" if ssl_ctx is not None else resolve_pinned_cert_sha256()
        if ssl_ctx is None:
            ssl_ctx = _make_tls_ctx(allow_self_signed=True, cert_sha256=cert_pin)
        video_wss = self.server_wss.replace("/ws/skydive-native", "/ws/skydive-video")
        url = f"{video_wss.rstrip('/')}?session={self.session_id}&token={self.token}&client_version={APP_VERSION}&platform={sys.platform}"
        ff_bin = None if IS_MAC else _find_ffmpeg()
        AUD = b"\x00\x00\x00\x01\x09"
        ff_warned = False
        use_primary_crop = True

        while not self._stop_all:
            if not self.session_active.is_set():
                await asyncio.sleep(0.15)
                continue
            if not IS_MAC:
                if ff_bin is None:
                    ff_bin = _find_ffmpeg()
                if ff_bin is None:
                    if not ff_warned:
                        ff_warned = True
                        try:
                            self.sig_log.emit(
                                "[ffmpeg] 未找到 ffmpeg，屏幕流已暂停；安装并加入 PATH 后会自动恢复。"
                                " (ffmpeg not found - screen streaming paused until it is on PATH.)"
                            )
                        except RuntimeError:
                            pass
                    await asyncio.sleep(5.0)
                    continue
            proc = None
            try:
                async with websockets.connect(url, ssl=(ssl_ctx if url.startswith("wss") else None), max_size=16 * 1024 * 1024, ping_interval=20, compression=None) as vws:
                    if cert_pin and url.startswith("wss"):
                        verify_ws_cert_pin(vws, cert_pin)
                    self._video_ws = vws

                    async def _ctx_pump():
                        last_fg = ""
                        tick = 0
                        while not self._stop_all and self.session_active.is_set():
                            try:
                                ctx = await asyncio.to_thread(get_window_context, tick % 3 == 0)
                                fg = ctx.get("foreground_title", "")
                                if fg != last_fg or tick % 3 == 0:
                                    if "uia" not in ctx:
                                        ctx = await asyncio.to_thread(get_window_context, True)
                                    last_fg = fg
                                    await vws.send(json.dumps({"type": "win_ctx", "win_ctx": ctx}, ensure_ascii=False))
                                tick += 1
                            except Exception:
                                break
                            await asyncio.sleep(0.6)

                    ctask = asyncio.create_task(_ctx_pump())
                    try:
                        if IS_MAC:
                            await self._mac_stream(vws)
                        elif ff_bin:
                            if IS_LINUX:
                                sw, sh = get_screen_size()
                                disp = os.environ.get("QWENDIVE_CAPTURE_DISPLAY") or os.environ.get("DISPLAY", ":0")
                                cap_args = [
                                    "-f", "x11grab", "-framerate", "2", "-draw_mouse", "1",
                                    "-video_size", f"{sw}x{sh}", "-i", disp,
                                ]
                                v_qual = ["-crf", "22", "-maxrate", "600k", "-bufsize", "600k"]
                            else:
                                sw, sh = get_screen_size()
                                cap_args = build_win_gdigrab_args(sw, sh, use_primary_crop=use_primary_crop)
                                v_qual = ["-crf", "27", "-maxrate", "130k", "-bufsize", "130k"]
                            cmd = [
                                ff_bin, "-hide_banner", "-loglevel", "error",
                                *cap_args,
                                "-vf", "scale=1920:1080:flags=bilinear",
                                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                                "-pix_fmt", "yuv420p", *v_qual,
                                "-x264-params", "repeat-headers=1:annexb=1:aud=1", "-g", "60", "-bf", "0",
                                "-flush_packets", "1", "-f", "h264", "pipe:1",
                            ]
                            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                            proc = subprocess.Popen(
                                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, creationflags=creationflags
                            )
                            self._ff_proc = proc
                            assert proc.stdout is not None
                            fd = proc.stdout.fileno()
                            aud_buf = bytearray()
                            sent_any_au = False
                            while not self._stop_all and self.session_active.is_set() and proc.poll() is None:
                                chunk = await asyncio.to_thread(os.read, fd, 16384)
                                if not chunk:
                                    break
                                aud_buf.extend(chunk)
                                while True:
                                    first = aud_buf.find(AUD)
                                    if first < 0:
                                        break
                                    if first > 0:
                                        del aud_buf[:first]
                                    nxt = aud_buf.find(AUD, len(AUD))
                                    if nxt < 0:
                                        break
                                    au = bytes(aud_buf[:nxt])
                                    del aud_buf[:nxt]
                                    if len(au) > len(AUD) and self.session_active.is_set():
                                        await vws.send(b"\x05" + au)
                                        sent_any_au = True
                            if (
                                not IS_LINUX
                                and use_primary_crop
                                and not sent_any_au
                                and proc.poll() not in (0, None)
                                and self.session_active.is_set()
                            ):
                                use_primary_crop = False
                                try:
                                    self.sig_log.emit("[ffmpeg] 主屏裁剪采集异常，已自动回退为全桌面模式。")
                                except RuntimeError:
                                    pass
                    finally:
                        ctask.cancel()
                        self._video_ws = None
                        if proc is not None:
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                            if self._ff_proc is proc:
                                self._ff_proc = None
            except Exception:
                import traceback; traceback.print_exc()
                self._video_ws = None
                if self.session_active.is_set():
                    await asyncio.sleep(1.5)

    async def _ws_main(self) -> None:
        self._main_loop = asyncio.get_running_loop()
        ssl_ctx = self.local_ssl
        cert_pin = "" if ssl_ctx is not None else resolve_pinned_cert_sha256()
        if ssl_ctx is None:
            ssl_ctx = _make_tls_ctx(allow_self_signed=True, cert_sha256=cert_pin)
        url = f"{self.server_wss.rstrip('/')}?session={self.session_id}&token={self.token}&client_version={APP_VERSION}&platform={sys.platform}"

        while not self._stop_all:
            if not self.session_active.is_set():
                await asyncio.sleep(0.15)
                continue
            try:
                async with websockets.connect(
                    url,
                    ssl=(ssl_ctx if url.startswith("wss") else None),
                    max_size=16 * 1024 * 1024,
                    ping_interval=20,
                    compression=None,
                ) as ws:
                    if cert_pin and url.startswith("wss"):
                        verify_ws_cert_pin(ws, cert_pin)
                    self._main_ws = ws

                    def modes() -> dict[str, Any]:
                        return {
                            "type": "config",
                            "client_version": APP_VERSION,
                            "client_platform": sys.platform,
                            "listen_mode": self.listen_mode,
                            "safety_mode": self.safety_mode,
                            "annotate_only": self.annotate_only,
                            "show_screen_intro": self.show_screen_intro,
                            "dev_mode": self.dev_mode,
                            "dev_capture_media": bool(self.dev_mode and self.dev_capture_media),
                            "language": get_lang(),
                        }

                    if IS_MAC:  # Commands typed while offline must not run under the gateway's default modes.
                        await ws.send(json.dumps(modes()))

                    async def _sender():
                        while not self._stop_all and self.session_active.is_set():
                            try:
                                epoch, item = await asyncio.to_thread(self.out_q.get, True, 0.15)
                            except queue.Empty:
                                continue
                            if not self.session_active.is_set():
                                break
                            if epoch != self._speech_epoch and item.get("type") != "config":
                                continue
                            if IS_MAC and item.get("type") == "config":
                                item = {**item, **modes()}  # It may have waited here since before a change.
                            await ws.send(json.dumps(item, ensure_ascii=False))

                    stask = asyncio.create_task(_sender())
                    try:
                        async for raw in ws:
                            if not self.session_active.is_set():
                                break
                            msg = json.loads(raw)
                            mtype = msg.get("type", "")
                            if mtype == "ready":
                                self._gateway_launch = bool(msg.get("local_app_routing"))
                                if msg.get("session"):
                                    self.session_id = str(msg["session"])
                                if "max_lanes" in msg:
                                    self.max_lanes = int(msg["max_lanes"])
                                    self.sig_lanes.emit(0, self.max_lanes, [])
                                avail = msg.get("available_models")
                                if isinstance(avail, list) and avail:
                                    self.available_models = [str(m).strip() for m in avail if str(m).strip()]
                                srv_model = str(msg.get("vlm_model") or msg.get("default_model") or "").strip()
                                if srv_model:
                                    self.active_model = srv_model
                                self.sig_model_state.emit(self.active_model, list(self.available_models))
                                cfg_payload: dict[str, Any] = {
                                    "type": "config",
                                    "client_version": APP_VERSION,
                                    "client_platform": sys.platform,
                                    "listen_mode": self.listen_mode,
                                    "safety_mode": self.safety_mode,
                                    "annotate_only": self.annotate_only,
                                    "show_screen_intro": self.show_screen_intro,
                                    "dev_mode": self.dev_mode,
                                    "dev_capture_media": bool(self.dev_mode and self.dev_capture_media),
                                    "max_lanes": self.max_lanes,
                                    "continuous_mode": bool(self.continuous_mode),
                                    "voice_reply_enabled": bool(self.voice_reply_enabled),
                                    "mic_muted": bool(self.mic_muted),
                                    "language": get_lang(),
                                }
                                if self.selected_model and self.selected_model in self.available_models:
                                    cfg_payload["model"] = self.selected_model
                                self.enqueue(cfg_payload)
                                self.sig_state.emit("listening", "聆听中")
                                n_back = msg.get("vllm_backends", 1)
                                ulbl = str(msg.get("user_label") or "").strip()
                                quota = msg.get("quota") or {}
                                q_note = ""
                                if isinstance(quota, dict):
                                    rem = quota.get("daily_remaining")
                                    if isinstance(rem, int) and rem >= 0:
                                        q_note = f" · 今日剩余额度 {rem} 次"
                                user_prefix = f"欢迎「{ulbl}」 · " if ulbl and ulbl != "管理员" else ""
                                self.sig_log.emit(
                                    f"已连接 QwenDive 服务：{user_prefix}模型 {self.active_model} · {self.max_lanes}路并发 · {n_back}个vLLM后端{q_note}"
                                )
                            elif mtype == "model_changed":
                                new_m = str(msg.get("model") or "").strip()
                                avail = msg.get("available_models")
                                if isinstance(avail, list) and avail:
                                    self.available_models = [str(m).strip() for m in avail if str(m).strip()]
                                if new_m:
                                    self.active_model = new_m
                                    self.sig_model_state.emit(self.active_model, list(self.available_models))
                            elif mtype == "quota_exceeded":
                                qmsg = str(msg.get("message") or "当前体验额度或频率已达上限，请稍后再试。")
                                self.sig_state.emit("listening", qmsg[:24])
                                self.sig_log.emit(f"⚠️ [体验额度提示] {qmsg}")
                            elif mtype == "lane_status":
                                act_n = int(msg.get("active_count", 0))
                                max_n = int(msg.get("max_lanes", self.max_lanes))
                                self.active_lanes_count = act_n
                                self.max_lanes = max_n
                                self.sig_lanes.emit(act_n, max_n, msg.get("lanes") or [])
                            elif mtype == "speculative_hint":
                                stxt = str(msg.get("text", "")).strip()
                                lid = str(msg.get("lane_id", ""))
                                if stxt:
                                    self.sig_log.emit(f"⚡ [句中预判 {lid}] 正在并行预热视觉推理: {stxt}")
                            elif mtype == "continuous_mode":
                                self.continuous_mode = bool(msg.get("on", False))
                                self.sig_continuous.emit(self.continuous_mode)
                            elif mtype == "state":
                                self.sig_state.emit(msg.get("state", "listening"), msg.get("caption", "聆听中"))
                            elif mtype == "transcript_final":
                                t = msg.get("text", "").strip()
                                if t:
                                    self.sig_caption.emit(t)
                            elif mtype == "annotate":
                                ann_shape = str(msg.get("shape") or msg.get("kind") or "circle")
                                ann_extra = {
                                    k: msg.get(k)
                                    for k in ("shape", "color", "fill", "closed", "stroke_width", "points", "x1", "y1", "x2", "y2")
                                    if msg.get(k) is not None
                                }
                                ann_extra.setdefault("shape", ann_shape)
                                self.sig_annotate.emit(
                                    int(msg.get("x", 500)),
                                    int(msg.get("y", 500)),
                                    str(msg.get("label", "")),
                                    ann_shape,
                                    int(msg.get("duration_ms", 2800)),
                                    msg.get("bbox"),
                                    ann_extra,
                                )
                            elif mtype in ("callout", "callout_stream"):
                                is_stream = (mtype == "callout_stream") or bool(msg.get("streaming", False))
                                co_title = str(msg.get("title", "QwenDive"))
                                co_txt = str(msg.get("text", ""))
                                co_lane = str(msg.get("lane_id", ""))
                                self.sig_callout.emit(
                                    int(msg.get("x", 500)),
                                    int(msg.get("y", 500)),
                                    co_title,
                                    co_txt,
                                    bool(msg.get("circle", not is_stream)),
                                    int(msg.get("duration_ms", 14000)),
                                    co_lane,
                                    is_stream,
                                    msg.get("bbox"),
                                )
                                if co_txt and not is_stream:
                                    self.sig_log.emit(f"✦ [{co_title}] {co_txt}")
                            elif mtype == "quality_event":
                                if msg.get("outcome") in {"unverified", "speech"}:
                                    self.feedback.record(msg["outcome"])
                            elif mtype == "steering_ack":
                                stxt = str(msg.get("text", "")).strip()
                                early_tag = "句中提前" if msg.get("early") else "实时"
                                self.sig_caption.emit(f"收到 · {stxt[:16]}")
                                self.sig_log.emit(f"🧭 [{early_tag}纠偏注入下一步] {stxt}")
                            elif mtype == "capture_now":
                                epoch = self._speech_epoch
                                try:
                                    b64, _ = await asyncio.to_thread(capture_frame_with_user_ink, [])
                                except RuntimeError as exc:  # No screen permission on a Mac. Keep the session.
                                    self.sig_log.emit(f"获取画面失败：{exc}")
                                    continue
                                ctx = await asyncio.to_thread(get_window_context, True)
                                self.enqueue({"type": "frame", "image_b64": b64, "win_ctx": ctx}, epoch=epoch)
                            elif mtype == "exec_batch":
                                rid = msg.get("req_id", "")
                                acts = msg.get("actions") or []
                                mode_tag = str(msg.get("mode", "fast"))
                                with self._speech_lock:
                                    if self._awaiting_stop or not self.is_active or (IS_MAC and self.annotate_only):
                                        continue  # Already in transit before the gateway saw Stop.
                                    self.abort_ev.set()
                                    self.abort_ev = threading.Event()
                                    self._batch_id = rid

                                async def _run_exec(
                                    req_id: str = rid,
                                    actions: list[dict[str, Any]] = acts,
                                    sock: Any = ws,
                                    mtg: str = mode_tag,
                                    abort: threading.Event = self.abort_ev,
                                    received: float = time.monotonic(),
                                    budget: int = msg.get("budget_ms", MAX_BATCH_MS),
                                    request_text: str = self._utterances.get(msg.get("utt_id", ""), ""),
                                ) -> None:
                                    res = await asyncio.to_thread(
                                        execute_action_batch, actions, abort, self.subtasks, self.memory,
                                        budget_ms=budget, received_at=received,
                                    )
                                    if not self.is_active or sock is not self._main_ws:
                                        return
                                    is_spec_local = bool(msg.get("speculative"))
                                    if not is_spec_local:
                                        self.feedback.batch(actions, res)
                                    if not res.get("ok") and "左上角急停区" in str(res.get("error") or ""):
                                        self.sig_caption.emit("⚠️ 鼠标在左上角急停区，移开即可恢复")
                                        self.sig_log.emit(f"⚠️ {res.get('error')}")
                                    # Send exec_result IMMEDIATELY before episodic disk recording so slow
                                    # screenshot/SQLite I/O can never add step latency or trigger client_timeout!
                                    try:
                                        await sock.send(json.dumps({"type": "exec_result", "req_id": req_id, **res}, ensure_ascii=False))
                                    except Exception:
                                        pass
                                    # Persist trace to local SQLite episodic memory asynchronously in background
                                    async def _record_mem(
                                        fg_w: str = (res.get("win_ctx") or {}).get("foreground_title", ""),
                                        u_txt: str = request_text,
                                        a_sum: str = str(res.get("detail", "")),
                                        m_tag: str = mtg,
                                    ) -> None:
                                        try:
                                            im = await asyncio.to_thread(ImageGrab.grab, all_screens=False)
                                            await asyncio.to_thread(
                                                self.memory.record,
                                                fg_window=fg_w,
                                                user_text=u_txt,
                                                actions_summary=a_sum,
                                                mode=m_tag,
                                                pil_frame=im.convert("RGB"),
                                            )
                                        except Exception:
                                            pass
                                    asyncio.create_task(_record_mem())

                                asyncio.create_task(_run_exec())
                            elif mtype == "cancel_batch":
                                self._cancel_batch(msg.get("req_id", ""))
                            elif mtype == "client_control":
                                op = str(msg.get("op") or "").strip().lower()
                                if op:
                                    self.sig_client_control.emit(op)
                            elif mtype == "approval_request":
                                self.sig_approval.emit(str(msg.get("summary", "敏感操作")))
                            elif mtype == "approval_closed":
                                self.sig_clear_approval.emit()
                            elif mtype == "barge_in":
                                if msg.get("reason") == "user_esc":
                                    # Acknowledging a local stop must not discard the next sentence.
                                    self._awaiting_stop = False
                                    self.abort_ev.set()
                                elif not self._awaiting_stop:
                                    self._invalidate_speech()
                                self.speaker.stop()
                                self.sig_clear_approval.emit()
                            elif mtype == "speak_text":
                                txt = str(msg.get("text", "")).strip()
                                if msg.get("lang") and hasattr(self.speaker, "set_language"):
                                    self.speaker.set_language(str(msg["lang"]))
                                if txt:
                                    # DEFAULT SILENT: display reply cleanly on pill + log; speak ONLY if user opted in!
                                    if self.voice_reply_enabled:
                                        self.sig_state.emit("speaking", txt)
                                        self.speaker.speak(txt)
                                    else:
                                        self.sig_state.emit("listening", txt)
                                        self.sig_log.emit(f"[QwenDive 回复 · 静音模式] {txt}")
                                    request_text = self._utterances.get(msg.get("utt_id", ""), "")
                                    if request_text:
                                        fg = get_window_context(include_uia=False).get("foreground_title", "")
                                        self.memory.record(fg_window=fg, user_text=request_text, ai_reply=txt, mode="qa")
                            elif mtype == "tts_audio":
                                ab64 = str(msg.get("audio_b64", ""))
                                mime = str(msg.get("mime", "audio/wav"))
                                txt = str(msg.get("text", "")).strip()
                                if self.voice_reply_enabled:
                                    if txt:
                                        self.sig_state.emit("speaking", txt)
                                    if ab64:
                                        import base64 as _b64
                                        try:
                                            raw_audio = _b64.b64decode(ab64)
                                            if hasattr(self.speaker, "play_audio"):
                                                self.speaker.play_audio(raw_audio, mime)
                                            else:
                                                def _play_fallback(data=raw_audio, m=mime):
                                                    self._on_speaker_state(True)
                                                    try:
                                                        x, sr = _decode_tts_audio(data, m)
                                                        if len(x) and sd is not None:
                                                            sd.play(x, sr, blocking=True)
                                                    except Exception:
                                                        pass
                                                    finally:
                                                        self._on_speaker_state(False)
                                                threading.Thread(target=_play_fallback, daemon=True).start()
                                        except Exception:
                                            pass
                                else:
                                    if txt:
                                        self.sig_state.emit("listening", txt)
                                        self.sig_log.emit(f"[QwenDive 回复 · 静音模式] {txt}")
                                    self.enqueue({"type": "tts_state", "playing": False})
                                if txt:
                                    request_text = self._utterances.get(msg.get("utt_id", ""), "")
                                    if request_text:
                                        fg = get_window_context(include_uia=False).get("foreground_title", "")
                                        self.memory.record(fg_window=fg, user_text=request_text, ai_reply=txt, mode="qa")
                            elif mtype == "command_confirmed":
                                uid = str(msg.get("utt_id", ""))
                                if uid and self.edge_asr.voiceprint.confirm_owner_utterance(uid):
                                    self.sig_voiceprint_status.emit(True, self.edge_asr.voiceprint.status_label)
                                    self.sig_log.emit(f"🔐 声纹自动学习更新：{self.edge_asr.voiceprint.status_label}")
                            elif mtype == "queued":
                                qtxt = str(msg.get("text", "")).strip()
                                qlen = int(msg.get("queue_len", 1))
                                self.sig_caption.emit(f"接下来 · {qtxt[:16]}")
                                self.sig_log.emit(f"📝 [待办 #{qlen}] 执行中已记录下一句：{qtxt}")
                            elif mtype == "ignored":
                                self.sig_ignored.emit(str(msg.get("text", "")), str(msg.get("reason", "旁白")))
                    finally:
                        self.abort_ev.set()
                        self._awaiting_stop = False
                        self._gateway_launch = False
                        self.active_lanes_count = 0
                        stask.cancel()
                        self._main_ws = None
            except Exception as exc:
                close_code = getattr(exc, "code", None) or getattr(getattr(exc, "rcvd", None), "code", None)
                close_reason = getattr(exc, "reason", "") or getattr(getattr(exc, "rcvd", None), "reason", "")
                self._main_ws = None
                if close_code in (4401, 4403):
                    msg = close_reason or ("体验码或密钥无效，请右键托盘打开「⚙️ 可视化配置中心」更换。" if close_code == 4401 else "体验码已过期或停用，请联系管理员续期。")
                    self.sig_state.emit("idle", "体验码未通过校验")
                    self.sig_log.emit(f"🔒 [鉴权拒绝 {close_code}] {msg}")
                    if self.session_active.is_set():
                        await asyncio.sleep(15.0)
                elif close_code == 4429:
                    msg = close_reason or "当前体验服席位已满，正在等待空位…"
                    self.sig_state.emit("idle", "体验席位已满，排队中…")
                    self.sig_log.emit(f"⏳ [席位已满 4429] {msg}")
                    if self.session_active.is_set():
                        await asyncio.sleep(8.0)
                elif close_code == 4408:
                    self.sig_state.emit("idle", "长时间无操作已休眠")
                    self.sig_log.emit("💤 长时间无操作，服务端已自动释放席位；再次说话或重新唤醒即可恢复。")
                    if self.session_active.is_set():
                        await asyncio.sleep(3.0)
                else:
                    import traceback; traceback.print_exc()
                    if self.session_active.is_set():
                        self.sig_state.emit("idle", "重连中...")
                        await asyncio.sleep(1.5)


# ---- Official QwenDive Logo Icon (Brand Artwork + Active Green Status Badge) ----
def _find_qwendive_logo_path() -> Optional[Path]:
    """Locate the bundled official QwenDive logo asset across repo, Windows, macOS & Ubuntu layouts."""
    here = Path(__file__).resolve().parent
    candidates = [
        here.parent / "assets" / "qwendive_logo.png",
        here / "assets" / "qwendive_logo.png",
        here.parent / "assets" / "qwendive.ico",
        here / "assets" / "qwendive.ico",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def make_qwendive_tray_icon(active: bool = False) -> QtGui.QIcon:
    logo_path = _find_qwendive_logo_path()
    if logo_path is not None:
        base_pm = QtGui.QPixmap(str(logo_path))
        if not base_pm.isNull():
            icon = QtGui.QIcon()
            for sz in (32, 64, 128):
                pm = QtGui.QPixmap(sz, sz)
                pm.fill(QtCore.Qt.transparent)
                p = QtGui.QPainter(pm)
                p.setRenderHint(QtGui.QPainter.Antialiasing, True)
                p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                scaled = base_pm.scaled(
                    sz, sz,
                    QtCore.Qt.KeepAspectRatio,
                    QtCore.Qt.SmoothTransformation,
                )
                ox = (sz - scaled.width()) // 2
                oy = (sz - scaled.height()) // 2
                p.drawPixmap(ox, oy, scaled)
                if active:
                    r = sz * 0.145
                    cx = sz - r - sz * 0.055
                    cy = sz - r - sz * 0.055
                    p.setBrush(QtGui.QColor(34, 197, 94))
                    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255), max(1.5, sz * 0.04)))
                    p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
                p.end()
                icon.addPixmap(pm)
            return icon

    pm = QtGui.QPixmap(64, 64)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    cx, cy = 32.0, 32.0
    cloud = QtGui.QPainterPath()
    for i in range(97):
        th = (i / 96.0) * math.pi * 2.0
        r = 23.0 + 2.6 * math.cos(7.0 * th)
        px, py = cx + math.cos(th) * r, cy + math.sin(th) * r
        if i == 0:
            cloud.moveTo(px, py)
        else:
            cloud.lineTo(px, py)
    cloud.closeSubpath()
    grad = QtGui.QRadialGradient(cx - 5, cy - 6, 28)
    if active:
        grad.setColorAt(0.0, QtGui.QColor(255, 255, 255))
        grad.setColorAt(0.45, QtGui.QColor(186, 230, 253))
        grad.setColorAt(0.85, QtGui.QColor(56, 189, 248))
        grad.setColorAt(1.0, QtGui.QColor(99, 102, 241))
    else:
        grad.setColorAt(0.0, QtGui.QColor(226, 232, 240))
        grad.setColorAt(0.65, QtGui.QColor(148, 163, 184))
        grad.setColorAt(1.0, QtGui.QColor(71, 85, 105))
    p.setBrush(grad)
    p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 225), 2.0))
    p.drawPath(cloud)
    tri = QtGui.QPainterPath()
    tri.moveTo(cx - 6.0, cy - 7.0)
    tri.lineTo(cx + 8.0, cy - 1.5)
    tri.lineTo(cx + 1.5, cy + 2.0)
    tri.lineTo(cx - 1.5, cy + 8.0)
    tri.closeSubpath()
    p.setBrush(QtGui.QColor(15, 23, 42))
    p.setPen(QtCore.Qt.NoPen)
    p.drawPath(tri)
    if active:
        p.setBrush(QtGui.QColor(34, 197, 94))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255), 2.5))
        p.drawEllipse(QtCore.QPointF(51, 51), 8.5, 8.5)
    p.end()
    return QtGui.QIcon(pm)


class _CodexTranscriptView(QtWidgets.QTextBrowser):
    """Codex-styled conversation & telemetry stream with QPlainTextEdit API compatibility."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(16)
        self.setStyleSheet(
            f"QTextBrowser {{ background: #141414; color: #ECECEC; border: none; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_BODY}px; selection-background-color: #263B70; }}"
            "QScrollBar:vertical { background: #141414; width: 7px; border-radius: 3px; }"
            "QScrollBar::handle:vertical { background: #2E2E2E; border-radius: 3px; min-height: 28px; }"
            "QScrollBar::handle:vertical:hover { background: #444444; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )
        self._plain_lines: list[str] = []

    def appendPlainText(self, text: str) -> None:
        raw = str(text or "").strip()
        if not raw:
            return
        self._plain_lines.append(raw)
        if len(self._plain_lines) > 400:
            self._plain_lines = self._plain_lines[-320:]
        m = re.match(r"^\[(\d{2}:\d{2}:\d{2})\]\s*(.*)$", raw, re.S)
        ts_str = m.group(1)[:5] if m else time.strftime("%H:%M")
        body = m.group(2).strip() if m else raw
        self._append_styled_block(body, ts_str)

    def _classify(self, body: str) -> tuple[str, str]:
        # Extract user speech text cleanly for Codex indigo-slate right-aligned bubbles
        # The prefix contains nested brackets ("aed=[]"), so match those as a unit; otherwise it ends early.
        m_edge = re.match(r"^\[端侧(?:[^\[\]]|\[[^\[\]]*\])*\]\s*(.+)$", body, re.S)
        if m_edge:
            return "user", m_edge.group(1).strip()
        if body.startswith(("🎤 ", "⌨️ ", "[用户输入] ")):
            for pfx in ("🎤 ", "⌨️ ", "[用户输入] "):
                if body.startswith(pfx):
                    return "user", body[len(pfx):].strip()
        if body.startswith(("✦ [", "[QwenDive 回复", "QwenDive ", "已连接 QwenDive", "已唤醒 QwenDive")):
            return "assistant", body
        return "tool", body

    def _append_styled_block(self, body: str, ts_str: str) -> None:
        role, content = self._classify(body)
        esc = html.escape(content).replace("\n", "<br/>")
        ff = f"'{UI_FONT_FAMILY}'"
        if role == "user":
            block = (
                f"<table width='100%' cellspacing='0' cellpadding='0' style='margin: 8px 0 8px 0; font-family:{ff};'>"
                "<tr><td width='24%'></td>"
                "<td align='right'>"
                "<table cellspacing='0' cellpadding='0' style='background:#263B70; border:1px solid #355091;'>"
                f"<tr><td style='padding:9px 14px; color:#F3F4F6; font-family:{ff}; font-size:{FONT_BODY}px; line-height:1.5;'>{esc}</td></tr>"
                "</table>"
                "</td></tr></table>"
            )
        elif role == "assistant":
            block = (
                f"<table width='100%' cellspacing='0' cellpadding='0' style='margin: 10px 0 6px 0; font-family:{ff};'>"
                f"<tr><td style='color:#ECECEC; font-family:{ff}; font-size:{FONT_BODY}px; line-height:1.55; padding-right:12px;'>{esc}</td>"
                f"<td align='right' valign='top' width='56' style='color:#6E6E73; font-family:{ff}; font-size:{FONT_CAPTION}px; white-space:nowrap;'>{html.escape(ts_str)}</td></tr>"
                "</table>"
            )
        else:
            block = (
                f"<div style='margin: 3px 0; color:#8E8E93; font-family:{ff}; font-size:{FONT_UI}px; line-height:1.45;'>"
                f"<span style='color:#5C5C62; font-size:{FONT_CAPTION}px;'>▸ {html.escape(ts_str)}</span>&nbsp;&nbsp;{esc}"
                "</div>"
            )
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.insertHtml(block)
        cursor.insertBlock()
        self.setTextCursor(cursor)
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

    def clear_stream(self) -> None:
        self._plain_lines.clear()
        self.clear()

    def toPlainText(self) -> str:
        return "\n".join(self._plain_lines) if self._plain_lines else super().toPlainText()


class _CodexTopStatusBar(QtWidgets.QFrame):
    """Frameless Codex-style integrated dark top status bar (draggable + live pills + window controls)."""

    def __init__(
        self,
        parent: QtWidgets.QWidget,
        *,
        on_toggle_sidebar,
        on_open_settings=None,
        on_relaunch_admin=None,
        on_apply_update=None,
    ):
        super().__init__(parent)
        self._host = parent
        self._drag_offset: QtCore.QPoint | None = None
        self.setObjectName("CodexTopBar")
        self.setFixedHeight(38)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 6, 0)
        lay.setSpacing(6)

        self.btn_sidebar = QtWidgets.QPushButton("◧")
        self.btn_sidebar.setObjectName("TopIconBtn")
        self.btn_sidebar.setFixedSize(28, 26)
        self.btn_sidebar.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_sidebar.setToolTip(tr("console.sidebar_tip"))
        self.btn_sidebar.clicked.connect(on_toggle_sidebar)
        lay.addWidget(self.btn_sidebar)

        self.brand_icon = QtWidgets.QLabel()
        self.brand_icon.setFixedSize(20, 20)
        self.brand_icon.setStyleSheet("background: transparent;")
        _brand_logo = _find_qwendive_logo_path()
        if _brand_logo is not None:
            _pm = QtGui.QPixmap(str(_brand_logo))
            if not _pm.isNull():
                self.brand_icon.setPixmap(
                    _pm.scaled(20, 20, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
                )
        lay.addWidget(self.brand_icon)

        self.brand_lbl = QtWidgets.QLabel("QwenDive")
        self.brand_lbl.setObjectName("TopBrandLbl")
        lay.addWidget(self.brand_lbl)

        self.ver_pill = QtWidgets.QLabel(f"v{APP_VERSION}")
        self.ver_pill.setObjectName("TopMutedChip")
        lay.addWidget(self.ver_pill)

        # Live Top Status Pills (Active/Standby, Lanes, Admin)
        self.pill_state = QtWidgets.QLabel(f"● {tr('console.bar_standby')}")
        self.pill_state.setObjectName("TopStateChip")
        lay.addWidget(self.pill_state)

        self.pill_lanes = QtWidgets.QLabel(tr("console.bar_lanes", active=0, max=8))
        self.pill_lanes.setObjectName("TopMutedChip")
        lay.addWidget(self.pill_lanes)

        self.btn_admin_pill: QtWidgets.QPushButton | None = None

        lay.addStretch(1)

        self.btn_top_update = QtWidgets.QPushButton("")
        self.btn_top_update.setObjectName("TopUpdateChip")
        self.btn_top_update.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_top_update.hide()
        if on_apply_update is not None:
            self.btn_top_update.clicked.connect(on_apply_update)
        lay.addWidget(self.btn_top_update)

        self.btn_lang = QtWidgets.QPushButton(tr("lang.toggle"))
        self.btn_lang.setObjectName("TopLangBtn")
        self.btn_lang.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.btn_lang.clicked.connect(lambda: toggle_lang(persist=True))
        lay.addWidget(self.btn_lang)

        self.btn_top_settings: QtWidgets.QPushButton | None = None
        if on_open_settings is not None:
            self.btn_top_settings = QtWidgets.QPushButton("⚙")
            self.btn_top_settings.setObjectName("TopIconBtn")
            self.btn_top_settings.setFixedSize(28, 26)
            self.btn_top_settings.setCursor(QtCore.Qt.PointingHandCursor)
            self.btn_top_settings.setToolTip(tr("console.btn_settings_tip"))
            self.btn_top_settings.clicked.connect(on_open_settings)
            lay.addWidget(self.btn_top_settings)

        # Clean flat dark window controls (minimize / maximize / hide to tray)
        self.btn_min = QtWidgets.QPushButton("—")
        self.btn_min.setObjectName("WinCtrlBtn")
        self.btn_min.setFixedSize(32, 28)
        self.btn_min.setToolTip(tr("console.win_min"))
        self.btn_min.clicked.connect(parent.showMinimized)

        self.btn_max = QtWidgets.QPushButton("□")
        self.btn_max.setObjectName("WinCtrlBtn")
        self.btn_max.setFixedSize(32, 28)
        self.btn_max.setToolTip(tr("console.win_max"))
        self.btn_max.clicked.connect(self._toggle_max_restore)

        self.btn_close = QtWidgets.QPushButton("✕")
        self.btn_close.setObjectName("WinCloseBtn")
        self.btn_close.setFixedSize(34, 28)
        self.btn_close.setToolTip(tr("console.win_close"))
        self.btn_close.clicked.connect(parent.hide)

        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)

    def _toggle_max_restore(self) -> None:
        if self._host.isMaximized():
            self._host.showNormal()
            self.btn_max.setText("□")
        else:
            self._host.showMaximized()
            self.btn_max.setText("❐")

    def mousePressEvent(self, ev: QtGui.QMouseEvent) -> None:
        if ev.button() == QtCore.Qt.LeftButton:
            child = self.childAt(ev.pos())
            if not isinstance(child, QtWidgets.QAbstractButton):
                if self._host.isMaximized():
                    self._host.showNormal()
                    self.btn_max.setText("□")
                self._drag_offset = ev.globalPos() - self._host.frameGeometry().topLeft()
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev: QtGui.QMouseEvent) -> None:
        if self._drag_offset is not None and (ev.buttons() & QtCore.Qt.LeftButton):
            self._host.move(ev.globalPos() - self._drag_offset)
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev: QtGui.QMouseEvent) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev: QtGui.QMouseEvent) -> None:
        child = self.childAt(ev.pos())
        if not isinstance(child, QtWidgets.QAbstractButton):
            self._toggle_max_restore()
        super().mouseDoubleClickEvent(ev)


_CODEX_CONSOLE_QSS = f"""
QWidget#CodexWindow,
QWidget#CodexWindow QWidget,
QWidget#CodexWindow QLabel,
QWidget#CodexWindow QPushButton,
QWidget#CodexWindow QLineEdit,
QWidget#CodexWindow QTextBrowser,
QWidget#CodexWindow QCheckBox {{
    font-family: "{UI_FONT_FAMILY}";
}}
QWidget#CodexWindow {{
    background: #141414;
    color: #ECECEC;
}}
QFrame#CodexOuterBorder {{
    background: #141414;
    border: 1px solid #2A2A2A;
}}
QFrame#CodexTopBar {{
    background: #181818;
    border: none;
    border-bottom: 1px solid #262626;
}}
QLabel#TopBrandLbl {{
    color: #F3F4F6;
    font-size: {FONT_BODY}px;
    font-weight: 700;
    padding: 0 2px;
    background: transparent;
}}
QLabel#TopMutedChip {{
    background: #202022;
    color: #9A9AA0;
    border: 1px solid #2C2C30;
    border-radius: 10px;
    padding: 2px 8px;
    font-size: {FONT_CAPTION}px;
    font-weight: 600;
}}
QLabel#TopStateChip {{
    background: #202022;
    color: #9A9AA0;
    border: 1px solid #2C2C30;
    border-radius: 10px;
    padding: 2px 9px;
    font-size: {FONT_CAPTION}px;
    font-weight: 700;
}}
QPushButton#TopAdminOkChip {{
    background: rgba(34, 197, 94, 24);
    color: #4ADE80;
    border: 1px solid rgba(34, 197, 94, 65);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: {FONT_CAPTION}px;
    font-weight: 600;
}}
QPushButton#TopAdminWarnChip {{
    background: rgba(245, 158, 11, 24);
    color: #F59E0B;
    border: 1px solid rgba(245, 158, 11, 75);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: {FONT_CAPTION}px;
    font-weight: 600;
}}
QPushButton#TopAdminWarnChip:hover {{
    background: rgba(245, 158, 11, 42);
}}
QPushButton#TopUpdateChip {{
    background: rgba(16, 185, 129, 32);
    color: #34D399;
    border: 1px solid rgba(16, 185, 129, 110);
    border-radius: 10px;
    padding: 2px 9px;
    font-size: {FONT_CAPTION}px;
    font-weight: 700;
}}
QPushButton#TopUpdateChip:hover {{
    background: rgba(16, 185, 129, 55);
}}
QPushButton#TopLangBtn {{
    background: #202022;
    color: #D4D4D8;
    border: 1px solid #2E2E32;
    border-radius: 8px;
    padding: 2px 9px;
    font-size: {FONT_CAPTION}px;
    font-weight: 600;
}}
QPushButton#TopLangBtn:hover {{
    background: #2B2B2F;
    color: #FFFFFF;
    border-color: #3F3F46;
}}
QPushButton#TopIconBtn {{
    background: transparent;
    color: #9A9AA0;
    border: none;
    border-radius: 6px;
    font-size: {FONT_BODY}px;
}}
QPushButton#TopIconBtn:hover {{
    background: #262628;
    color: #F5F5F5;
}}
QPushButton#WinCtrlBtn {{
    background: transparent;
    color: #A1A1AA;
    border: none;
    border-radius: 5px;
    font-size: {FONT_UI}px;
}}
QPushButton#WinCtrlBtn:hover {{
    background: #2A2A2D;
    color: #FFFFFF;
}}
QPushButton#WinCloseBtn {{
    background: transparent;
    color: #A1A1AA;
    border: none;
    border-radius: 5px;
    font-size: {FONT_UI}px;
}}
QPushButton#WinCloseBtn:hover {{
    background: #C42B1C;
    color: #FFFFFF;
}}
QFrame#CodexSidebar {{
    background: #181818;
    border: none;
    border-right: 1px solid #262626;
}}
QLabel#SideSectionLbl {{
    color: #6E6E73;
    font-size: {FONT_CAPTION}px;
    font-weight: 700;
    padding: 8px 10px 3px 10px;
    background: transparent;
}}
QPushButton#SideNavBtn {{
    background: transparent;
    color: #D4D4D8;
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    text-align: left;
    font-size: {FONT_UI}px;
    font-weight: 500;
}}
QPushButton#SideNavBtn:hover {{
    background: #232326;
    color: #FFFFFF;
}}
QPushButton#SidePrimaryBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #3B82F6, stop:1 #6366F1);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 34);
    border-radius: 9px;
    padding: 7px 11px;
    text-align: left;
    font-size: {FONT_UI}px;
    font-weight: 700;
}}
QPushButton#SidePrimaryBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4E8FF8, stop:1 #7579F5);
}}
QPushButton#SideActiveBtn {{
    background: #262629;
    color: #F5F5F5;
    border: 1px solid #3A3A3F;
    border-radius: 9px;
    padding: 7px 11px;
    text-align: left;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QPushButton#SideActiveBtn:hover {{
    background: #303034;
}}
QPushButton#SideDangerBtn {{
    background: transparent;
    color: #A1A1AA;
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    text-align: left;
    font-size: {FONT_UI}px;
    font-weight: 500;
}}
QPushButton#SideDangerBtn:hover {{
    background: rgba(239, 68, 68, 34);
    color: #FCA5A5;
}}
QFrame#MainSubHeader {{
    background: #141414;
    border: none;
    border-bottom: 1px solid #222222;
}}
QFrame#FloatingStatusPill {{
    background: #1C1C1F;
    border: 1px solid #2E2E33;
    border-radius: 13px;
}}
QFrame#ComposerBox {{
    background: #222225;
    border: 1px solid #323237;
    border-radius: 18px;
}}
QLineEdit#ComposerInput {{
    background: transparent;
    color: #ECECEC;
    border: none;
    padding: 4px 4px;
    font-size: {FONT_BODY}px;
}}
QPushButton#ComposerGhostBtn {{
    background: transparent;
    color: #9A9AA0;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QPushButton#ComposerGhostBtn:hover {{
    background: #2D2D31;
    color: #ECECEC;
}}
QPushButton#SafetyChipBtn {{
    background: transparent;
    color: #E59838;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: {FONT_UI}px;
    font-weight: 600;
}}
QPushButton#SafetyChipBtn:hover {{
    background: rgba(229, 152, 56, 26);
}}
QCheckBox {{
    color: #A1A1AA;
    font-size: {FONT_CAPTION}px;
    spacing: 6px;
}}
"""


class _ComposerCtaButton(QtWidgets.QPushButton):
    """Sleek circular vector CTA button (Start / Send / Stop) with brand indigo/sky/crimson gradients."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self._mode: str = "start"  # "start" | "send" | "stop"
        self._hovered: bool = False
        self.setFixedSize(34, 34)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("background: transparent; border: none;")

    @property
    def cta_mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        m = mode if mode in ("start", "send", "stop") else "start"
        if m != self._mode:
            self._mode = m
            self.update()

    def enterEvent(self, ev):
        self._hovered = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hovered = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        grad = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        pressed = self.isDown()
        if self._mode == "stop":
            c0 = "#B91C1C" if pressed else ("#EF4444" if self._hovered else "#DC2626")
            c1 = "#DC2626" if pressed else ("#F87171" if self._hovered else "#EF4444")
        elif self._mode == "send":
            c0 = "#1D4ED8" if pressed else ("#3B82F6" if self._hovered else "#2563EB")
            c1 = "#0284C7" if pressed else ("#56CCF2" if self._hovered else "#38BDF8")
        else:
            c0 = "#2563EB" if pressed else ("#4E8FF8" if self._hovered else "#3B82F6")
            c1 = "#4F46E5" if pressed else ("#7579F5" if self._hovered else "#6366F1")
        grad.setColorAt(0.0, QtGui.QColor(c0))
        grad.setColorAt(1.0, QtGui.QColor(c1))
        p.setBrush(QtGui.QBrush(grad))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 58 if self._hovered else 38), 1.0))
        p.drawEllipse(r)

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        fg = QtGui.QColor("#FFFFFF")
        if self._mode == "stop":
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(fg)
            p.drawRoundedRect(QtCore.QRectF(cx - 5.0, cy - 5.0, 10.0, 10.0), 2.5, 2.5)
        elif self._mode == "send":
            pen = QtGui.QPen(fg, 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawLine(QtCore.QPointF(cx, cy + 5.2), QtCore.QPointF(cx, cy - 4.8))
            path = QtGui.QPainterPath()
            path.moveTo(cx - 4.4, cy - 0.8)
            path.lineTo(cx, cy - 5.2)
            path.lineTo(cx + 4.4, cy - 0.8)
            p.drawPath(path)
        else:
            # Optically centered rounded Play triangle (+1.2px horizontal shift)
            ox = cx + 1.2
            tri = QtGui.QPolygonF([
                QtCore.QPointF(ox - 4.2, cy - 5.0),
                QtCore.QPointF(ox + 4.8, cy),
                QtCore.QPointF(ox - 4.2, cy + 5.0),
            ])
            pen = QtGui.QPen(fg, 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(fg)
            p.drawPolygon(tri)
        p.end()


class _ContinuousButton(QtWidgets.QPushButton):
    """Round toggle button left of the main CTA: continuous / autonomous mode."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self._on: bool = False
        self._hovered: bool = False
        self.setFixedSize(34, 34)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("background: transparent; border: none;")
        self.setToolTip(tr("console.cont_tip_off"))

    @property
    def is_on(self) -> bool:
        return self._on

    def apply_language(self) -> None:
        self.setToolTip(tr("console.cont_tip_on") if self._on else tr("console.cont_tip_off"))

    def set_on(self, on: bool) -> None:
        self._on = bool(on)
        self.apply_language()
        self.update()

    def enterEvent(self, ev):
        self._hovered = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hovered = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        grad = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        pressed = self.isDown()
        if self._on:
            c0 = "#B45309" if pressed else ("#F59E0B" if self._hovered else "#D97706")
            c1 = "#EA580C" if pressed else ("#FBBF24" if self._hovered else "#F59E0B")
        else:
            c0 = "#27272A" if pressed else ("#3F3F46" if self._hovered else "#2E2E33")
            c1 = "#3F3F46" if pressed else ("#52525B" if self._hovered else "#3A3A40")
        grad.setColorAt(0.0, QtGui.QColor(c0))
        grad.setColorAt(1.0, QtGui.QColor(c1))
        p.setBrush(QtGui.QBrush(grad))
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 70 if self._on else (52 if self._hovered else 30)), 1.0))
        p.drawEllipse(r)
        fg = QtGui.QColor("#FFFFFF" if self._on else "#A1A1AA")
        pen = QtGui.QPen(fg, 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        path = QtGui.QPainterPath()
        path.moveTo(cx, cy)
        path.cubicTo(cx - 4.5, cy - 5.6, cx - 9.5, cy - 4.8, cx - 9.5, cy)
        path.cubicTo(cx - 9.5, cy + 4.8, cx - 4.5, cy + 5.6, cx, cy)
        path.cubicTo(cx + 4.5, cy - 5.6, cx + 9.5, cy - 4.8, cx + 9.5, cy)
        path.cubicTo(cx + 9.5, cy + 4.8, cx + 4.5, cy + 5.6, cx, cy)
        p.drawPath(path)
        p.end()


# ---- QwenDive Codex-Style Desktop Console with Integrated Dark Top Status Bar ----
class QwenDiveConsole(QtWidgets.QWidget):
    def __init__(
        self,
        on_toggle_active,
        on_enroll_vp,
        on_toggle_draw,
        on_recenter,
        on_quit,
        on_open_settings=None,
        *,
        on_toggle_annotate=None,
        on_clear_annotations=None,
        on_cycle_safety=None,
        on_submit_text=None,
        on_relaunch_admin=None,
        on_apply_update=None,
        on_toggle_mic_mute=None,
        on_select_model=None,
        on_toggle_continuous=None,
    ):
        super().__init__()
        self._active_ui = False
        self._continuous_ui = False
        self._mic_muted_ui = False
        self._voice_reply_on = False
        self._annotate_only = False
        self._safety_mode = "auto"
        self._lanes_active = 0
        self._lanes_max = 8
        self._active_model = "Muse-Glimmer-1.5-30B-FP8"
        self._available_models: list[str] = ["Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8", "SkyCUA-27B"]
        self._draw_hk = "⌥D" if IS_MAC else "Alt+D"
        self._on_toggle_active = on_toggle_active
        self._on_submit_text = on_submit_text
        self._on_toggle_mic_mute = on_toggle_mic_mute
        self._on_select_model = on_select_model
        self._on_toggle_continuous = on_toggle_continuous

        self.setObjectName("CodexWindow")
        self.setWindowTitle(tr("console.win_title"))
        self.setWindowIcon(make_qwendive_tray_icon(False))
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.Window)
        self.setStyleSheet(_CODEX_CONSOLE_QSS)

        outer_lay = QtWidgets.QVBoxLayout(self)
        outer_lay.setContentsMargins(0, 0, 0, 0)
        outer_lay.setSpacing(0)

        self._border_frame = QtWidgets.QFrame()
        self._border_frame.setObjectName("CodexOuterBorder")
        frame_lay = QtWidgets.QVBoxLayout(self._border_frame)
        frame_lay.setContentsMargins(0, 0, 0, 0)
        frame_lay.setSpacing(0)
        outer_lay.addWidget(self._border_frame)

        # 1. Integrated Frameless Dark Top Status Bar (Codex style)
        self.top_bar = _CodexTopStatusBar(
            self,
            on_toggle_sidebar=self._toggle_sidebar,
            on_open_settings=on_open_settings,
            on_relaunch_admin=on_relaunch_admin,
            on_apply_update=on_apply_update,
        )
        self.btn_lang = self.top_bar.btn_lang
        frame_lay.addWidget(self.top_bar)

        # 2. Main Split Body: Collapsible Left Rail + Center Codex Canvas
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        frame_lay.addLayout(body, 1)

        # Left Sidebar (#181818)
        self.sidebar = QtWidgets.QFrame()
        self.sidebar.setObjectName("CodexSidebar")
        self.sidebar.setFixedWidth(228)
        side_lay = QtWidgets.QVBoxLayout(self.sidebar)
        side_lay.setContentsMargins(10, 10, 10, 10)
        side_lay.setSpacing(4)

        self.hdr_lbl = QtWidgets.QLabel(tr("console.header"))
        self.hdr_lbl.setStyleSheet(
            f"color:#F3F4F6; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_BODY}px; font-weight:700; padding: 2px 6px 6px 6px; background:transparent;"
        )
        self.hdr_lbl.setWordWrap(True)
        side_lay.addWidget(self.hdr_lbl)

        self.btn_toggle = QtWidgets.QPushButton(tr("console.btn_wake"))
        self.btn_toggle.setObjectName("SidePrimaryBtn")
        self.btn_toggle.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_toggle.clicked.connect(on_toggle_active)
        side_lay.addWidget(self.btn_toggle)

        self._sec_controls = QtWidgets.QLabel(tr("console.nav_controls"))
        self._sec_controls.setObjectName("SideSectionLbl")
        side_lay.addWidget(self._sec_controls)

        self.btn_draw = QtWidgets.QPushButton(tr("console.btn_draw", hk=self._draw_hk))
        self.btn_draw.setObjectName("SideNavBtn")
        self.btn_draw.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_draw.clicked.connect(on_toggle_draw)
        side_lay.addWidget(self.btn_draw)

        self.btn_vp = QtWidgets.QPushButton(tr("console.btn_tts_off"))
        self.btn_vp.setObjectName("SideNavBtn")
        self.btn_vp.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_vp.clicked.connect(on_enroll_vp)
        side_lay.addWidget(self.btn_vp)

        self.btn_center = QtWidgets.QPushButton(tr("console.btn_center"))
        self.btn_center.setObjectName("SideNavBtn")
        self.btn_center.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_center.clicked.connect(on_recenter)
        side_lay.addWidget(self.btn_center)

        self.btn_clear_ink = QtWidgets.QPushButton(tr("console.btn_clear_ink"))
        self.btn_clear_ink.setObjectName("SideNavBtn")
        self.btn_clear_ink.setCursor(QtCore.Qt.PointingHandCursor)
        if on_clear_annotations is not None:
            self.btn_clear_ink.clicked.connect(on_clear_annotations)
        side_lay.addWidget(self.btn_clear_ink)

        self._sec_session = QtWidgets.QLabel(tr("console.nav_session"))
        self._sec_session.setObjectName("SideSectionLbl")
        side_lay.addWidget(self._sec_session)

        self.sub_info = QtWidgets.QLabel("SenseVoice-int8 · CAM++ · UIA · Memory")
        self.sub_info.setWordWrap(True)
        self.sub_info.setStyleSheet(
            f"color:#8E8E93; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; background:#141416; "
            "border:1px solid #242428; border-radius:8px; padding:7px 8px;"
        )
        side_lay.addWidget(self.sub_info)

        if IS_MAC:
            self.text_only = QtWidgets.QCheckBox(tr("console.mac_text_only"))
            self.guide = QtWidgets.QCheckBox(tr("console.mac_guide"))
            self.strict = QtWidgets.QCheckBox(tr("console.mac_strict"))
            for option in (self.text_only, self.guide, self.strict):
                side_lay.addWidget(option)

        side_lay.addStretch(1)

        sep = QtWidgets.QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background:#262626; border:none;")
        side_lay.addWidget(sep)

        self.btn_settings: QtWidgets.QPushButton | None = None
        if on_open_settings is not None:
            self.btn_settings = QtWidgets.QPushButton(tr("console.btn_settings"))
            self.btn_settings.setObjectName("SideNavBtn")
            self.btn_settings.setCursor(QtCore.Qt.PointingHandCursor)
            self.btn_settings.setToolTip(tr("console.btn_settings_tip"))
            self.btn_settings.clicked.connect(on_open_settings)
            side_lay.addWidget(self.btn_settings)

        self.btn_quit = QtWidgets.QPushButton(tr("console.btn_quit"))
        self.btn_quit.setObjectName("SideDangerBtn")
        self.btn_quit.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_quit.clicked.connect(on_quit)
        side_lay.addWidget(self.btn_quit)
        # Keep main home view ultra-minimal by default; auxiliary buttons live in the collapsible drawer / tray
        self.sidebar.hide()
        body.addWidget(self.sidebar)

        # Right Main Canvas (#141414)
        main_col = QtWidgets.QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(0)
        body.addLayout(main_col, 1)

        # Sub-Header Bar (like Codex thread header)
        sub_hdr = QtWidgets.QFrame()
        sub_hdr.setObjectName("MainSubHeader")
        sub_hdr.setFixedHeight(38)
        sh_lay = QtWidgets.QHBoxLayout(sub_hdr)
        sh_lay.setContentsMargins(18, 0, 14, 0)
        sh_lay.setSpacing(8)
        self._session_title = QtWidgets.QLabel(tr("console.bar_session"))
        self._session_title.setStyleSheet(
            f"color:#ECECEC; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_BODY}px; font-weight:600; background:transparent;"
        )
        self.badge = QtWidgets.QLabel(tr("console.badge_standby"))
        self.badge.setStyleSheet(
            f"color:#8E8E93; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:500; background:transparent;"
        )
        self.btn_clear_log = QtWidgets.QPushButton(tr("console.btn_clear_log"))
        self.btn_clear_log.setObjectName("ComposerGhostBtn")
        self.btn_clear_log.setCursor(QtCore.Qt.PointingHandCursor)
        sh_lay.addWidget(self._session_title)
        sh_lay.addWidget(self.badge)
        sh_lay.addStretch(1)
        sh_lay.addWidget(self.btn_clear_log)
        main_col.addWidget(sub_hdr)

        # Conversation / Activity Stream
        self.log_box = _CodexTranscriptView()
        self.btn_clear_log.clicked.connect(self.log_box.clear_stream)
        main_col.addWidget(self.log_box, 1)

        # Centered Floating Status Pill above Composer (just like Codex's `∞ 休眠中` pill!)
        pill_wrap = QtWidgets.QHBoxLayout()
        pill_wrap.setContentsMargins(18, 4, 18, 6)
        pill_wrap.addStretch(1)
        self._status_pill_frame = QtWidgets.QFrame()
        self._status_pill_frame.setObjectName("FloatingStatusPill")
        sp_lay = QtWidgets.QHBoxLayout(self._status_pill_frame)
        sp_lay.setContentsMargins(14, 4, 14, 4)
        self._status_pill_lbl = QtWidgets.QLabel(tr("console.status_pill_standby"))
        self._status_pill_lbl.setStyleSheet(
            f"color:#B0B0B6; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:500; background:transparent;"
        )
        sp_lay.addWidget(self._status_pill_lbl)
        pill_wrap.addWidget(self._status_pill_frame)
        pill_wrap.addStretch(1)
        main_col.addLayout(pill_wrap)

        # Bottom Floating Codex Composer Pill (#222225, 18px radius)
        comp_outer = QtWidgets.QHBoxLayout()
        comp_outer.setContentsMargins(20, 0, 20, 14)
        self._composer = QtWidgets.QFrame()
        self._composer.setObjectName("ComposerBox")
        comp_lay = QtWidgets.QVBoxLayout(self._composer)
        comp_lay.setContentsMargins(14, 10, 12, 8)
        comp_lay.setSpacing(8)

        self.command_box = QtWidgets.QLineEdit()
        self.command_box.setObjectName("ComposerInput")
        self.command_box.setPlaceholderText(tr("console.composer_ph"))
        self.command_box.returnPressed.connect(self._on_composer_enter)
        self.command_box.textChanged.connect(self._refresh_composer_cta)
        comp_lay.addWidget(self.command_box)

        comp_bar = QtWidgets.QHBoxLayout()
        comp_bar.setContentsMargins(0, 0, 0, 0)
        comp_bar.setSpacing(6)

        self.btn_comp_draw = QtWidgets.QPushButton("✏️")
        self.btn_comp_draw.setObjectName("ComposerGhostBtn")
        self.btn_comp_draw.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_comp_draw.setToolTip(tr("console.btn_draw", hk=self._draw_hk))
        self.btn_comp_draw.clicked.connect(on_toggle_draw)
        self.btn_comp_draw.hide()
        comp_bar.addWidget(self.btn_comp_draw)

        comp_bar.addStretch(1)

        self.btn_comp_model = QtWidgets.QPushButton(f"⚡ {self._active_model} ▾")
        self.btn_comp_model.setObjectName("ComposerGhostBtn")
        self.btn_comp_model.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_comp_model.setToolTip(tr("console.model_tip"))
        self.btn_comp_model.clicked.connect(self._open_model_menu)
        comp_bar.addWidget(self.btn_comp_model)

        self._comp_meta = QtWidgets.QLabel("0/8")
        self._comp_meta.setStyleSheet(
            f"color:#8E8E93; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:500; background:transparent; padding-right:4px;"
        )
        comp_bar.addWidget(self._comp_meta)

        self.btn_comp_mic = QtWidgets.QPushButton("🎤")
        self.btn_comp_mic.setObjectName("ComposerGhostBtn")
        self.btn_comp_mic.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_comp_mic.setToolTip(tr("console.mic_on_tip"))
        if on_toggle_mic_mute is not None:
            self.btn_comp_mic.clicked.connect(on_toggle_mic_mute)
        comp_bar.addWidget(self.btn_comp_mic)

        self.btn_comp_cta = _ComposerCtaButton()
        self.btn_comp_cta.setObjectName("ComposerCircleBtn")
        self.btn_comp_cta.clicked.connect(self._on_cta_clicked)
        comp_bar.addWidget(self.btn_comp_cta)

        comp_lay.addLayout(comp_bar)
        comp_outer.addWidget(self._composer)
        main_col.addLayout(comp_outer)

        # Subtle corner resize grip for frameless resizing
        grip_row = QtWidgets.QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 2, 2)
        grip_row.addStretch(1)
        grip_row.addWidget(QtWidgets.QSizeGrip(self))
        frame_lay.addLayout(grip_row)

        self._fit_window()

    def _fit_window(self) -> None:
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            tw = min(880, max(620, int(avail.width() * 0.72)))
            th = min(600, max(440, int(avail.height() * 0.74)))
            self.setMinimumSize(min(600, tw), min(420, th))
            self.resize(tw, th)
            self.move(avail.x() + max(0, (avail.width() - tw) // 2), avail.y() + max(0, (avail.height() - th) // 2))
        else:
            self.setMinimumSize(600, 420)
            self.resize(860, 580)

    def _toggle_sidebar(self) -> None:
        self.sidebar.setVisible(not self.sidebar.isVisible())

    def _on_composer_enter(self) -> None:
        txt = self.command_box.text().strip()
        if not txt:
            return
        if self._on_submit_text is not None:
            self._on_submit_text(txt)

    def _on_continuous_clicked(self) -> None:
        if self._on_toggle_continuous is not None:
            self._on_toggle_continuous()

    def set_continuous_ui(self, on: bool) -> None:
        self._continuous_ui = bool(on)

    def _on_cta_clicked(self) -> None:
        txt = self.command_box.text().strip()
        if txt and self._on_submit_text is not None:
            self._on_submit_text(txt)
        else:
            self._on_toggle_active()

    def _refresh_composer_cta(self) -> None:
        has_txt = bool(self.command_box.text().strip())
        if has_txt:
            self.btn_comp_cta.set_mode("send")
        elif self._active_ui:
            self.btn_comp_cta.set_mode("stop")
        else:
            self.btn_comp_cta.set_mode("start")

    def _open_model_menu(self) -> None:
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background: #18181A; color: #ECECEC; border: 1px solid #2E2E33; border-radius: 10px; padding: 5px; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; }}"
            "QMenu::item { padding: 6px 14px; border-radius: 6px; }"
            "QMenu::item:selected { background: #26262B; }"
        )
        models = list(self._available_models) or [self._active_model]
        if self._active_model and self._active_model not in models:
            models.insert(0, self._active_model)
        actions: dict[Any, str] = {}
        for m in models:
            prefix = "✓ " if m == self._active_model else "   "
            act = menu.addAction(f"{prefix}{m}")
            actions[act] = m
        pos = self.btn_comp_model.mapToGlobal(QtCore.QPoint(0, -menu.sizeHint().height() - 4))
        chosen = menu.exec_(pos)
        if chosen in actions and self._on_select_model is not None:
            self._on_select_model(actions[chosen])

    def set_model_ui(self, active_model: str, available_models: list[str] | None = None) -> None:
        if available_models:
            self._available_models = [str(m).strip() for m in available_models if str(m).strip()]
        if active_model:
            self._active_model = str(active_model).strip()
        self.btn_comp_model.setText(f"⚡ {self._active_model} ▾")
        self.btn_comp_model.setToolTip(tr("console.model_tip"))

    def set_lanes_ui(self, active: int, max_lanes: int) -> None:
        self._lanes_active = int(active)
        self._lanes_max = int(max_lanes)
        self.top_bar.pill_lanes.setText(tr("console.bar_lanes", active=self._lanes_active, max=self._lanes_max))
        self._comp_meta.setText(f"{self._lanes_active}/{self._lanes_max}")

    def set_safety_ui(self, mode: str) -> None:
        self._safety_mode = mode
        self._check_quietly("strict", mode == "strict")

    def set_annotate_ui(self, annotate_only: bool) -> None:
        self._annotate_only = bool(annotate_only)
        self._check_quietly("guide", self._annotate_only)

    def _check_quietly(self, name: str, on: bool) -> None:
        box = getattr(self, name, None)  # These checkboxes exist on macOS only.
        if box is not None:
            old = box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(old)

    def set_live_caption(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        if self._active_ui:
            self._status_pill_lbl.setText(f"● {clean[:48]}")

    def set_update_badge(self, version: str) -> None:
        if version:
            self.top_bar.btn_top_update.setText(f"⬆️ v{version}")
            self.top_bar.btn_top_update.show()
        else:
            self.top_bar.btn_top_update.hide()

    def apply_language(self) -> None:
        self.setWindowTitle(tr("console.win_title"))
        self.hdr_lbl.setText(tr("console.header"))
        self._session_title.setText(tr("console.bar_session"))
        self._sec_controls.setText(tr("console.nav_controls"))
        self._sec_session.setText(tr("console.nav_session"))
        self.btn_lang.setText(tr("lang.toggle"))
        self.btn_lang.setToolTip(tr("lang.toggle_tip"))
        self.top_bar.btn_sidebar.setToolTip(tr("console.sidebar_tip"))
        self.top_bar.btn_min.setToolTip(tr("console.win_min"))
        self.top_bar.btn_max.setToolTip(tr("console.win_max"))
        self.top_bar.btn_close.setToolTip(tr("console.win_close"))
        if self.top_bar.btn_admin_pill is not None:
            self.top_bar.btn_admin_pill.setText(
                f"🛡️ {tr('console.bar_admin')}" if is_client_admin() else f"🛡️ {tr('console.bar_elevate')}"
            )
        if self.top_bar.btn_top_settings is not None:
            self.top_bar.btn_top_settings.setToolTip(tr("console.btn_settings_tip"))
        self.set_lanes_ui(self._lanes_active, self._lanes_max)
        self.set_safety_ui(self._safety_mode)
        self.set_annotate_ui(self._annotate_only)
        self.set_active_ui(self._active_ui)
        self.btn_vp.setText(tr("console.btn_tts_on") if self._voice_reply_on else tr("console.btn_tts_off"))
        self.btn_draw.setText(tr("console.btn_draw", hk=self._draw_hk))
        self.btn_comp_draw.setToolTip(tr("console.btn_draw", hk=self._draw_hk))
        self.btn_center.setText(tr("console.btn_center"))
        self.btn_clear_ink.setText(tr("console.btn_clear_ink"))
        self.btn_clear_log.setText(tr("console.btn_clear_log"))
        self.command_box.setPlaceholderText(tr("console.composer_ph"))
        if self.btn_settings is not None:
            self.btn_settings.setText(tr("console.btn_settings"))
            self.btn_settings.setToolTip(tr("console.btn_settings_tip"))
        self.btn_quit.setText(tr("console.btn_quit"))
        self.btn_comp_model.setToolTip(tr("console.model_tip"))
        self.set_mic_muted_ui(self._mic_muted_ui)
        if IS_MAC:
            self.text_only.setText(tr("console.mac_text_only"))
            self.guide.setText(tr("console.mac_guide"))
            self.strict.setText(tr("console.mac_strict"))

    def set_voice_reply_ui(self, enabled: bool) -> None:
        self._voice_reply_on = bool(enabled)
        self.btn_vp.setText(tr("console.btn_tts_on") if self._voice_reply_on else tr("console.btn_tts_off"))

    def set_mic_muted_ui(self, muted: bool) -> None:
        self._mic_muted_ui = bool(muted)
        if self._mic_muted_ui:
            self.btn_comp_mic.setText("🔇")
            self.btn_comp_mic.setToolTip(tr("console.mic_off_tip"))
            self.btn_comp_mic.setStyleSheet(
                f"background:rgba(245,158,11,26); color:#FBBF24; border:1px solid rgba(245,158,11,90); "
                f"border-radius:8px; padding:3px 7px; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px;"
            )
            if self._active_ui:
                self._status_pill_lbl.setText(tr("console.status_text_only"))
        else:
            self.btn_comp_mic.setText("🎤")
            self.btn_comp_mic.setToolTip(tr("console.mic_on_tip"))
            self.btn_comp_mic.setStyleSheet("")
            if self._active_ui:
                self._status_pill_lbl.setText(tr("console.status_pill_active"))
        if IS_MAC and hasattr(self, "text_only"):
            old = self.text_only.blockSignals(True)
            self.text_only.setChecked(self._mic_muted_ui)
            self.text_only.blockSignals(old)

    def set_active_ui(self, active: bool):
        self._active_ui = bool(active)
        if active:
            self.badge.setText(tr("console.badge_active"))
            self.badge.setStyleSheet(
                f"color:#4ADE80; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:600; background:transparent;"
            )
            self.top_bar.pill_state.setText(f"● {tr('console.bar_active')}")
            self.top_bar.pill_state.setStyleSheet(
                f"background:rgba(34,197,94,28); color:#4ADE80; border:1px solid rgba(34,197,94,80); "
                f"border-radius:10px; padding:2px 9px; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; font-weight:700;"
            )
            self._status_pill_lbl.setText(tr("console.status_pill_active"))
            self._status_pill_lbl.setStyleSheet(
                f"color:#E4E4E7; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:600; background:transparent;"
            )
            self.btn_toggle.setText(tr("console.btn_sleep"))
            self.btn_toggle.setObjectName("SideActiveBtn")
        else:
            self.badge.setText(tr("console.badge_standby"))
            self.badge.setStyleSheet(
                f"color:#8E8E93; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:500; background:transparent;"
            )
            self.top_bar.pill_state.setText(f"● {tr('console.bar_standby')}")
            self.top_bar.pill_state.setStyleSheet(
                f"background:#202022; color:#9A9AA0; border:1px solid #2C2C30; "
                f"border-radius:10px; padding:2px 9px; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; font-weight:700;"
            )
            self._status_pill_lbl.setText(tr("console.status_pill_standby"))
            self._status_pill_lbl.setStyleSheet(
                f"color:#9A9AA0; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_UI}px; font-weight:500; background:transparent;"
            )
            self.btn_toggle.setText(tr("console.btn_wake"))
            self.btn_toggle.setObjectName("SidePrimaryBtn")
        self.btn_toggle.style().unpolish(self.btn_toggle)
        self.btn_toggle.style().polish(self.btn_toggle)
        self._refresh_composer_cta()

    def showEvent(self, ev):
        super().showEvent(ev)
        hwnd = int(self.winId())
        exclude_hwnd_from_capture(hwnd)
        _register_console_hwnd(hwnd)
        _apply_win11_dark_frame(hwnd, rounded=True)

    def closeEvent(self, ev):
        ev.ignore()
        self.hide()

    def append_log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        self.log_box.appendPlainText(f"[{ts}] {msg}")


# ---- Non-Intrusive Auto-Update Ready Floating Toast (Codex Dark Graphite) ----
class UpdateReadyBanner(QtWidgets.QFrame):
    def __init__(self, on_apply_update, parent=None):
        super().__init__(parent)
        self._on_apply = on_apply_update
        self._ver = ""
        self._launching = False
        self.setWindowTitle(tr("upd.win_title"))
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.Tool
        )
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setStyleSheet(
            "QFrame { background: rgba(24, 24, 26, 248); border: 1px solid #3A3A40; border-radius: 14px; }"
            f"QLabel {{ color: #ECECEC; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_BODY}px; font-weight: 600; border: none; background: transparent; }}"
            f"QPushButton#UpdBtn {{ background: #F5F5F5; color: #141414; border: none; border-radius: 8px; padding: 5px 12px; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; font-weight: 700; }}"
            "QPushButton#UpdBtn:hover { background: #FFFFFF; }"
            "QPushButton#UpdBtn:disabled { background: #3F3F46; color: #A1A1AA; }"
            f"QPushButton#LaterBtn {{ background: #262629; color: #D4D4D8; border: 1px solid #34343A; border-radius: 8px; padding: 5px 9px; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; font-weight: 600; }}"
            "QPushButton#LaterBtn:hover { background: #323237; }"
        )
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(14, 9, 10, 9)
        lay.setSpacing(10)
        self.lbl = QtWidgets.QLabel(tr("upd.ready_short"))
        self.btn_go = QtWidgets.QPushButton(tr("upd.btn_now"))
        self.btn_go.setObjectName("UpdBtn")
        self.btn_go.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_go.clicked.connect(self._on_apply)
        self.btn_later = QtWidgets.QPushButton(tr("upd.btn_later"))
        self.btn_later.setObjectName("LaterBtn")
        self.btn_later.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_later.clicked.connect(self.hide)
        lay.addWidget(self.lbl)
        lay.addWidget(self.btn_go)
        lay.addWidget(self.btn_later)

    def apply_language(self) -> None:
        self.setWindowTitle(tr("upd.win_title"))
        if self._ver:
            self.lbl.setText(tr("upd.banner_ver", ver=self._ver))
        else:
            self.lbl.setText(tr("upd.ready_short"))
        self.btn_go.setText(tr("upd.btn_launching") if self._launching else tr("upd.btn_now"))
        self.btn_later.setText(tr("upd.btn_later"))
        if self.isVisible():
            self.adjustSize()

    def set_launching(self, launching: bool) -> None:
        self._launching = bool(launching)
        self.btn_go.setEnabled(not launching)
        self.btn_later.setEnabled(not launching)
        self.btn_go.setText(tr("upd.btn_launching") if launching else tr("upd.btn_now"))
        self.adjustSize()

    def show_version(self, version: str) -> None:
        self._ver = version
        self._launching = False
        self.btn_go.setEnabled(True)
        self.btn_later.setEnabled(True)
        self.btn_go.setText(tr("upd.btn_now"))
        self.btn_later.setText(tr("upd.btn_later"))
        self.lbl.setText(tr("upd.banner_ver", ver=version))
        self.adjustSize()
        geo = QtWidgets.QApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - self.width() - 18, geo.bottom() - self.height() - 18)
        self.show()
        self.raise_()

    def showEvent(self, ev):
        super().showEvent(ev)
        hwnd = int(self.winId())
        exclude_hwnd_from_capture(hwnd)
        _register_head_unit_hwnd(hwnd)


# ---- Zero-Drift 1:1 Skydive Minimal Head-Unit for QwenDive (千跃) ----
class QwenDiveHeadUnit(QtWidgets.QWidget):
    FIXED_WIDTH = 340
    sig_update_launched = QtCore.pyqtSignal(bool, str)

    def __init__(self, worker: QwenDiveWorker, overlay: QwenDiveOverlay):
        super().__init__()
        self.worker = worker
        self.overlay = overlay
        self._drag_pos: QtCore.QPoint | None = None

        self.setWindowTitle("QwenDive")
        if IS_LINUX:
            self.setWindowFlags(
                QtCore.Qt.Window
                | QtCore.Qt.FramelessWindowHint
                | QtCore.Qt.WindowStaysOnTopHint
                | QtCore.Qt.WindowDoesNotAcceptFocus
            )
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        else:
            self.setWindowFlags(
                QtCore.Qt.FramelessWindowHint
                | QtCore.Qt.WindowStaysOnTopHint
                | QtCore.Qt.Tool
                | QtCore.Qt.WindowDoesNotAcceptFocus
            )
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        if IS_MAC:
            # Stay visible, and never take the focus from the app being controlled.
            self.setWindowFlag(QtCore.Qt.WindowDoesNotAcceptFocus)
            for window in (self, overlay):
                window.setAttribute(QtCore.Qt.WA_MacAlwaysShowToolWindow)
                window.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(self.FIXED_WIDTH)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 2, 6, 6)
        root.setSpacing(5)
        root.setAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)

        self.orb = QwenDiveOrb()
        root.addWidget(self.orb, 0, QtCore.Qt.AlignHCenter)

        self.pill = QtWidgets.QFrame()
        self.pill.setFixedHeight(32)
        self.pill.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        self.pill.setStyleSheet(
            "QFrame { background: rgba(24, 24, 26, 238); border: 1px solid rgba(255, 255, 255, 34); border-radius: 16px; }"
        )
        pl = QtWidgets.QHBoxLayout(self.pill)
        pl.setContentsMargins(14, 0, 5, 0)
        pl.setSpacing(10)

        self.status_lbl = QtWidgets.QLabel(tr("head.listening"))
        self.status_lbl.setStyleSheet(
            f"color: #F8FAFC; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_BODY}px; font-weight: 600; border: none; background: transparent;"
        )
        self.status_lbl.setMaximumWidth(260)
        pl.addWidget(self.status_lbl)

        self.stop_btn = MinimalStopButton()
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        pl.addWidget(self.stop_btn)
        root.addWidget(self.pill, 0, QtCore.Qt.AlignHCenter)

        self.update_bar = QtWidgets.QFrame()
        self.update_bar.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        self.update_bar.setStyleSheet(
            "QFrame { background: rgba(24, 24, 26, 244); border: 1px solid rgba(52, 211, 153, 180); border-radius: 13px; }"
        )
        ul = QtWidgets.QHBoxLayout(self.update_bar)
        ul.setContentsMargins(10, 3, 7, 3)
        ul.setSpacing(7)
        self.update_bar_lbl = QtWidgets.QLabel(tr("upd.ready_short"))
        self.update_bar_lbl.setStyleSheet(
            f"color: #A7F3D0; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; font-weight: 600; border: none;"
        )
        self.btn_head_update = QtWidgets.QPushButton(tr("upd.btn_head"))
        self.btn_head_update.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_head_update.setStyleSheet(
            f"background:#10B981; color:#FFFFFF; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; font-weight:700; border-radius:8px; padding:2px 9px; border:none;"
        )
        self.btn_head_update.clicked.connect(self._apply_pending_update)
        ul.addWidget(self.update_bar_lbl)
        ul.addWidget(self.btn_head_update)
        self.update_bar.hide()
        root.addWidget(self.update_bar, 0, QtCore.Qt.AlignHCenter)

        # Secondary Confirmation Bar (ONLY appears for high-stakes financial / wallet / destructive actions!)
        self.approval_bar = QtWidgets.QFrame()
        self.approval_bar.setSizePolicy(QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Fixed)
        self.approval_bar.setStyleSheet(
            "QFrame { background: rgba(28, 22, 16, 248); border: 1px solid rgba(245, 158, 11, 210); border-radius: 13px; }"
        )
        al = QtWidgets.QHBoxLayout(self.approval_bar)
        al.setContentsMargins(10, 4, 8, 4)
        al.setSpacing(6)
        self.approval_bar_lbl = QtWidgets.QLabel("")
        self.approval_bar_lbl.setStyleSheet(
            f"color: #FDE68A; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; font-weight: 600; border: none; background: transparent;"
        )
        self.approval_bar_lbl.setTextFormat(QtCore.Qt.PlainText)  # Model text must not be parsed as markup.
        self.approval_bar_lbl.setWordWrap(True)
        self.approval_bar_lbl.setMinimumWidth(300)
        self.approval_bar_lbl.setMaximumWidth(420)
        self.btn_approve_ok = QtWidgets.QPushButton(tr("approval.btn_ok"))
        self.btn_approve_ok.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_approve_ok.setStyleSheet(
            f"background:#10B981; color:#FFFFFF; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; font-weight:700; border-radius:8px; padding:3px 9px; border:none;"
        )
        self.btn_approve_ok.clicked.connect(lambda: self._decide(True))
        self.btn_approve_cancel = QtWidgets.QPushButton(tr("approval.btn_cancel"))
        self.btn_approve_cancel.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_approve_cancel.setStyleSheet(
            f"background:#3F3F46; color:#F4F4F5; font-family:'{UI_FONT_FAMILY}'; font-size:{FONT_CAPTION}px; font-weight:600; border-radius:8px; padding:3px 8px; border:none;"
        )
        self.btn_approve_cancel.clicked.connect(lambda: self._decide(False))
        al.addWidget(self.approval_bar_lbl)
        al.addWidget(self.btn_approve_ok)
        al.addWidget(self.btn_approve_cancel)
        self.approval_bar.hide()
        root.addWidget(self.approval_bar, 0, QtCore.Qt.AlignHCenter)

        self._pending_update_ver = ""
        self._pending_update_path = ""
        self._applying_update = False
        self._settings_dialog: SettingsDialog | None = None
        self._feedback_dialog: FeedbackDialog | None = None
        self.update_banner = UpdateReadyBanner(self._apply_pending_update)
        self.sig_update_launched.connect(self._on_update_launched)

        self.console = QwenDiveConsole(
            self.toggle_session,
            self._toggle_voice_reply,
            self.toggle_draw_mode,
            self.recenter_top,
            self.quit_app,
            on_open_settings=self._show_settings,
            on_clear_annotations=self.overlay.clear_annotations,
            on_submit_text=self._submit_console_text,
            on_apply_update=self._apply_pending_update,
            on_toggle_mic_mute=self.toggle_mic_mute,
            on_select_model=self._select_model,
            on_toggle_continuous=self.toggle_continuous_mode,
        )
        self._icon_standby = make_qwendive_tray_icon(active=False)
        self._icon_active = make_qwendive_tray_icon(active=True)
        self._setup_tray()

        worker.sig_state.connect(self._on_state)
        worker.sig_caption.connect(self._on_caption)
        worker.sig_partial.connect(self._on_partial)
        worker.sig_log.connect(self.console.append_log)
        worker.sig_annotate.connect(self.overlay.add_annotation)
        worker.sig_callout.connect(self.overlay.add_callout)
        worker.sig_lanes.connect(self._on_lanes_update)
        worker.sig_approval.connect(self._on_approval)
        worker.sig_clear_approval.connect(self._hide_approval)
        worker.sig_rms.connect(self._on_rms)
        worker.sig_ignored.connect(self._on_ignored)
        worker.sig_toggle_draw.connect(self.toggle_draw_mode)
        worker.sig_cancel_draw.connect(overlay.cancel_drawing)
        worker.sig_voiceprint_status.connect(self._on_vp_status)
        worker.sig_update_ready.connect(self._on_update_ready)
        worker.sig_client_control.connect(self._on_client_control)
        worker.sig_model_state.connect(self._on_model_state)
        worker.sig_continuous.connect(self.console.set_continuous_ui)
        if IS_LINUX:
            worker.sig_set_clipboard.connect(self._on_set_clipboard, QtCore.Qt.BlockingQueuedConnection)
            _lx.register_clipboard_setter(lambda s: worker.sig_set_clipboard.emit(s))
        overlay.sig_user_drew.connect(self._on_user_drew)

        self._position_top_center()
        subscribe_lang(self._on_lang_changed)
        self._apply_language()
        self._refresh_sub_info()
        self.console.append_log(tr("console.init_log", max=self.worker.max_lanes))
        self.console.set_lanes_ui(0, self.worker.max_lanes)
        self.console.set_model_ui(self.worker.active_model, self.worker.available_models)
        self.console.set_safety_ui(self.worker.safety_mode)
        if IS_MAC:
            self.console.command_box.textChanged.connect(lambda text: setattr(worker, "drafting", bool(text)))
            # Accessibility clients toggle a checkbox without "clicked". Follow the visible state instead.
            self.console.text_only.toggled.connect(self.set_mic_muted)
            self.console.guide.toggled.connect(lambda on: on != worker.annotate_only and self._toggle_annotate())
            self.console.strict.toggled.connect(
                lambda on: on != (worker.safety_mode == "strict") and self._toggle_safety())

    def set_mic_muted(self, muted: bool) -> None:
        m = bool(muted)
        self.worker.mic_muted = m
        self.console.set_mic_muted_ui(m)
        self.worker.enqueue({"type": "config", "mic_muted": m})
        if m:
            self._on_caption("🔇 纯文本模式（已闭麦）" if get_lang() == "zh" else "🔇 Text-only (Mic muted)")
            self.console.append_log("🔇 已闭麦，切换为纯文本控制模式（点击右下角 🔇 可重新开麦）。")
        else:
            self._on_caption(tr("head.listening"))
            self.console.append_log("🎤 已重新打开麦克风（语音+打字双模在线）。")

    def toggle_mic_mute(self) -> None:
        self.set_mic_muted(not self.worker.mic_muted)

    def set_voice_reply_enabled(self, enabled: bool, *, speak_ack: str = "") -> None:
        on = bool(enabled)
        self.worker.voice_reply_enabled = on
        if not on:
            self.worker.speaker.stop()
        self._tray_tts_act.setText(tr("tray.tts_on") if on else tr("tray.tts_off"))
        self.console.set_voice_reply_ui(on)
        self._refresh_sub_info()
        self.worker.enqueue({"type": "config", "voice_reply_enabled": on})
        self.console.append_log(
            "🔊 已开启 QwenDive 语音播报。" if on else "🔇 已切回默认静音模式（QwenDive 不说话，仅文字+动作）。"
        )
        if on and speak_ack:
            self.worker.maybe_speak(speak_ack)

    def toggle_continuous_mode(self) -> None:
        on = not self.worker.continuous_mode
        self.worker.continuous_mode = on
        self.console.set_continuous_ui(on)
        self.worker.enqueue({"type": "config", "continuous_mode": on})
        if on:
            if not self.worker.is_active:
                self.set_session_active(True)
            self.console.append_log(tr("console.cont_log_on"))
            self._on_caption(tr("console.cont_cap_on"))
        else:
            self.console.append_log(tr("console.cont_log_off"))
            self._on_caption(tr("console.cont_cap_off"))

    def _on_client_control(self, op: str) -> None:
        if op == "mute_mic":
            self.set_mic_muted(True)
        elif op == "unmute_mic":
            self.set_mic_muted(False)
        elif op == "tts_on":
            self.set_voice_reply_enabled(True, speak_ack="语音播报已打开，现在你可以听到我说话了。")
        elif op == "tts_off":
            self.set_voice_reply_enabled(False)
        elif op == "sleep":
            self.set_session_active(False)

    def _on_model_state(self, active_model: str, available_models: Any) -> None:
        avail = list(available_models) if isinstance(available_models, (list, tuple)) else None
        self.console.set_model_ui(active_model, avail)
        if hasattr(self, "_tray_model_act"):
            self._tray_model_act.setText(tr("tray.model", model=active_model))

    def _select_model(self, model_name: str) -> None:
        chosen = (model_name or "").strip()
        if not chosen:
            return
        self.worker.selected_model = chosen
        self.worker.active_model = chosen
        self.console.set_model_ui(chosen, self.worker.available_models)
        if hasattr(self, "_tray_model_act"):
            self._tray_model_act.setText(tr("tray.model", model=chosen))
        self.worker.enqueue({"type": "config", "model": chosen})
        try:
            save_env_file({"QWENDIVE_SELECTED_MODEL": chosen})
        except Exception:
            pass
        self.console.append_log(tr("log.model_changed", model=chosen))

    def _cycle_model(self) -> None:
        models = list(self.worker.available_models) or ["Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8", "SkyCUA-27B"]
        if len(models) <= 1:
            return
        try:
            idx = models.index(self.worker.active_model)
            nxt = models[(idx + 1) % len(models)]
        except ValueError:
            nxt = models[0]
        self._select_model(nxt)

    def _submit(self) -> None:
        self._submit_console_text(self.console.command_box.text().strip())

    def _submit_console_text(self, line: str) -> None:
        clean = (line or "").strip()
        if not clean:
            return
        self.console.command_box.clear()
        if not self.worker.is_active:
            self.set_session_active(True)
        self.console.append_log(f"⌨️ {clean}")
        is_self_ctrl = bool(re.search(
            r"闭麦|关麦|开麦|麦克风|纯文本|仅文字|休眠|待机|语音播报|语音回复|发出声音|静音回复|mute\s*mic|unmute\s*mic|text[- ]only|sleep|tts",
            clean, re.I,
        ))
        if IS_MAC:
            if not is_self_ctrl:
                self.console.hide()
            self.worker.submit_text(clean)
        elif not is_self_ctrl and self.console.isVisible() and not self.console.isMinimized():
            # Minimize console on Windows/Linux before dispatch so it never blocks target desktop
            # elements, never breaks cross-window gestures, and never pollutes self-verify frames!
            self.console.showMinimized()
            QtCore.QTimer.singleShot(140, lambda c=clean: self.worker.submit_text(c))
        else:
            self.worker.submit_text(clean)

    def _cycle_safety_mode(self) -> None:
        self.worker.safety_mode = "auto"

    def _toggle_safety(self) -> None:
        self.worker.safety_mode = "auto" if self.worker.safety_mode == "strict" else "strict"
        self.worker.enqueue({"type": "config", "safety_mode": self.worker.safety_mode})
        self.console.set_safety_ui(self.worker.safety_mode)

    def _refresh_sub_info(self):
        vp_str = self.worker.edge_asr.voiceprint.status_label
        tts_str = tr("console.tts_on") if self.worker.voice_reply_enabled else tr("console.tts_off")
        mic_str = tr("console.mic_headset") if self.worker.duplex_always_listen else tr("console.mic_speaker")
        self.console.sub_info.setText(
            tr(
                "console.sub_info",
                active=self.worker.active_lanes_count,
                max=self.worker.max_lanes,
                tts=tts_str,
                mic=mic_str,
                vp=vp_str,
                mem=self.worker.memory.count(),
            )
        )

    def _on_lang_changed(self, lang: str) -> None:
        self._apply_language()
        if hasattr(self.worker.speaker, "set_language"):
            self.worker.speaker.set_language(lang)
        self.worker.enqueue({"type": "config", "language": lang})

    def _apply_language(self) -> None:
        hk = "⌥D" if IS_MAC else "Alt+D"
        self.console.apply_language()
        self.update_banner.apply_language()
        self.btn_approve_ok.setText(tr("approval.btn_ok"))
        self.btn_approve_cancel.setText(tr("approval.btn_cancel"))
        if self.orb.state == "listening" and self.status_lbl.text() in ("聆听中", "Listening"):
            self.status_lbl.setText(tr("head.listening"))
            self.pill.adjustSize()
        if self._pending_update_ver:
            self.update_bar_lbl.setText(tr("upd.ready_ver", ver=self._pending_update_ver))
            self._tray_update_act.setText(tr("upd.tray_act", ver=self._pending_update_ver))
        else:
            self.update_bar_lbl.setText(tr("upd.ready_short"))
        self.btn_head_update.setText(tr("upd.btn_launching") if self._applying_update else tr("upd.btn_head"))
        self.tray.setToolTip(tr("tray.tip_active") if self.worker.is_active else tr("tray.tip_standby"))
        self._tray_wake_act.setText(tr("tray.sleep") if self.worker.is_active else tr("tray.wake"))
        self._tray_draw_act.setText(tr("tray.draw", hk=hk))
        self._tray_recenter_act.setText(tr("tray.recenter"))
        self._tray_console_act.setText(tr("tray.console"))
        if IS_WIN:
            self._capture_action.setText(tr("tray.capture_ui"))
        self._tray_settings_act.setText(tr("tray.settings"))
        self._tray_feedback_act.setText(tr("tray.feedback"))
        self._tray_tts_act.setText(tr("tray.tts_on") if self.worker.voice_reply_enabled else tr("tray.tts_off"))
        self._tray_duplex_act.setText(tr("tray.duplex_on") if self.worker.duplex_always_listen else tr("tray.duplex_off"))
        self._tray_lanes_act.setText(tr("tray.lanes", n=self.worker.max_lanes))
        self._tray_model_act.setText(tr("tray.model", model=self.worker.active_model))
        lkey = {"smart": "tray.listen_smart", "wake": "tray.listen_wake", "always": "tray.listen_always"}.get(
            self.worker.listen_mode, "tray.listen_smart"
        )
        self._tray_listen_act.setText(tr(lkey))
        self._tray_vp_act.setText(tr("tray.vp", status=self.worker.edge_asr.voiceprint.status_label))
        self._tray_vp_reset_act.setText(tr("tray.vp_reset"))
        self._sync_dev_intro_labels()
        self._tray_quit_act.setText(tr("tray.quit"))
        self._refresh_sub_info()

    def _dialog_parent(self) -> QtWidgets.QWidget | None:
        """Return a safe visible top-level parent for modal prompts; never parent to the hidden Tool/NOACTIVATE orb."""
        console = getattr(self, "console", None)
        if isinstance(console, QtWidgets.QWidget) and console.isVisible() and not console.isMinimized():
            return console
        return None

    def _toggle_capture_ui(self, enabled: bool):
        parent = self._dialog_parent() if isinstance(self, QtWidgets.QWidget) else None
        if enabled and QtWidgets.QMessageBox.question(
            parent, tr("tray.capture_ui"), tr("tray.capture_warning"),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        ) != QtWidgets.QMessageBox.Yes:
            with QtCore.QSignalBlocker(self._capture_action):
                self._capture_action.setChecked(False)
            return
        settings = QtCore.QSettings("QwenDive", "Desktop")
        settings.setValue("capture/showUi", enabled)
        settings.sync()
        for window in (self, self.overlay, self.console, self.update_banner):
            exclude_hwnd_from_capture(int(window.winId()))
        for attr in ("_settings_dialog", "_feedback_dialog"):
            dlg = getattr(self, attr, None)
            if isinstance(dlg, QtWidgets.QWidget):
                try:
                    exclude_hwnd_from_capture(int(dlg.winId()))
                except RuntimeError:
                    pass

    def _setup_tray(self):
        self.tray = QtWidgets.QSystemTrayIcon(self._icon_standby, self)
        self.tray.setToolTip(tr("tray.tip_standby"))
        tmenu = QtWidgets.QMenu()
        tmenu.setStyleSheet(
            f"QMenu {{ background: #18181A; color: #ECECEC; border: 1px solid #2E2E33; border-radius: 10px; padding: 5px; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; }}"
            "QMenu::item { padding: 6px 14px; border-radius: 6px; }"
            "QMenu::item:selected { background: #26262B; }"
            "QMenu::separator { height: 1px; background: #2A2A2F; margin: 4px 8px; }"
        )
        self._tray_update_act = tmenu.addAction(tr("upd.btn_now"))
        self._tray_update_act.setVisible(False)
        self._tray_update_act.triggered.connect(self._apply_pending_update)
        self._tray_wake_act = tmenu.addAction(tr("tray.wake"))
        self._tray_wake_act.triggered.connect(self.toggle_session)
        self._tray_draw_act = tmenu.addAction(tr("tray.draw", hk="⌥D" if IS_MAC else "Alt+D"))
        self._tray_draw_act.triggered.connect(self.toggle_draw_mode)
        self._tray_recenter_act = tmenu.addAction(tr("tray.recenter"))
        self._tray_recenter_act.triggered.connect(self.recenter_top)
        self._tray_console_act = tmenu.addAction(tr("tray.console"))
        self._tray_console_act.triggered.connect(self._show_console)
        if IS_WIN:
            self._capture_action = QtWidgets.QAction(tr("tray.capture_ui"), self)
            self._capture_action.setCheckable(True)
            self._capture_action.setChecked(_capture_ui_enabled())
            self._capture_action.toggled.connect(self._toggle_capture_ui)
            tmenu.addAction(self._capture_action)
        self._tray_settings_act = tmenu.addAction(tr("tray.settings"))
        self._tray_settings_act.triggered.connect(lambda _=False: QtCore.QTimer.singleShot(0, self._show_settings))
        self._tray_feedback_act = tmenu.addAction(tr("tray.feedback"))
        self._tray_feedback_act.triggered.connect(lambda _=False: QtCore.QTimer.singleShot(0, self._show_feedback))
        tmenu.addSeparator()
        self._tray_tts_act = tmenu.addAction(tr("tray.tts_off"))
        self._tray_tts_act.triggered.connect(self._toggle_voice_reply)
        self._tray_duplex_act = tmenu.addAction(
            tr("tray.duplex_on") if self.worker.duplex_always_listen else tr("tray.duplex_off")
        )
        self._tray_duplex_act.triggered.connect(self._toggle_duplex_mic)
        self._tray_lanes_act = tmenu.addAction(tr("tray.lanes", n=self.worker.max_lanes))
        self._tray_lanes_act.triggered.connect(self._cycle_max_lanes)
        self._tray_model_act = tmenu.addAction(tr("tray.model", model=self.worker.active_model))
        self._tray_model_act.triggered.connect(self._cycle_model)
        self._tray_listen_act = tmenu.addAction(tr("tray.listen_smart"))
        self._tray_listen_act.triggered.connect(self._cycle_listen_mode)
        self._tray_vp_act = tmenu.addAction(tr("tray.vp", status=self.worker.edge_asr.voiceprint.status_label))
        self._tray_vp_act.triggered.connect(self.worker.toggle_adaptive_voiceprint)
        self._tray_vp_reset_act = tmenu.addAction(tr("tray.vp_reset"))
        self._tray_vp_reset_act.triggered.connect(self.worker.reset_adaptive_voiceprint)
        self._tray_intro_act = tmenu.addAction(
            tr("tray.intro_on") if self.worker.show_screen_intro else tr("tray.intro_off")
        )
        self._tray_intro_act.triggered.connect(self._toggle_screen_intro)
        tmenu.addSeparator()
        self._tray_quit_act = tmenu.addAction(tr("tray.quit"))
        self._tray_quit_act.triggered.connect(self.quit_app)
        self.tray.setContextMenu(tmenu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _toggle_voice_reply(self):
        self.set_voice_reply_enabled(not self.worker.voice_reply_enabled)

    def _toggle_duplex_mic(self):
        self.worker.duplex_always_listen = not self.worker.duplex_always_listen
        self._tray_duplex_act.setText(tr("tray.duplex_on") if self.worker.duplex_always_listen else tr("tray.duplex_off"))
        self._refresh_sub_info()
        self.console.append_log(tr("log.duplex_on") if self.worker.duplex_always_listen else tr("log.duplex_off"))

    def _cycle_max_lanes(self):
        order = (8, 6, 4, 2)
        cur = self.worker.max_lanes
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else 8
        self.worker.max_lanes = nxt
        self.worker.enqueue({"type": "config", "max_lanes": nxt})
        self._tray_lanes_act.setText(tr("tray.lanes", n=nxt))
        self._refresh_sub_info()
        self.console.append_log(tr("log.lanes_changed", n=nxt))
        if self.worker.is_active:
            self._on_caption(tr("head.lanes_cap", n=nxt))

    def _on_lanes_update(self, active_count: int, max_lanes: int, lanes: list):
        self.worker.active_lanes_count = active_count
        self.worker.max_lanes = max_lanes
        self._tray_lanes_act.setText(tr("tray.lanes", n=max_lanes))
        self.console.set_lanes_ui(active_count, max_lanes)
        self._refresh_sub_info()

    def set_session_active(self, active: bool):
        if active:
            self.worker.set_active(True)
            self.overlay.set_state("listening")
            self.overlay.show()
            self.recenter_top()
            self.tray.setIcon(self._icon_active)
            self.tray.setToolTip(tr("tray.tip_active"))
            self._tray_wake_act.setText(tr("tray.sleep"))
            self.console.set_active_ui(True)
            self.console.append_log(tr("log.woke"))
        else:
            self.overlay.set_draw_mode(False)
            self.worker.set_active(False)
            self.overlay.clear_annotations()
            self.overlay.hide()
            self.hide()
            self.tray.setIcon(self._icon_standby)
            self.tray.setToolTip(tr("tray.tip_standby"))
            self._tray_wake_act.setText(tr("tray.wake"))
            self.console.set_active_ui(False)
            self.console.append_log(tr("log.slept"))

    def toggle_session(self):
        self.set_session_active(not self.worker.is_active)

    def toggle_draw_mode(self):
        if not self.worker.is_active:
            self.set_session_active(True)
        new_m = not self.overlay.draw_mode
        self.overlay.set_draw_mode(new_m)
        if new_m:
            if IS_MAC:
                self.console.hide()  # It may cover the target.
            self._on_caption("✏️ 拖动鼠标红笔圈选 (松开即完成)")
            self.console.append_log("✏️ 已开启双向红笔圈选模式（按住左键圈出目标，右键或 Esc 退出）")
        else:
            self._on_caption("聆听中")

    def _on_user_drew(self, n_strokes: int):
        if n_strokes > 0:
            self._on_caption(f"✏️ 已圈选({n_strokes}笔) · 请直接说话")

    def _on_vp_status(self, ok: bool, msg: str):
        self._tray_vp_act.setText(tr("tray.vp", status=msg))
        self._refresh_sub_info()

    def _on_set_clipboard(self, text: str):
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(text)

    def _on_tray_activated(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.Trigger:
            self.toggle_session()
        elif reason == QtWidgets.QSystemTrayIcon.DoubleClick:
            self._show_console()

    def _show_settings(self):
        existing = self._settings_dialog
        if existing is not None:
            try:
                existing.showNormal()
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                self._settings_dialog = None

        # Open as an independent non-modal top-level window (never parented to the hidden
        # Qt.Tool/WS_EX_NOACTIVATE floating orb and never freezing the Console via exec_()).
        dialog = SettingsDialog(on_saved=self._on_settings_saved, parent=None)
        dialog.setWindowModality(QtCore.Qt.NonModal)
        dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        dialog._fit_to_screen(anchor=self._dialog_parent())

        def _on_closed(*_args, dlg=dialog):
            if self._settings_dialog is dlg:
                self._settings_dialog = None
            try:
                dlg.deleteLater()
            except RuntimeError:
                pass

        dialog.finished.connect(_on_closed)
        dialog.destroyed.connect(lambda *_args, dlg=dialog: setattr(self, "_settings_dialog", None) if self._settings_dialog is dlg else None)
        self._settings_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_settings_saved(self, vals: dict[str, str], changed: set[str]):
        if not changed:
            return
        new_server = vals.get("QWENDIVE_SERVER", "").strip()
        new_token = vals.get("QWENDIVE_TOKEN", "").strip()
        conn_changed = False
        if new_server and new_server != self.worker.server_wss:
            self.worker.server_wss = new_server
            conn_changed = True
        if new_token and new_token != self.worker.token:
            self.worker.token = new_token
            conn_changed = True
        if "QWENDIVE_MAX_LANES" in changed:
            try:
                lanes = max(1, min(8, int(vals["QWENDIVE_MAX_LANES"])))
                self.worker.max_lanes = lanes
                self.worker.enqueue({"type": "config", "max_lanes": lanes})
                self._tray_lanes_act.setText(tr("tray.lanes", n=lanes))
                self._refresh_sub_info()
            except ValueError:
                pass
        if changed & {"QWENDIVE_DEV_MODE", "QWENDIVE_DEV_CAPTURE_MEDIA", "QWENDIVE_SHOW_SCREEN_INTRO"}:
            self.worker.dev_mode = True
            self.worker.dev_capture_media = dev_capture_media_enabled(vals.get("QWENDIVE_DEV_CAPTURE_MEDIA", "0"))
            self.worker.show_screen_intro = vals.get("QWENDIVE_SHOW_SCREEN_INTRO", "0") == "1"
            self._sync_dev_intro_labels()
            self.worker.enqueue(
                {
                    "type": "config",
                    "show_screen_intro": self.worker.show_screen_intro,
                    "dev_mode": True,
                    "dev_capture_media": self.worker.dev_capture_media,
                }
            )
        if "QWENDIVE_AUTO_UPDATE" in changed:
            self.worker.updater.enabled = vals.get("QWENDIVE_AUTO_UPDATE", "1") != "0"
        if "QWENDIVE_COALESCE_MS" in changed:
            self.worker.coalesce_window_ms = resolve_coalesce_ms(vals.get("QWENDIVE_COALESCE_MS", "850"))
            self.console.append_log(f"⚙️ Clause coalescing window updated: {self.worker.coalesce_window_ms} ms.")
        if changed & {
            "QWENDIVE_ASR_BACKEND",
            "QWENDIVE_ASR_CLOUD_URL",
            "QWENDIVE_ASR_CLOUD_MODEL",
            "QWENDIVE_ASR_API_KEY",
            "QWENDIVE_API_KEY",
            "QWENDIVE_WHISPER_MODEL",
        }:
            req_asr = vals.get("QWENDIVE_ASR_BACKEND", "sherpa")
            self.console.append_log(f"🎙️ Reloading ASR engine ({req_asr}) in background…")

            def _reload_asr_bg():
                try:
                    eng_name, ok, detail = self.worker.edge_asr.reload_backend(req_asr)
                    self.worker.sig_log.emit(
                        f"🎙️ ASR engine active: {detail}" if ok else f"⚠️ ASR engine '{req_asr}' unavailable; active: {eng_name}"
                    )
                except Exception as exc:
                    self.worker.sig_log.emit(f"⚠️ ASR reload failed: {exc}")

            threading.Thread(target=_reload_asr_bg, daemon=True).start()
        if conn_changed and self.worker.is_active:
            self.console.append_log("⚙️ 检测到网关地址/密钥变更，正在自动重连新配置…")
            self.worker.set_active(False)
            QtCore.QTimer.singleShot(250, lambda: self.worker.set_active(True))
        if changed & GATEWAY_ONLY_KEYS:
            self.console.append_log("⚙️ 配置已写入 .env（修改了网关/模型参数，若网关正在运行请重启网关使其加载新配置）。")
        else:
            self.console.append_log("⚙️ 配置已写入 .env 并已热更新到当前客户端。")

    def _show_feedback(self):
        existing = self._feedback_dialog
        if existing is not None:
            try:
                existing.showNormal()
                existing.show()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                self._feedback_dialog = None

        dialog = FeedbackDialog(self.worker.feedback, parent=None)
        dialog.setWindowModality(QtCore.Qt.NonModal)
        dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

        def _on_closed(*_args, dlg=dialog):
            if self._feedback_dialog is dlg:
                self._feedback_dialog = None
            try:
                dlg.deleteLater()
            except RuntimeError:
                pass

        dialog.finished.connect(_on_closed)
        dialog.destroyed.connect(lambda *_args, dlg=dialog: setattr(self, "_feedback_dialog", None) if self._feedback_dialog is dlg else None)
        self._feedback_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _show_console(self):
        self.console.showNormal()
        self.console.show()
        self.console.raise_()
        self.console.activateWindow()

    def _cycle_listen_mode(self):
        order = ("smart", "wake", "always")
        self.worker.listen_mode = order[(order.index(self.worker.listen_mode) + 1) % len(order)]
        self.worker.enqueue({"type": "config", "listen_mode": self.worker.listen_mode})
        mode_lbl = tr(f"tray.listen_{self.worker.listen_mode}")
        self._tray_listen_act.setText(mode_lbl)
        self.console.append_log(f"切换模式 -> {mode_lbl}")
        if self.worker.is_active:
            self._on_caption({"smart": "智能辨别模式", "wake": "唤醒词模式", "always": "自由全听模式"}[self.worker.listen_mode])

    def _on_ignored(self, text: str, reason: str):
        self.orb.state = "listening"
        self.overlay.set_state("listening")
        self.console.append_log(f"[已忽略 · {reason}] {text}")
        self.status_lbl.setText(f"已忽略({reason[:9]})")
        self.pill.adjustSize()
        QtCore.QTimer.singleShot(1100, self._restore_listening_label)

    def _restore_listening_label(self):
        if self.worker.is_active and self.orb.state == "listening" and self.status_lbl.text().startswith("已忽略"):
            self.status_lbl.setText("聆听中")
            self.pill.adjustSize()

    def _toggle_annotate(self):
        self.worker.trigger_stop()  # An action already waiting or running must not continue in point-only mode.
        self.worker.annotate_only = not self.worker.annotate_only
        self.worker.enqueue({"type": "config", "annotate_only": self.worker.annotate_only})
        self.console.set_annotate_ui(self.worker.annotate_only)

    def _sync_dev_intro_labels(self):
        self._tray_intro_act.setText(tr("tray.intro_on") if self.worker.show_screen_intro else tr("tray.intro_off"))

    def _toggle_screen_intro(self):
        self.worker.show_screen_intro = not self.worker.show_screen_intro
        self._sync_dev_intro_labels()
        self.worker.enqueue({"type": "config", "show_screen_intro": self.worker.show_screen_intro})
        try:
            save_env_file({"QWENDIVE_SHOW_SCREEN_INTRO": "1" if self.worker.show_screen_intro else "0"})
        except Exception:
            pass
        self.console.append_log(
            "💬 已开启主动画面介绍弹窗。" if self.worker.show_screen_intro else "💬 已关闭主动画面介绍弹窗（仅明确要求讲解/介绍界面时弹出）。"
        )

    def _on_update_ready(self, version: str, notes: str, local_path: str):
        self._pending_update_ver = version
        self._pending_update_path = local_path
        self._applying_update = False
        self._tray_update_act.setText(tr("upd.tray_act", ver=version))
        self._tray_update_act.setEnabled(True)
        self._tray_update_act.setVisible(True)
        self.update_bar_lbl.setText(tr("upd.ready_ver", ver=version))
        self.btn_head_update.setEnabled(True)
        self.btn_head_update.setText(tr("upd.btn_head"))
        self.update_bar.show()
        self._sync_height_only()
        self.console.set_update_badge(version)
        self.update_banner.show_version(version)
        try:
            self.tray.showMessage(
                f"QwenDive v{version}" if get_lang() == "en" else f"QwenDive 发现新版本 v{version}",
                "Update downloaded in background. Click 'Update Now' to install."
                if get_lang() == "en"
                else "新版本安装包已在后台自动下载完成，点击右下角「立即更新」按钮即可一键升级！",
                QtWidgets.QSystemTrayIcon.Information,
                5000,
            )
        except Exception:
            pass

    def _apply_pending_update(self):
        if not self._pending_update_path or self._applying_update:
            return
        self._applying_update = True
        # Instant non-blocking visual feedback (<5ms); spawn installer in background thread so
        # Windows Defender / SmartScreen scanning the 350 MB Setup EXE NEVER freezes the Qt UI!
        self.update_banner.set_launching(True)
        self.btn_head_update.setEnabled(False)
        self.btn_head_update.setText(tr("upd.btn_launching"))
        self._tray_update_act.setEnabled(False)
        self.console.append_log(f"[AutoUpdate] {tr('upd.launching_log')}")
        QtWidgets.QApplication.processEvents()

        target = Path(self._pending_update_path)

        def _launch_bg() -> None:
            try:
                ok, msg = apply_downloaded_update(target)
            except Exception as exc:
                ok, msg = False, f"启动更新失败：{exc}"
            self.sig_update_launched.emit(bool(ok), str(msg))

        threading.Thread(target=_launch_bg, daemon=True, name="qwendive-launch-update").start()

    def _on_update_launched(self, ok: bool, msg: str):
        self.console.append_log(f"[AutoUpdate] {msg}")
        if ok:
            # Release UI & file locks immediately without blocking main thread on audio/WS teardown
            for w in (self._settings_dialog, self._feedback_dialog, self.update_banner, self.update_bar, self.console, self.overlay, self):
                if w is not None:
                    try:
                        w.hide()
                    except Exception:
                        pass
            try:
                self.tray.hide()
            except Exception:
                pass
            threading.Thread(target=self.worker.shutdown, daemon=True, name="qwendive-fast-shutdown").start()
            QtCore.QTimer.singleShot(80, QtWidgets.QApplication.quit)
            # Hard fallback so no lingering background thread holds DLL locks while Inno Setup upgrades
            threading.Timer(0.65, lambda: os._exit(0)).start()
        else:
            self._applying_update = False
            self.update_banner.set_launching(False)
            self.btn_head_update.setEnabled(True)
            self.btn_head_update.setText(tr("upd.btn_head"))
            self._tray_update_act.setEnabled(True)
            self._on_caption(msg[:22])

    def quit_app(self):
        for dlg in (self._settings_dialog, self._feedback_dialog):
            if dlg is not None:
                try:
                    dlg.close()
                except Exception:
                    pass
        try:
            self.update_banner.hide()
        except Exception:
            pass
        self.worker.shutdown()
        try:
            self.tray.hide()
        except Exception:
            pass
        QtWidgets.QApplication.quit()

    def showEvent(self, ev):
        super().showEvent(ev)
        hwnd = int(self.winId())
        exclude_hwnd_from_capture(hwnd)
        _register_head_unit_hwnd(hwnd)

    def _position_top_center(self):
        self.adjustSize()
        geo = QtWidgets.QApplication.primaryScreen().availableGeometry()
        if IS_LINUX:
            x = geo.right() - self.FIXED_WIDTH - 14
            y = geo.bottom() - max(118, self.sizeHint().height()) - 14
        else:
            x = geo.x() + (geo.width() - self.FIXED_WIDTH) // 2
            y = geo.y() + 8
        self.move(x, y)

    def recenter_top(self):
        self._position_top_center()
        if self.worker.is_active:
            self.show()
            self.raise_()

    def _sync_height_only(self):
        self.layout().activate()
        self.setFixedHeight(max(112, self.sizeHint().height()))

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self._drag_pos = ev.globalPos() - self.frameGeometry().topLeft()
        elif ev.button() == QtCore.Qt.RightButton:
            self._show_context_menu(ev.globalPos())

    def mouseMoveEvent(self, ev):
        if self._drag_pos is not None and (ev.buttons() & QtCore.Qt.LeftButton):
            target = ev.globalPos() - self._drag_pos
            geo = QtWidgets.QApplication.primaryScreen().availableGeometry()
            cx = max(geo.left() - self.FIXED_WIDTH // 2 + 40, min(geo.right() - self.FIXED_WIDTH // 2 - 40, target.x()))
            cy = max(geo.top(), min(geo.bottom() - 80, target.y()))
            self.move(cx, cy)

    def mouseReleaseEvent(self, _ev):
        self._drag_pos = None

    def _show_context_menu(self, gpos: QtCore.QPoint):
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background: #18181A; color: #ECECEC; border: 1px solid #2E2E33; border-radius: 10px; padding: 5px; font-family: '{UI_FONT_FAMILY}'; font-size: {FONT_UI}px; }}"
            "QMenu::item { padding: 6px 14px; border-radius: 6px; }"
            "QMenu::item:selected { background: #26262B; }"
            "QMenu::separator { height: 1px; background: #2A2A2F; margin: 4px 8px; }"
        )
        act_update = None
        if self._pending_update_ver and self._pending_update_path:
            act_update = menu.addAction(tr("ctx.update", ver=self._pending_update_ver))
            menu.addSeparator()
        act_sleep = menu.addAction(tr("tray.sleep"))
        act_draw = menu.addAction(tr("tray.draw", hk="⌥D" if IS_MAC else "Alt+D"))
        act_center = menu.addAction(tr("tray.recenter"))
        act_console = menu.addAction(tr("tray.console"))
        if IS_WIN:
            menu.addAction(self._capture_action)
        act_settings = menu.addAction(tr("tray.settings"))
        act_feedback = menu.addAction(tr("tray.feedback"))
        menu.addSeparator()
        act_tts = menu.addAction(tr("ctx.tts_on") if self.worker.voice_reply_enabled else tr("ctx.tts_off"))
        act_duplex = menu.addAction(tr("ctx.duplex_on") if self.worker.duplex_always_listen else tr("ctx.duplex_off"))
        act_lanes = menu.addAction(tr("ctx.lanes", n=self.worker.max_lanes))
        act_model = menu.addAction(tr("tray.model", model=self.worker.active_model))
        act_listen = menu.addAction(tr(f"ctx.listen_{self.worker.listen_mode}"))
        act_vp = menu.addAction(tr("ctx.vp", status=self.worker.edge_asr.voiceprint.status_label))
        act_intro = menu.addAction(tr("ctx.intro_on") if self.worker.show_screen_intro else tr("ctx.intro_off"))
        menu.addSeparator()
        act_quit = menu.addAction(tr("tray.quit"))

        chosen = menu.exec_(gpos)
        if act_update is not None and chosen == act_update:
            self._apply_pending_update()
        elif chosen == act_sleep:
            self.set_session_active(False)
        elif chosen == act_draw:
            self.toggle_draw_mode()
        elif chosen == act_center:
            self.recenter_top()
        elif chosen == act_console:
            self._show_console()
        elif chosen == act_settings:
            QtCore.QTimer.singleShot(0, self._show_settings)
        elif chosen == act_feedback:
            QtCore.QTimer.singleShot(0, self._show_feedback)
        elif chosen == act_tts:
            self._toggle_voice_reply()
        elif chosen == act_duplex:
            self._toggle_duplex_mic()
        elif chosen == act_lanes:
            self._cycle_max_lanes()
        elif chosen == act_model:
            self._cycle_model()
        elif chosen == act_listen:
            self._cycle_listen_mode()
        elif chosen == act_vp:
            self.worker.toggle_adaptive_voiceprint()
        elif chosen == act_intro:
            self._toggle_screen_intro()
        elif chosen == act_quit:
            self.quit_app()

    def relaunch_as_admin(self):
        """Relaunch QwenDive elevated via official Windows UAC prompt so UIPI allows controlling admin apps."""
        def _do_launch():
            try:
                exe, cmd_parts, workdir = build_admin_relaunch_command(
                    script_path=Path(__file__).resolve(),
                    py_executable=sys.executable,
                    server_wss=self.worker.server_wss,
                    token=self.worker.token,
                    models_dir=os.environ.get("QWENDIVE_MODELS_DIR", ""),
                    max_lanes=self.worker.max_lanes,
                    wake=True,
                )
                params = subprocess.list2cmdline(cmd_parts)
                _append_client_log(f"UAC relaunch requested: exe={exe} workdir={workdir}")
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, workdir, 1)
                _append_client_log(f"UAC ShellExecuteW rc={rc}")
                if rc > 32:
                    self.quit_app()
                else:
                    self.console.append_log("⚠️ 已取消管理员权限提权（普通权限无法点击管理员运行的窗口）。")
            except Exception as e:
                _append_client_log(f"UAC relaunch exception: {e}")
                self.console.append_log(f"⚠️ 提权重启失败：{e}")

        # Let the context/tray menu finish closing before showing Windows UAC secure desktop
        QtCore.QTimer.singleShot(60, _do_launch)

    def _on_stop_clicked(self):
        self.overlay.clear_annotations()
        if self.worker.active_lanes_count or self.orb.state in ("acting", "speaking", "user_speaking"):
            self.worker.trigger_stop()
        else:
            self.set_session_active(False)

    def _on_state(self, st: str, cap: str):
        self.orb.state = st
        self.overlay.set_state(st)
        if cap:
            self._on_caption(cap)
        else:
            self.console.set_live_caption(st)

    def _on_partial(self, cap: str):
        """Update ONLY floating pill quietly during live partial speech — ZERO console log spam!"""
        full = cap.strip()
        short = full if len(full) <= 22 else (full[:21] + "…")
        self.status_lbl.setText(short)
        self.pill.adjustSize()
        self.console.set_live_caption(full)

    def _on_caption(self, cap: str):
        full = cap.strip()
        short = full if len(full) <= 22 else (full[:21] + "…")
        self.status_lbl.setText(short)
        self.status_lbl.setToolTip(full)
        self.pill.adjustSize()
        self.console.set_live_caption(full)
        self.console.append_log(full)

    def _on_rms(self, r: float):
        self.orb.rms = r
        self.overlay.set_rms(r)

    def _on_approval(self, summary: str):
        # Secondary confirmation gate for financial / wallet / money / destructive actions.
        # User can either click Confirm/Cancel here OR answer by voice ("confirm"/"确认" or "cancel"/"取消").
        full = (summary or "").strip()
        shown = full if len(full) <= 700 else f"{full[:550]} … {full[-150:]}"  # Full text: tooltip and log.
        self.approval_bar_lbl.setText(f"{tr('approval.prefix')}{shown}")
        self.approval_bar_lbl.setToolTip(f"<qt>{html.escape(full)}</qt>")
        self.approval_bar.show()
        self.adjustSize()
        self.console.append_log(f"⚠️ {tr('approval.prefix')}{summary}")

    def _hide_approval(self):
        if self.approval_bar.isVisible():
            self.approval_bar.hide()
            self.adjustSize()

    def _decide(self, ok: bool):
        self._hide_approval()
        if IS_MAC and ok:
            try:
                mac.native("dismiss")  # Give focus back to the target window before input is sent.
            except (OSError, RuntimeError):
                pass  # The executor's focus guard still refuses input to the wrong window.
        self.worker.enqueue({"type": "approval_decision", "approved": ok})


def client_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="QwenDive (千跃) — Full-Duplex Edge-Speech + Qwen4 Desktop Co-Pilot")
    ap.add_argument(
        "--server",
        default=os.environ.get("QWENDIVE_SERVER", "wss://127.0.0.1:8151/ws/skydive-native"),
        help="Gateway WebSocket URL (or set QWENDIVE_SERVER in .env)",
    )
    ap.add_argument(
        "--token",
        default=os.environ.get("QWENDIVE_TOKEN", "qwendive-dev-token"),
        help="Shared gateway auth token (or set QWENDIVE_TOKEN in .env)",
    )
    ap.add_argument("--wake", action="store_true", help="Wake immediately instead of starting in tray standby")
    ap.add_argument("--display", default="", help="Optional X11 DISPLAY override on Linux (e.g. :1 or :2 for Xephyr sandbox)")
    ap.add_argument("--models-dir", default="", help="Override local edge ONNX models directory (preserved across UAC)")
    ap.add_argument("--max-lanes", type=int, default=0, help="Override max concurrent full-duplex lanes")
    ap.add_argument("--admin", action="store_true", help="Request Windows UAC elevation if not already Administrator")
    return ap


def main() -> None:
    args = client_parser().parse_args()

    if args.display and IS_LINUX:
        os.environ["DISPLAY"] = args.display
    if args.models_dir:
        os.environ["QWENDIVE_MODELS_DIR"] = args.models_dir
    if args.max_lanes > 0:
        os.environ["QWENDIVE_MAX_LANES"] = str(args.max_lanes)
    if args.admin and IS_WIN and not is_client_admin():
        exe, cmd_parts, workdir = build_admin_relaunch_command(
            script_path=Path(__file__).resolve(),
            py_executable=sys.executable,
            server_wss=args.server,
            token=args.token,
            models_dir=os.environ.get("QWENDIVE_MODELS_DIR", ""),
            max_lanes=int(os.environ.get("QWENDIVE_MAX_LANES", "8") or "8"),
            wake=bool(args.wake),
        )
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, subprocess.list2cmdline(cmd_parts), workdir, 1
        )
        if rc > 32:
            sys.exit(0)
    _append_client_log(
        f"QwenDive v{APP_VERSION} starting: is_admin={is_client_admin()} exe={sys.executable} cwd={Path.cwd()}"
    )

    if hasattr(QtCore.Qt, "HighDpiScaleFactorRoundingPolicy"):
        QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    apply_app_font(app)
    app.setWindowIcon(make_qwendive_tray_icon(active=False))
    app.setQuitOnLastWindowClosed(False)

    # First-run beta invite onboarding (shared portable ZIP shipped with placeholder token)
    if needs_invite_onboarding(args.server, args.token):
        ob = BetaInviteDialog(args.server)
        if ob.exec_() != QtWidgets.QDialog.Accepted or not ob.activated_token:
            sys.exit(0)
        args.server = ob.activated_server or args.server
        args.token = ob.activated_token
        ob.deleteLater()

    overlay = QwenDiveOverlay()
    worker = QwenDiveWorker(args.server, args.token, overlay)
    head = QwenDiveHeadUnit(worker, overlay)
    app.aboutToQuit.connect(worker.shutdown)
    app.aboutToQuit.connect(WIN_OCR.close)
    # Pre-warm native Windows WinRT OCR worker quietly in background so first `click_text` is fast
    if IS_WIN:
        threading.Thread(target=WIN_OCR._ensure_started, daemon=True).start()

    worker.start()
    if args.wake:
        head.set_session_active(True)
    else:
        overlay.hide()
        head.hide()
        # Show Background Console on launch so users double-clicking the desktop icon immediately see QwenDive!
        head._show_console()
        tray_msg = (
            "首次使用请点击窗口下方「⚙️ 配置」填入百炼 API Key 或服务器地址，无需手动改 .env。"
            if "your_server_host" in args.server.lower()
            else "已打开后台控制台（默认关麦关屏，关闭窗口将最小化回右下角托盘）。点击「🎙️ 唤醒 QwenDive」即可开始语音操控。"
        )
        head.tray.showMessage(
            "QwenDive (千跃) 已就绪",
            tray_msg,
            QtWidgets.QSystemTrayIcon.Information,
            4000,
        )
    sys.exit(app.exec_())


def _reexec_as_module_if_direct_macos_script(module_name: str = "client.qwendive_app") -> bool:
    """Prevent macOS 15+ Cocoa `_doOpenFile` -> PyQt5 `std::bad_alloc` SIGABRT on direct script launch (Issue #16)."""
    if sys.platform != "darwin" or __spec__ is not None or os.environ.get("QWENDIVE_MACOS_REEXEC") == "1":
        return False
    root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["QWENDIVE_MACOS_REEXEC"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(root), env.get("PYTHONPATH", "")) if p)
    os.execvpe(sys.executable, [sys.executable, "-m", module_name, *sys.argv[1:]], env)
    return True


if __name__ == "__main__":
    _reexec_as_module_if_direct_macos_script("client.qwendive_app")
    main()
