"""Linux X11 desktop backend for QwenDive (screen geometry, ZPixmap capture, EWMH window control, XTEST input, TTS)."""
from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Any

from PIL import Image

try:
    from Xlib import X, XK, display, protocol
    from Xlib.ext import xtest
except ImportError:
    X = XK = display = protocol = xtest = None  # type: ignore[assignment]

_X_LOCK = threading.RLock()
_DSP: Any = None
_TS_WIN: Any = None
_CLIPBOARD_SETTER: Any = None

TERMINAL_CLASSES = (
    "gnome-terminal", "xterm", "terminator", "konsole", "kitty", "alacritty", "tilix", "urxvt", "st-256color",
)


def register_clipboard_setter(fn) -> None:
    """Register a thread-safe clipboard setter (e.g. PyQt5 BlockingQueuedConnection)."""
    global _CLIPBOARD_SETTER
    _CLIPBOARD_SETTER = fn

KEYSYM_NAME_MAP: dict[str, str] = {
    "backspace": "BackSpace",
    "bs": "BackSpace",
    "tab": "Tab",
    "enter": "Return",
    "return": "Return",
    "shift": "Shift_L",
    "ctrl": "Control_L",
    "control": "Control_L",
    "alt": "Alt_L",
    "menu": "Alt_L",
    "esc": "Escape",
    "escape": "Escape",
    "space": "space",
    "pageup": "Page_Up",
    "pagedown": "Page_Down",
    "end": "End",
    "home": "Home",
    "left": "Left",
    "up": "Up",
    "right": "Right",
    "down": "Down",
    "delete": "Delete",
    "del": "Delete",
    "win": "Super_L",
    "lwin": "Super_L",
    "rwin": "Super_R",
    "windows": "Super_L",
    "super": "Super_L",
    "meta": "Super_L",
    "os": "Super_L",
    "cmd": "Super_L",
    "prtsc": "Print",
    "media_play": "XF86AudioPlay",
    "vol_mute": "XF86AudioMute",
    "vol_down": "XF86AudioLowerVolume",
    "vol_up": "XF86AudioRaiseVolume",
}
for _i in range(1, 13):
    KEYSYM_NAME_MAP[f"f{_i}"] = f"F{_i}"

ASCII_SYMBOL_KEYSYMS: dict[str, str] = {
    " ": "space", "!": "exclam", '"': "quotedbl", "#": "numbersign", "$": "dollar",
    "%": "percent", "&": "ampersand", "'": "apostrophe", "(": "parenleft", ")": "parenright",
    "*": "asterisk", "+": "plus", ",": "comma", "-": "minus", ".": "period", "/": "slash",
    ":": "colon", ";": "semicolon", "<": "less", "=": "equal", ">": "greater", "?": "question",
    "@": "at", "[": "bracketleft", "\\": "backslash", "]": "bracketright", "^": "asciicircum",
    "_": "underscore", "`": "grave", "{": "braceleft", "|": "bar", "}": "braceright", "~": "asciitilde",
}


def _get_display() -> Any:
    global _DSP, _TS_WIN
    if display is None:
        raise RuntimeError("python-xlib is not installed; install requirements-client-linux.txt in .venv")
    if _DSP is None:
        _DSP = display.Display(os.environ.get("DISPLAY"))
        _TS_WIN = None
    return _DSP


def _reset_display() -> None:
    global _DSP, _TS_WIN
    if _DSP is not None:
        try:
            _DSP.close()
        except Exception:
            pass
    _DSP = None
    _TS_WIN = None


def _get_x11_server_time(d: Any) -> int:
    """Obtain an authoritative X11 server timestamp via ICCCM PropertyNotify (avoids Mutter 'no timestamp' warnings)."""
    global _TS_WIN
    try:
        if _TS_WIN is None:
            scr = d.screen()
            _TS_WIN = scr.root.create_window(
                0, 0, 1, 1, 0, X.CopyFromParent, X.InputOnly, X.CopyFromParent,
                event_mask=X.PropertyChangeMask,
            )
        atom = d.intern_atom("_QWENDIVE_TIMESTAMP_PROP")
        _TS_WIN.change_property(atom, d.intern_atom("STRING"), 8, b"")
        d.sync()
        deadline = time.perf_counter() + 0.05
        while time.perf_counter() < deadline:
            if d.pending_events():
                ev = d.next_event()
                if getattr(ev, "type", None) == X.PropertyNotify and getattr(ev, "time", 0):
                    return int(ev.time)
            else:
                time.sleep(0.002)
    except Exception:
        pass
    return X.CurrentTime


def exclude_hwnd_from_capture(_hwnd: int) -> None:
    """No-op on X11 (root x11grab does not support per-window DWM capture affinity)."""
    return None


def get_screen_size() -> tuple[int, int]:
    with _X_LOCK:
        try:
            scr = _get_display().screen()
            return int(scr.width_in_pixels), int(scr.height_in_pixels)
        except Exception:
            _reset_display()
            return 1920, 1080


def get_cursor_pos() -> tuple[int, int]:
    with _X_LOCK:
        try:
            qp = _get_display().screen().root.query_pointer()
            return int(qp.root_x), int(qp.root_y)
        except Exception:
            _reset_display()
            return 500, 500


def is_failsafe_corner() -> bool:
    x, y = get_cursor_pos()
    return x <= 4 and y <= 4


def grab_screen_pil() -> Image.Image:
    """Thread-safe direct X11 root ZPixmap capture honoring current $DISPLAY."""
    with _X_LOCK:
        d = _get_display()
        scr = d.screen()
        w, h = int(scr.width_in_pixels), int(scr.height_in_pixels)
        raw_img = scr.root.get_image(0, 0, w, h, X.ZPixmap, 0xFFFFFFFF)
        data = raw_img.data
        if isinstance(data, str):
            data = data.encode("latin1")
        if len(data) == w * h * 4:
            return Image.frombytes("RGB", (w, h), data, "raw", "BGRX")
        if len(data) == w * h * 3:
            return Image.frombytes("RGB", (w, h), data, "raw", "BGR")
        raise RuntimeError(f"Unexpected X11 ZPixmap buffer size: {len(data)} for {w}x{h}")


def _get_window_title(d: display.Display, win: Any) -> str:
    for atom_name in ("_NET_WM_NAME", "WM_NAME"):
        try:
            atom = d.intern_atom(atom_name)
            prop = win.get_full_property(atom, 0)
            if prop and prop.value:
                val = prop.value
                if isinstance(val, bytes):
                    return val.decode("utf-8", errors="replace").strip("\x00 ")
                if isinstance(val, str):
                    return val.strip("\x00 ")
        except Exception:
            continue
    return ""


def _get_window_class(win: Any) -> str:
    try:
        cls = win.get_wm_class()
        if cls:
            return str(cls[1] or cls[0] or "").strip()
    except Exception:
        pass
    return ""


def _iter_client_windows(d: display.Display) -> list[Any]:
    root = d.screen().root
    for atom_name in ("_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST"):
        try:
            prop = root.get_full_property(d.intern_atom(atom_name), X.AnyPropertyType)
            if prop and prop.value:
                wids = list(reversed(prop.value)) if "STACKING" in atom_name else list(prop.value)
                return [d.create_resource_object("window", int(wid)) for wid in wids if wid]
        except Exception:
            continue
    # Bare Xephyr fallback when no EWMH window manager is running
    try:
        children = list(reversed(root.query_tree().children))
        out = []
        for ch in children:
            try:
                attrs = ch.get_attributes()
                if attrs.map_state == X.IsViewable:
                    out.append(ch)
            except Exception:
                continue
        return out
    except Exception:
        return []


def list_and_active_windows() -> tuple[str, list[str]]:
    with _X_LOCK:
        try:
            d = _get_display()
            root = d.screen().root
            fg_title = ""
            try:
                act_prop = root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
                if act_prop and act_prop.value and act_prop.value[0]:
                    fg_win = d.create_resource_object("window", int(act_prop.value[0]))
                    t = _get_window_title(d, fg_win)
                    c = _get_window_class(fg_win)
                    fg_title = f"{c} | {t}" if (c and t) else (t or c)
            except Exception:
                pass

            wins: list[str] = []
            for w in _iter_client_windows(d):
                t = _get_window_title(d, w)
                if not t or "QwenDive" in t:
                    continue
                c = _get_window_class(w)
                entry = f"{c} | {t[:56]}" if c else t[:64]
                if entry not in wins:
                    wins.append(entry)
                if not fg_title:
                    fg_title = entry
            return fg_title, wins[:14]
        except Exception:
            _reset_display()
            return "", []


def focus_open_window(query: str) -> tuple[bool, str]:
    q = (query or "").strip().lower()
    if not q:
        return False, "空窗口名"
    q_norm = re.sub(r"[\s\-_\.]+", "", q)
    alias_map = {
        "antigravity": ("antigravity",),
        "安gravity": ("antigravity",),
        "edge": ("msedge", "edge", "chrome", "firefox"),
        "浏览器": ("chrome", "googlechrome", "firefox", "chromium", "msedge"),
        "chrome": ("chrome", "googlechrome", "chromium"),
        "firefox": ("firefox",),
        "vscode": ("code", "visualstudiocode"),
        "记事本": ("gedit", "gnometexteditor", "mousepad", "kate"),
        "计算器": ("gnomecalculator", "calculator", "kcalc"),
        "文件管理器": ("nautilus", "org.gnome.nautilus", "thunar", "dolphin", "files"),
        "资源管理器": ("nautilus", "org.gnome.nautilus", "files"),
        "终端": ("gnometerminal", "xterm", "konsole", "kitty", "alacritty", "terminator"),
    }
    needles = alias_map.get(q_norm, (q, q_norm))

    with _X_LOCK:
        try:
            d = _get_display()
            root = d.screen().root
            matches: list[tuple[int, Any, str]] = []
            for w in _iter_client_windows(d):
                title = _get_window_title(d, w)
                if not title or "QwenDive" in title:
                    continue
                cls = _get_window_class(w)
                c_low = re.sub(r"[\s\-_\.]+", "", cls.lower())
                t_low = re.sub(r"[\s\-_\.]+", "", title.lower())
                for nd in needles:
                    nd_c = re.sub(r"[\s\-_\.]+", "", nd.lower())
                    if nd_c and (nd_c in c_low or nd_c in t_low):
                        score = 2 if nd_c in c_low else 1
                        matches.append((score, w, f"{cls} | {title[:40]}" if cls else title[:40]))
                        break
            if not matches:
                return False, f"未找到已打开窗口:{query}"
            matches.sort(key=lambda x: x[0], reverse=True)
            _, target_win, desc = matches[0]
            net_active = d.intern_atom("_NET_ACTIVE_WINDOW")
            srv_ts = _get_x11_server_time(d)
            ev = protocol.event.ClientMessage(
                window=target_win,
                client_type=net_active,
                data=(32, [2, srv_ts, 0, 0, 0]),
            )
            root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            # Only force raw XSetInputFocus when no EWMH WM (e.g., bare Xephyr) is managing focus
            has_ewmh = bool(root.get_full_property(d.intern_atom("_NET_SUPPORTING_WM_CHECK"), X.AnyPropertyType))
            if not has_ewmh:
                try:
                    target_win.configure(stack_mode=X.Above)
                    d.set_input_focus(target_win, X.RevertToParent, srv_ts)
                except Exception:
                    pass
            d.sync()
            return True, desc
        except Exception as e:
            _reset_display()
            return False, f"切换窗口失败:{e}"


def move_cursor_smooth(tx: int, ty: int, steps: int = 5) -> None:
    sx, sy = get_cursor_pos()
    for i in range(1, max(1, steps) + 1):
        if is_failsafe_corner():
            raise RuntimeError("已急停 (鼠标移至左上角)")
        px = int(sx + (tx - sx) * (i / max(1, steps)))
        py = int(sy + (ty - sy) * (i / max(1, steps)))
        with _X_LOCK:
            d = _get_display()
            xtest.fake_input(d, X.MotionNotify, x=px, y=py)
            d.sync()
        time.sleep(0.004)


def send_mouse_button(button: int, down: bool) -> None:
    with _X_LOCK:
        d = _get_display()
        xtest.fake_input(d, X.ButtonPress if down else X.ButtonRelease, button)
        d.sync()


def send_scroll(dy: int) -> None:
    if dy == 0:
        return
    btn = 4 if dy > 0 else 5
    ticks = max(1, min(12, round(abs(dy) / 110.0)))
    with _X_LOCK:
        d = _get_display()
        for _ in range(ticks):
            xtest.fake_input(d, X.ButtonPress, btn)
            xtest.fake_input(d, X.ButtonRelease, btn)
        d.sync()


def _resolve_keysym(name: str) -> int:
    k = name.strip().lower()
    sym_name = KEYSYM_NAME_MAP.get(k)
    if sym_name:
        ks = XK.string_to_keysym(sym_name)
        if ks:
            return ks
    if len(k) == 1:
        if k in ASCII_SYMBOL_KEYSYMS:
            return XK.string_to_keysym(ASCII_SYMBOL_KEYSYMS[k])
        return XK.string_to_keysym(k)
    return XK.string_to_keysym(name.strip())


def press_hotkey(keys: list[str]) -> None:
    with _X_LOCK:
        d = _get_display()
        keycodes: list[int] = []
        for k in keys:
            ks = _resolve_keysym(k)
            kc = d.keysym_to_keycode(ks) if ks else 0
            if kc:
                keycodes.append(int(kc))
        if not keycodes:
            return
        for kc in keycodes:
            xtest.fake_input(d, X.KeyPress, kc)
            d.sync()
            time.sleep(0.012)
        time.sleep(0.030 if len(keycodes) == 1 else 0.018)
        for kc in reversed(keycodes):
            xtest.fake_input(d, X.KeyRelease, kc)
            d.sync()
            time.sleep(0.010)


def _char_to_keysym(ch: str) -> int:
    code = ord(ch)
    if ch in ASCII_SYMBOL_KEYSYMS:
        return XK.string_to_keysym(ASCII_SYMBOL_KEYSYMS[ch])
    if 0x20 <= code <= 0x7E:
        return XK.string_to_keysym(ch)
    if code >= 0x100:
        return 0x01000000 | code
    return code


def _set_clipboard_fallback(text: str) -> bool:
    if _CLIPBOARD_SETTER is not None:
        try:
            _CLIPBOARD_SETTER(text)
            return True
        except Exception:
            pass
    for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
                return True
            except Exception:
                continue
    return False


def _is_terminal_focused() -> bool:
    fg, _ = list_and_active_windows()
    low = (fg or "").lower()
    return any(tc in low for tc in TERMINAL_CLASSES)


def type_unicode_direct(text: str) -> None:
    """Mutter-safe X11 text input: XTEST for ASCII, clipboard paste for Unicode/Chinese (NEVER modifies Xorg keymap)."""
    if not text:
        return
    has_non_ascii = any(ord(ch) > 0x7E for ch in text)
    if has_non_ascii:
        if _set_clipboard_fallback(text):
            time.sleep(0.03)
            press_hotkey(["ctrl", "shift", "v"] if _is_terminal_focused() else ["ctrl", "v"])
            time.sleep(0.03)
            return

    with _X_LOCK:
        d = _get_display()
        shift_kc = d.keysym_to_keycode(XK.string_to_keysym("Shift_L"))
        ret_kc = d.keysym_to_keycode(XK.string_to_keysym("Return"))
        for ch in text:
            if ch == "\n":
                if ret_kc:
                    xtest.fake_input(d, X.KeyPress, ret_kc)
                    xtest.fake_input(d, X.KeyRelease, ret_kc)
                    d.sync()
                    time.sleep(0.006)
                continue
            ks = _char_to_keysym(ch)
            kc = d.keysym_to_keycode(ks) if ks else 0
            if kc:
                unshifted = d.keycode_to_keysym(kc, 0)
                shifted = d.keycode_to_keysym(kc, 1)
                need_shift = (unshifted != ks) and (shifted == ks) and bool(shift_kc)
                if need_shift:
                    xtest.fake_input(d, X.KeyPress, shift_kc)
                xtest.fake_input(d, X.KeyPress, kc)
                xtest.fake_input(d, X.KeyRelease, kc)
                if need_shift:
                    xtest.fake_input(d, X.KeyRelease, shift_kc)
                d.sync()
                time.sleep(0.004)


def poll_hotkey_state() -> tuple[bool, bool]:
    """Return `(esc_down, alt_d_down)` via X11 physical keymap polling (<0.2 ms, non-intrusive)."""
    with _X_LOCK:
        try:
            d = _get_display()
            km = d.query_keymap()

            def _is_down(sym_name: str) -> bool:
                ks = XK.string_to_keysym(sym_name)
                kc = d.keysym_to_keycode(ks) if ks else 0
                if not kc or kc >= 256:
                    return False
                byte_val = km[kc // 8]
                if isinstance(byte_val, str):
                    byte_val = ord(byte_val)
                return bool((byte_val >> (kc % 8)) & 1)

            esc = _is_down("Escape")
            alt = _is_down("Alt_L") or _is_down("Alt_R")
            d_key = _is_down("d")
            return esc, (alt and d_key)
        except Exception:
            _reset_display()
            return False, False


class LinuxSpeechSpeaker:
    """Optional local speech-dispatcher (`spd-say`) speaker matching InstantWindowsSpeaker."""

    def __init__(self, on_state_cb):
        self._on_state = on_state_cb
        self._q: queue.Queue[tuple[str, str]] = queue.Queue()
        self._bin = shutil.which("spd-say")
        self._proc: subprocess.Popen | None = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            cmd, text = self._q.get()
            if cmd == "stop":
                if self._proc is not None and self._proc.poll() is None:
                    try:
                        self._proc.terminate()
                    except Exception:
                        pass
                if self._bin:
                    subprocess.run([self._bin, "-C"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif cmd == "speak" and text and self._bin:
                self._on_state(True)
                try:
                    self._proc = subprocess.Popen(
                        [self._bin, "-w", "-l", "zh", text],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._proc.wait(timeout=20)
                except Exception:
                    pass
                finally:
                    self._proc = None
                    self._on_state(False)

    def speak(self, text: str) -> None:
        self._q.put(("speak", text))

    def stop(self) -> None:
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._q.put(("stop", ""))
