"""Unified OpenAI-Codex-inspired Typography & Dark-Graphite Design Tokens for QwenDive Desktop.

Single source of truth imported by Main Console, Floating Head-Unit, Settings Center,
Beta Onboarding, Feedback Dialog, and Overlay Annotations so every window shares the
exact same font family and strict integer 4-tier font-size hierarchy (Qt5 QSS ignores
fractional px font sizes!).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as _wt
import sys
from typing import Any

from PyQt5 import QtCore, QtGui, QtWidgets

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
WDA_EXCLUDEFROMCAPTURE = 0x00000011

# Keep strong references to detached background QThreads until they naturally finish so
# closing a dialog never stalls the UI thread or triggers Qt's fatal "QThread destroyed while running".
_DETACHED_QTHREADS: set[QtCore.QThread] = set()

# Single primary sans-serif family with matched Latin + CJK glyphs on each OS (zero fallback jumps!)
UI_FONT_FAMILY: str = (
    "Microsoft YaHei UI"
    if IS_WIN
    else ("PingFang SC" if IS_MAC else "Noto Sans CJK SC")
)

# Strict 4-tier integer pixel scale (Qt5 QSS requires integer `px` values!)
FONT_TITLE: int = 15    # Dialog / panel titles
FONT_BODY: int = 13     # Chat prose, user bubbles, composer input, primary CTAs, pill caption
FONT_UI: int = 12       # Nav buttons, controls, labels, tabs, top-bar chips, menus
FONT_CAPTION: int = 11  # Section headers, timestamps, tool/log rows, subtitles, hints, version pill

# Shared Codex neutral matte-graphite palette
BG_CANVAS = "#141414"
BG_SURFACE = "#181818"
BG_CARD = "#1C1C1E"
BG_CONTROL = "#222225"
BG_CONTROL_HOVER = "#2C2C30"
BORDER_SUBTLE = "#262626"
BORDER_CONTROL = "#303036"
TEXT_PRIMARY = "#ECECEC"
TEXT_STRONG = "#F5F5F5"
TEXT_SECONDARY = "#9A9AA0"
TEXT_MUTED = "#7A7A82"
ACCENT_USER_BUBBLE = "#263B70"
ACCENT_AMBER = "#E59838"
ACCENT_GREEN = "#4ADE80"
ACCENT_RED = "#EF4444"


def apply_app_font(app: QtWidgets.QApplication) -> None:
    """Apply the unified UI font family cleanly to the entire QApplication."""
    font = QtGui.QFont(UI_FONT_FAMILY)
    font.setPixelSize(FONT_UI)
    app.setFont(font)


def capture_ui_enabled() -> bool:
    """Return True when the user opted into showing QwenDive windows in screenshots/recordings."""
    try:
        return bool(QtCore.QSettings("QwenDive", "Desktop").value("capture/showUi", False, type=bool))
    except Exception:
        return False


def apply_capture_exclusion(hwnd: int) -> None:
    """Apply Windows capture exclusion matching the user's `capture/showUi` preference."""
    if not IS_WIN or not hwnd:
        return
    try:
        affinity = 0 if capture_ui_enabled() else WDA_EXCLUDEFROMCAPTURE
        ctypes.windll.user32.SetWindowDisplayAffinity(_wt.HWND(int(hwnd)), _wt.DWORD(affinity))
    except Exception:
        pass


def apply_win11_dark_frame(hwnd: int, *, rounded: bool = True) -> None:
    """Enable seamless Win11 immersive dark caption bar & rounded corners (safe no-op elsewhere)."""
    if not IS_WIN or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        val_dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 20, ctypes.byref(val_dark), ctypes.sizeof(val_dark))
        cap_col = ctypes.c_int(0x00181818)  # #181818 in COLORREF (0x00BBGGRR)
        dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 35, ctypes.byref(cap_col), ctypes.sizeof(cap_col))
        if rounded:
            corner = ctypes.c_int(2)  # DWMWCP_ROUND
            dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(corner), ctypes.sizeof(corner))
    except Exception:
        pass


def detach_qthread(thread: QtCore.QThread | None, *signals: Any) -> None:
    """Detach an in-flight QThread from a closing dialog without blocking or aborting Qt."""
    if thread is None:
        return
    for sig in signals:
        try:
            sig.disconnect()
        except Exception:
            pass
    try:
        if not thread.isRunning():
            return
    except RuntimeError:
        return
    try:
        thread.setParent(None)
    except Exception:
        pass
    _DETACHED_QTHREADS.add(thread)

    def _reap(t: QtCore.QThread = thread) -> None:
        _DETACHED_QTHREADS.discard(t)
        try:
            t.deleteLater()
        except RuntimeError:
            pass

    try:
        thread.finished.connect(_reap)
    except Exception:
        _DETACHED_QTHREADS.discard(thread)
    try:
        if not thread.isRunning():
            _reap()
    except RuntimeError:
        _DETACHED_QTHREADS.discard(thread)
