"""Windows Power-User Semantic OS Interface for open-weight VLMs.

Elevates raw pixel clicking into deterministic OS primitives so an unmodified open-weight
VLM can operate Windows reliably like a power user:
  - `window_op`: maximize / minimize / restore / close / snap_left / snap_right / switch_prev / show_desktop
  - `browser_op`: new_tab / close_tab / reopen_tab / next_tab / prev_tab / switch_tab / back / forward / refresh / find / goto
  - `system_op`: settings (ms-settings:*) / clipboard_copy / clipboard_paste / clipboard_set / clipboard_read /
                 explorer_path / volume_up / volume_down / volume_mute / media_play_pause
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

# Official Windows 10/11 ms-settings: URI catalog (instant, deterministic navigation).
SETTINGS_URI_MAP: dict[str, str] = {
    "home": "ms-settings:",
    "main": "ms-settings:",
    "设置": "ms-settings:",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "无线": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "网络": "ms-settings:network-status",
    "proxy": "ms-settings:network-proxy",
    "代理": "ms-settings:network-proxy",
    "vpn": "ms-settings:network-vpn",
    "bluetooth": "ms-settings:bluetooth",
    "蓝牙": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "显示": "ms-settings:display",
    "屏幕": "ms-settings:display",
    "分辨率": "ms-settings:display",
    "sound": "ms-settings:sound",
    "audio": "ms-settings:sound",
    "声音": "ms-settings:sound",
    "音频": "ms-settings:sound",
    "麦克风": "ms-settings:privacy-microphone",
    "apps": "ms-settings:appsfeatures",
    "应用": "ms-settings:appsfeatures",
    "卸载": "ms-settings:appsfeatures",
    "defaultapps": "ms-settings:defaultapps",
    "默认应用": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "开机启动": "ms-settings:startupapps",
    "storage": "ms-settings:storagesense",
    "存储": "ms-settings:storagesense",
    "update": "ms-settings:windowsupdate",
    "更新": "ms-settings:windowsupdate",
    "power": "ms-settings:powersleep",
    "电源": "ms-settings:powersleep",
    "battery": "ms-settings:batterysaver",
    "电池": "ms-settings:batterysaver",
    "personalize": "ms-settings:personalization",
    "个性化": "ms-settings:personalization",
    "壁纸": "ms-settings:personalization-background",
    "time": "ms-settings:dateandtime",
    "时间": "ms-settings:dateandtime",
    "language": "ms-settings:regionlanguage",
    "语言": "ms-settings:regionlanguage",
    "input": "ms-settings:typing",
    "输入法": "ms-settings:typing",
    "privacy": "ms-settings:privacy",
    "隐私": "ms-settings:privacy",
    "about": "ms-settings:about",
    "关于": "ms-settings:about",
    "系统信息": "ms-settings:about",
}

WINDOW_OPS = {
    "maximize", "minimize", "restore", "close", "close_all", "quit", "move_to_primary",
    "snap_left", "snap_right", "switch_prev", "show_desktop", "task_view",
}
BROWSER_OPS = {
    "new_tab", "close_tab", "reopen_tab", "next_tab", "prev_tab",
    "switch_tab", "back", "forward", "refresh", "find", "goto",
}
SYSTEM_OPS = {
    "settings", "clipboard_copy", "clipboard_paste", "clipboard_set", "clipboard_read",
    "explorer_path", "check_file", "volume_get", "volume_up", "volume_down", "volume_set", "volume_mute", "media_play_pause",
}

_FILE_DIALOG_TITLE_RE = re.compile(r"另存为|save\s*as|打开|open|导出|export|浏览|browse|选择文件", re.I)
_PATH_VAR_PREFIX_RE = re.compile(r"^(?:%(?:userprofile|homepath|desktop)%[\\/]|~[\\/](?:desktop|documents|downloads)[\\/])", re.I)


_CACHED_STD_DIRS: dict[str, str] | None = None


def _win_known_folder(guid_str: str) -> str:
    """Resolve a Windows Known Folder GUID via SHGetKnownFolderPath (handles redirected D:\\Downloads / OneDrive)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        ole32.CLSIDFromString.argtypes = [wt.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), wt.DWORD, wt.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long

        g = _GUID()
        if ole32.CLSIDFromString(guid_str, ctypes.byref(g)) != 0:
            return ""
        out_ptr = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out_ptr)) == 0 and out_ptr.value:
            val = str(out_ptr.value)
            ole32.CoTaskMemFree(out_ptr)
            return val
    except Exception:
        pass
    return ""


def resolve_known_user_dir(kind: str) -> str:
    """Resolve user Home/Desktop/Documents/Downloads/AppData directory accurately (including OneDrive & redirected folders)."""
    k = (kind or "").strip().lower()
    home = os.path.expanduser("~")
    if k in ("home", "userprofile", "主目录", "用户目录"):
        return home
    if k in ("appdata", "roaming"):
        return os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
    if k in ("localappdata", "local"):
        return os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    if sys.platform == "win32":
        if k == "downloads":
            kf = _win_known_folder("{374DE290-123F-4565-9164-39C4925E467B}")
            if kf:
                return kf
        csidl_map = {"desktop": 0x0010, "documents": 0x0005}
        if k in csidl_map:
            try:
                import ctypes

                buf = ctypes.create_unicode_buffer(260)
                if ctypes.windll.shell32.SHGetFolderPathW(None, csidl_map[k], None, 0, buf) == 0 and buf.value:
                    return buf.value
            except Exception:
                pass
    folder_map = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads"}
    return os.path.join(home, folder_map.get(k, "Desktop"))


def get_standard_user_dirs() -> dict[str, str]:
    """Return real OS standard user directories once per process so the planner NEVER guesses C:\\Users\\Administrator."""
    global _CACHED_STD_DIRS
    if _CACHED_STD_DIRS is None:
        _CACHED_STD_DIRS = {
            "home": os.path.normpath(resolve_known_user_dir("home")),
            "desktop": os.path.normpath(resolve_known_user_dir("desktop")),
            "downloads": os.path.normpath(resolve_known_user_dir("downloads")),
            "documents": os.path.normpath(resolve_known_user_dir("documents")),
            "appdata": os.path.normpath(resolve_known_user_dir("appdata")),
        }
    return dict(_CACHED_STD_DIRS)


def resolve_artifact_path(spec: str) -> str:
    """Resolve a target artifact path spec like `desktop/foo.txt`, `downloads`, `appdata`, `shell:Desktop`, `%USERPROFILE%\\...`, or absolute path."""
    raw = (spec or "").strip().strip('"').strip("'")
    if not raw:
        return ""
    norm_slash = raw.replace("\\", "/")
    # Handle Windows Explorer virtual shell prefixes like `shell:Desktop`, `shell:Desktop\foo`, `shell:Personal`, `shell:Downloads`
    m_shell = re.match(r"^shell:(desktop|personal|documents|downloads)(?:/(.*))?$", norm_slash, re.I)
    if m_shell:
        kind_raw = m_shell.group(1).lower()
        rel = (m_shell.group(2) or "").lstrip("/")
        kind = "documents" if kind_raw == "personal" else kind_raw
        base_dir = resolve_known_user_dir(kind)
        return os.path.normpath(os.path.join(base_dir, rel)) if rel else os.path.normpath(base_dir)
    # Handle bare known folder aliases (`desktop`, `downloads`, `documents`, `home`, `appdata`, `localappdata`)
    alias_tbl = {
        "桌面": "desktop", "文档": "documents", "下载": "downloads",
        "主目录": "home", "用户目录": "home",
    }
    m_bare = re.fullmatch(
        r"(desktop|桌面|documents|文档|downloads|下载|home|主目录|用户目录|appdata|roaming|localappdata)",
        norm_slash,
        re.I,
    )
    if m_bare:
        key = m_bare.group(1).lower()
        return os.path.normpath(resolve_known_user_dir(alias_tbl.get(key, key)))
    m = re.match(
        r"^(desktop|桌面|documents|文档|downloads|下载|home|appdata|roaming|localappdata)/(.*)$",
        norm_slash,
        re.I,
    )
    if m:
        kind_raw, rel = m.group(1).lower(), m.group(2).lstrip("/")
        kind = alias_tbl.get(kind_raw, kind_raw)
        return os.path.normpath(os.path.join(resolve_known_user_dir(kind), rel))
    # Handle %USERPROFILE%\Desktop\..., %DESKTOP%\..., ~/Desktop/... via real OS Desktop dir
    m_desk = re.match(r"^(?:%userprofile%[\\/]desktop|%desktop%|~[\\/]desktop)(?:[\\/](.*))?$", raw, re.I)
    if m_desk:
        rel = (m_desk.group(1) or "").lstrip("\\/")
        base_dir = resolve_known_user_dir("desktop")
        return os.path.normpath(os.path.join(base_dir, rel)) if rel else os.path.normpath(base_dir)
    m_dl = re.match(r"^(?:%userprofile%[\\/]downloads|~[\\/]downloads)(?:[\\/](.*))?$", raw, re.I)
    if m_dl:
        rel = (m_dl.group(1) or "").lstrip("\\/")
        base_dir = resolve_known_user_dir("downloads")
        return os.path.normpath(os.path.join(base_dir, rel)) if rel else os.path.normpath(base_dir)
    expanded = os.path.normpath(os.path.expandvars(os.path.expanduser(raw)))
    # Generic OS safety fallback: if planner hallucinated `C:\Users\Administrator\...` on a non-Administrator PC
    # where that profile path does not exist, remap to the actual signed-in user's real OS known folder!
    if not os.path.exists(expanded):
        m_adm = re.match(r"^[A-Za-z]:[\\/]Users[\\/]Administrator(?:[\\/](.*))?$", expanded, re.I)
        if m_adm:
            tail = (m_adm.group(1) or "").replace("\\", "/").lstrip("/")
            if not tail:
                return os.path.normpath(resolve_known_user_dir("home"))
            first, _, rest = tail.partition("/")
            fl = first.lower()
            if fl in ("desktop", "documents", "downloads"):
                base = resolve_known_user_dir(fl)
                cand = os.path.normpath(os.path.join(base, rest)) if rest else os.path.normpath(base)
                if os.path.exists(cand):
                    return cand
            elif fl == "appdata":
                sub, _, sub_rest = rest.partition("/")
                if sub.lower() == "roaming":
                    base = resolve_known_user_dir("appdata")
                    cand = os.path.normpath(os.path.join(base, sub_rest)) if sub_rest else os.path.normpath(base)
                    if os.path.exists(cand):
                        return cand
                elif sub.lower() == "local":
                    base = resolve_known_user_dir("localappdata")
                    cand = os.path.normpath(os.path.join(base, sub_rest)) if sub_rest else os.path.normpath(base)
                    if os.path.exists(cand):
                        return cand
            cand_home = os.path.normpath(os.path.join(resolve_known_user_dir("home"), tail))
            if os.path.exists(cand_home):
                return cand_home
    return expanded


def expand_dialog_path_text(text: str, fg_title: str = "") -> str:
    """Expand unexpanded `%USERPROFILE%` / `%DESKTOP%` / `~/Desktop` in OS Save-As/Open filename inputs."""
    raw = text or ""
    if not raw:
        return raw
    in_dialog = bool(_FILE_DIALOG_TITLE_RE.search(fg_title or ""))
    has_var_prefix = bool(_PATH_VAR_PREFIX_RE.match(raw.strip()))
    if not (in_dialog or has_var_prefix):
        return raw
    stripped = raw.strip()
    if not (
        re.search(r"%(?:userprofile|homepath|desktop|temp|tmp)%", stripped, re.I)
        or stripped.startswith(("~/", "~\\", "$HOME/"))
    ):
        return raw
    resolved = resolve_artifact_path(stripped)
    if resolved and not re.search(r"%[A-Za-z_]+%", resolved):
        return resolved
    return raw


def check_file_artifact(spec: str, *, min_mtime: float = 0.0) -> dict[str, Any]:
    """Read-only filesystem verification for post-save artifact checks (zero shell execution)."""
    primary = resolve_artifact_path(spec)
    candidates = [primary] if primary else []
    norm_slash = (spec or "").strip().replace("\\", "/")
    m = re.match(r"^(?:desktop|桌面)/(.+)$", norm_slash, re.I)
    if m:
        fallback_desk = os.path.normpath(os.path.join(os.path.expanduser("~"), "Desktop", m.group(1).lstrip("/")))
        if fallback_desk not in candidates:
            candidates.append(fallback_desk)
    for p in candidates:
        try:
            if p and os.path.isfile(p):
                st = os.stat(p)
                fresh = (min_mtime <= 0.0) or (st.st_mtime >= min_mtime)
                return {
                    "exists": True,
                    "path": p,
                    "size": int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "fresh": bool(fresh),
                }
        except OSError:
            continue
    return {
        "exists": False,
        "path": primary or spec,
        "size": 0,
        "mtime": 0.0,
        "fresh": False,
    }

# Standard Win32 virtual keys for media / volume control
_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF
_VK_MEDIA_PLAY_PAUSE = 0xB3


def resolve_settings_uri(topic: str) -> str:
    key = re.sub(r"[\s_\-]+", "", (topic or "").strip().lower())
    if key.startswith("ms-settings:"):
        return topic.strip()
    key = re.sub(r"(?:设置|settings?)$", "", key) or "设置"  # 蓝牙设置 also contains 设置, the home page.
    if key in SETTINGS_URI_MAP:
        return SETTINGS_URI_MAP[key]
    for k, uri in SETTINGS_URI_MAP.items():
        if k and k in key:
            return uri
    return "ms-settings:"


def _set_clipboard_text(text: str) -> bool:
    if sys.platform == "darwin":
        # A failure raises. Pasting after one would insert whatever was copied before.
        subprocess.run(["/usr/bin/pbcopy"], input=text.encode(), env={"LC_CTYPE": "UTF-8"}, check=True, timeout=3)
        return True
    try:
        import win32clipboard
        import win32con

        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            return True
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        pass
    # Pure stdlib ctypes fallback (zero pywin32 dependency on fresh Windows installs, 64-bit pointer safe)
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32")
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        raw = (text + "\x00").encode("utf-16-le")
        if not user32.OpenClipboard(0):
            return False
        try:
            user32.EmptyClipboard()
            hmem = kernel32.GlobalAlloc(0x0042, len(raw))  # GHND
            if not hmem:
                return False
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                kernel32.GlobalFree(hmem)
                return False
            try:
                ctypes.memmove(ptr, raw, len(raw))
            finally:
                kernel32.GlobalUnlock(hmem)
            if not user32.SetClipboardData(13, hmem):  # CF_UNICODETEXT
                kernel32.GlobalFree(hmem)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


def _get_clipboard_text(max_chars: int = 800) -> str:
    if sys.platform == "darwin":
        data = subprocess.run(["/usr/bin/pbpaste"], capture_output=True, env={"LC_CTYPE": "UTF-8"},
                              check=True, timeout=3).stdout
        return data.decode("utf-8", "replace")[:max_chars]
    try:
        import win32clipboard
        import win32con

        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                return str(data or "")[:max_chars]
            return ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        pass
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32")
        kernel32 = ctypes.WinDLL("kernel32")
        user32.GetClipboardData.argtypes = [wt.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

        if not user32.OpenClipboard(0):
            return ""
        try:
            if not user32.IsClipboardFormatAvailable(13):
                return ""
            hmem = user32.GetClipboardData(13)
            if not hmem:
                return ""
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                return ""
            try:
                return str(ctypes.wstring_at(ptr))[:max_chars]
            finally:
                kernel32.GlobalUnlock(hmem)
        finally:
            user32.CloseClipboard()
    except Exception:
        return ""


_DESKTOP_SHELL_CLASSES: frozenset[str] = frozenset({
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "dv2controlhost",
    "windows.ui.core.corewindow",
    "searchhost",
    "startmenuexperiencehost",
})
_DESKTOP_TITLES: frozenset[str] = frozenset({"program manager", "desktop", "桌面", ""})
_SHUTDOWN_DIALOG_RE = re.compile(
    r"关闭\s*windows|shut\s*down\s*windows|关闭计算机|重新启动计算机|sign\s*out\s*of\s*windows",
    re.I,
)


def _win32_hwnd_info(hwnd: Any, user32: Any) -> tuple[str, str]:
    """Safely read (class_name, window_title) for a Win32 HWND (Mock-safe for headless unit tests)."""
    if sys.platform != "win32" or not hwnd or user32 is None:
        return "", ""
    if not isinstance(hwnd, int):
        return "", ""
    try:
        import ctypes

        cbuf = ctypes.create_unicode_buffer(128)
        tbuf = ctypes.create_unicode_buffer(256)
        cls_ret = user32.GetClassNameW(hwnd, cbuf, 128)
        txt_ret = user32.GetWindowTextW(hwnd, tbuf, 256)
        cls_name = cbuf.value.strip() if isinstance(cls_ret, int) and cls_ret > 0 else ""
        title = tbuf.value.strip() if isinstance(txt_ret, int) and txt_ret > 0 else ""
        return cls_name, title
    except Exception:
        return "", ""


def is_desktop_or_shell_hwnd(hwnd: Any, user32: Any = None) -> tuple[bool, str]:
    """Return (True, reason) when `hwnd` is the Windows Desktop / Taskbar / Shell where Alt+F4 triggers Shutdown!"""
    if sys.platform != "win32" or user32 is None:
        return False, ""
    if not hwnd or not isinstance(hwnd, int):
        return False, ""
    cls_name, title = _win32_hwnd_info(hwnd, user32)
    cls_low = cls_name.lower()
    title_low = title.lower()
    if cls_low in _DESKTOP_SHELL_CLASSES:
        return True, f"{cls_name or 'Desktop'}"
    if title_low == "program manager":
        return True, "Program Manager"
    return False, ""


def is_shutdown_dialog_hwnd(hwnd: Any, user32: Any = None) -> bool:
    """True when the foreground window is the Windows 'Shut Down Windows / 关闭 Windows' dialog."""
    if sys.platform != "win32" or user32 is None or not isinstance(hwnd, int) or not hwnd:
        return False
    _cls, title = _win32_hwnd_info(hwnd, user32)
    return bool(title and _SHUTDOWN_DIALOG_RE.search(title))


def close_all_user_windows(user32: Any = None) -> tuple[bool, str]:
    """Safely close visible top-level user app windows via WM_CLOSE — NEVER sends Alt+F4 to Desktop!"""
    if sys.platform != "win32":
        return False, "当前平台暂不支持安全批量关闭所有窗口"
    import ctypes
    import ctypes.wintypes as wt

    u32 = user32 or ctypes.windll.user32
    my_pid = os.getpid()
    closed_titles: list[str] = []
    WM_CLOSE = 0x0010
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080

    skip_title_re = re.compile(
        r"^(?:program manager|qwendive.*|microsoft text input application|settings|nvidia geforce overlay|windows input experience)$",
        re.I,
    )

    targets: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum_cb(hwnd, _lp):
        try:
            if not u32.IsWindowVisible(hwnd):
                return True
            if u32.GetWindow(hwnd, 4):  # GW_OWNER -> skip owned tool/child popups
                return True
            exstyle = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if exstyle & WS_EX_TOOLWINDOW:
                return True
            pid = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid:
                return True
            cls_name, title = _win32_hwnd_info(int(hwnd), u32)
            if not title:
                return True
            if cls_name.lower() in _DESKTOP_SHELL_CLASSES or skip_title_re.match(title):
                return True
            if _SHUTDOWN_DIALOG_RE.search(title):
                return True
            targets.append((int(hwnd), title))
        except Exception:
            pass
        return True

    try:
        u32.EnumWindows(_enum_cb, 0)
    except Exception as exc:
        return False, f"枚举窗口失败: {exc}"

    if not targets:
        return True, "window:close_all(0 — 桌面已无其他打开的应用窗口)"
    for hwnd, title in targets:
        try:
            u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            closed_titles.append(title[:24])
        except Exception:
            pass
    time.sleep(0.15)
    return True, f"window:close_all({len(closed_titles)}个窗口: {', '.join(closed_titles[:4])})"


_SUBHOST_PROC_RE = re.compile(
    r"(?:appex|webview|helper|updater|crashpad|plugin|miniapp|broker|launcher|daemon|service)$",
    re.I,
)
_DISTINCT_PRODUCT_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("music", "音乐"),
    ("browser", "浏览器"),
    ("player", "播放器"),
    ("mail", "邮箱"),
    ("cloud", "云盘"),
    ("drive", "网盘"),
    ("reader", "阅读"),
    ("live", "直播"),
    ("game", "游戏"),
    ("studio", "工作室"),
    ("store", "商店"),
    ("todo", "待办"),
    ("notes", "笔记"),
    ("maps", "地图"),
)
_CRITICAL_SYSTEM_PROCS: frozenset[str] = frozenset({
    "explorer.exe", "csrss.exe", "winlogon.exe", "wininit.exe", "services.exe",
    "lsass.exe", "svchost.exe", "dwm.exe", "smss.exe", "system", "registry",
    "taskmgr.exe", "sihost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
    "searchhost.exe", "runtimebroker.exe", "ctfmon.exe", "conhost.exe",
})


def _norm_win_text(s: str) -> str:
    return re.sub(r"[\s\-_\.\u200b\u200c\u200d\ufeff]+", "", (s or "").lower())


def _has_ascii_word_boundary(needle: str, raw_text: str) -> bool:
    """True when ASCII needle matches as a standalone word or prefix before digits/separator
    (e.g. 'qq' matches 'QQ', 'QQ.exe', 'QQ 9.9', 'QQ聊天', NOT 'QQMusic' or 'QQBrowser')."""
    if not needle or not raw_text:
        return False
    pat = rf"(?<![a-z]){re.escape(needle)}(?![a-z])"
    return bool(re.search(pat, raw_text.lower()))


def score_window_candidate(
    query: str,
    needles: tuple[str, ...],
    proc_name: str,
    win_title: str,
    *,
    exact: bool = False,
    is_fg: bool = False,
    area_bonus: int = 0,
) -> int | None:
    """Score a desktop window candidate against a user query with general boundary & sub-host hygiene.

    Prevents short ASCII prefix collisions (e.g. 'QQ' hijacking 'QQMusic.exe' or 'QQBrowser.exe')
    and embedded sub-host hijacks (e.g. '微信'/'Weixin' hijacking 'WeChatAppEx.exe | 微信浏览器'
    when the user asked for the main application).
    Returns an integer score (higher is better) or None if disqualified.
    """
    q_norm = _norm_win_text(query)
    if not q_norm:
        return None
    proc_raw = (proc_name or "").strip().lower()
    proc_stem_raw = proc_raw[:-4] if proc_raw.endswith(".exe") else proc_raw
    p_low = _norm_win_text(proc_stem_raw)
    title_raw = (win_title or "").strip()
    t_low = _norm_win_text(title_raw)
    if "webview2" in p_low:
        return None

    # Chrome vs Chromium derivative guard
    if q_norm in ("chrome", "googlechrome", "谷歌浏览器") and "chromium" in t_low and "chromium" not in q_norm:
        return None

    # Reject distinct product-category suffixes absent from the user query (e.g. query='QQ' vs 'QQMusic'/'QQ音乐',
    # query='微信' vs '微信浏览器'/'WeChatAppEx').
    q_all = f"{query.lower()} {q_norm}"
    is_subhost_proc = bool(_SUBHOST_PROC_RE.search(p_low))
    if not exact:
        for en_suf, zh_suf in _DISTINCT_PRODUCT_SUFFIXES:
            query_wants_cat = (en_suf in q_all) or (zh_suf in q_all)
            if query_wants_cat:
                continue
            # If process stem or short app-name title explicitly carries a distinct product category
            # (e.g. qqmusic.exe, qqbrowser.exe, title='QQ音乐', title='微信浏览器'), do NOT match the base app!
            if (en_suf in p_low) or (zh_suf in t_low and len(t_low) <= 18) or (
                is_subhost_proc and (en_suf in t_low or zh_suf in t_low)
            ):
                # Allow if the needle itself explicitly matched the exact process stem (e.g. query='browser' -> browser.exe)
                if not any(_norm_win_text(nd) == p_low for nd in needles if nd):
                    return None

    best_base: int | None = None
    for nd in needles:
        nd_c = _norm_win_text(nd)
        if not nd_c:
            continue
        if exact:
            if nd_c == p_low:
                best_base = max(best_base or -999, 12)
            elif nd_c == t_low:
                best_base = max(best_base or -999, 9)
            continue

        if p_low and nd_c == p_low:
            best_base = max(best_base or -999, 12)
            continue
        if t_low and nd_c == t_low:
            best_base = max(best_base or -999, 10)
            continue

        # Short ASCII tokens (<= 6 chars like 'qq', 'word', 'code', 'edge') MUST obey letter boundaries
        # so 'qq' never matches 'qqmusic' or 'code' never matches 'codec' / 'encode'!
        is_short_ascii = nd_c.isascii() and nd_c.isalnum() and len(nd_c) <= 6
        if is_short_ascii:
            if proc_stem_raw and _has_ascii_word_boundary(nd_c, proc_stem_raw):
                best_base = max(best_base or -999, 8)
            elif title_raw and _has_ascii_word_boundary(nd_c, title_raw):
                best_base = max(best_base or -999, 5)
        else:
            if p_low and nd_c in p_low:
                best_base = max(best_base or -999, 7)
            elif t_low and nd_c in t_low:
                best_base = max(best_base or -999, 4)

    if best_base is None:
        return None
    subhost_pen = -5 if is_subhost_proc else 0
    return best_base + (2 if is_fg else 0) + area_bonus + subhost_pen


def _get_hwnd_pid_and_proc(hwnd: int, user32: Any = None) -> tuple[int, str]:
    if sys.platform != "win32" or not hwnd or not isinstance(hwnd, int):
        return 0, ""
    try:
        import ctypes
        import ctypes.wintypes as wt

        u32 = user32 or ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        pid = wt.DWORD(0)
        u32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return 0, ""
        hproc = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not hproc:
            return int(pid.value), ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            sz = wt.DWORD(260)
            if k32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
                return int(pid.value), os.path.basename(buf.value)
        finally:
            k32.CloseHandle(hproc)
        return int(pid.value), ""
    except Exception:
        return 0, ""


def _is_pid_alive(pid: int) -> bool:
    if sys.platform != "win32" or pid <= 0:
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        k32 = ctypes.windll.kernel32
        hproc = k32.OpenProcess(0x1000, False, pid)
        if not hproc:
            return False
        try:
            code = wt.DWORD(0)
            if k32.GetExitCodeProcess(hproc, ctypes.byref(code)):
                return int(code.value) == 259  # STILL_ACTIVE
            return True
        finally:
            k32.CloseHandle(hproc)
    except Exception:
        return False


def _move_hwnd_to_primary_monitor(hwnd: int, user32: Any = None) -> tuple[bool, str]:
    """Relocate an off-monitor window cleanly onto the captured primary monitor `[0, 0, sw, sh]`."""
    if sys.platform != "win32" or not hwnd or not isinstance(hwnd, int):
        return False, "当前平台暂不支持移动窗口到主屏"
    try:
        import ctypes
        import ctypes.wintypes as wt

        u32 = user32 or ctypes.windll.user32
        sw = int(u32.GetSystemMetrics(0) or 1920)
        sh = int(u32.GetSystemMetrics(1) or 1080)
        # Restore first if maximized/minimized on secondary monitor so SetWindowPos moves cleanly
        u32.ShowWindow(wt.HWND(hwnd), 9)  # SW_RESTORE
        rc = wt.RECT()
        w_px = int(sw * 0.82)
        h_px = int(sh * 0.82)
        if u32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rc)):
            rw = rc.right - rc.left
            rh = rc.bottom - rc.top
            if 240 <= rw <= sw:
                w_px = rw
            if 180 <= rh <= sh:
                h_px = rh
        nx = max(0, (sw - w_px) // 2)
        ny = max(0, (sh - h_px) // 2)
        # SWP_NOZORDER (0x0004) | SWP_SHOWWINDOW (0x0040)
        ok = bool(u32.SetWindowPos(wt.HWND(hwnd), 0, nx, ny, w_px, h_px, 0x0044))
        u32.BringWindowToTop(wt.HWND(hwnd))
        u32.SetForegroundWindow(wt.HWND(hwnd))
        return (True, f"window:move_to_primary({nx},{ny},{w_px}x{h_px})") if ok else (False, "移动窗口到主屏失败")
    except Exception as exc:
        return False, f"移动窗口到主屏失败: {exc}"


def _terminate_user_process(pid: int, proc_name: str) -> tuple[bool, str]:
    """Terminate a specific non-system user application process (used ONLY for explicit window_op op='quit')."""
    if sys.platform != "win32" or pid <= 0 or pid == os.getpid():
        return False, "无效或受保护的目标进程"
    pname = (proc_name or "").strip().lower()
    if not pname or pname in _CRITICAL_SYSTEM_PROCS or "qwendive" in pname:
        return False, f"拒绝结束系统或受保护进程({proc_name or pid})"
    try:
        r = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0 or not _is_pid_alive(pid):
            return True, f"window:quit({proc_name},pid={pid})"
        return False, f"结束进程失败({proc_name}): {(r.stderr or r.stdout or '').strip()[:80]}"
    except Exception as exc:
        return False, f"结束进程异常: {exc}"


def execute_window_op(
    op: str,
    *,
    app: str = "",
    focus_window_fn: Callable[..., tuple[bool, str]] | None = None,
    hotkey_fn: Callable[[list[str]], None],
    user32: Any = None,
    uipi_check_fn: Callable[[Any], bool] | None = None,
) -> tuple[bool, str]:
    op_k = (op or "").strip().lower()
    if op_k not in WINDOW_OPS:
        return False, f"不支持的窗口操作: {op}"
    if op_k == "close_all":
        return close_all_user_windows(user32=user32)
    if app and focus_window_fn is not None:
        ok_f, desc_f = focus_window_fn(app)
        if not ok_f:
            return False, desc_f
        time.sleep(0.12)

    if op_k not in ("show_desktop", "task_view", "switch_prev") and user32 is not None and uipi_check_fn is not None:
        fg_chk = user32.GetForegroundWindow()
        if uipi_check_fn(fg_chk):
            return False, "当前目标窗口受系统保护（高完整性级别），Windows 会拦截普通进程的窗口控制操作。"

    if op_k == "move_to_primary":
        if user32 is None:
            return False, "当前平台暂不支持移动窗口到主屏"
        fg_m = user32.GetForegroundWindow()
        return _move_hwnd_to_primary_monitor(int(fg_m) if isinstance(fg_m, int) else 0, user32=user32)

    if op_k in ("close", "quit") and user32 is not None:
        fg_hwnd = user32.GetForegroundWindow()
        blocked, why = is_desktop_or_shell_hwnd(fg_hwnd, user32)
        if blocked:
            return False, f"当前前台已是桌面({why})，已安全拦截关闭操作以防弹出 Windows 关机窗口"
        if is_shutdown_dialog_hwnd(fg_hwnd, user32):
            hotkey_fn(["esc"])
            return False, "检测到 Windows 关机对话框，已按 Esc 取消以防误关机"
        tgt_pid, tgt_proc = _get_hwnd_pid_and_proc(int(fg_hwnd) if isinstance(fg_hwnd, int) else 0, user32=user32)
        hotkey_fn(["alt", "f4"])
        time.sleep(0.22)
        if op_k == "quit":
            if tgt_pid and _is_pid_alive(tgt_pid):
                return _terminate_user_process(tgt_pid, tgt_proc)
            return True, f"window:quit({tgt_proc or 'closed'})"
        # Detect tray-resident processes that hid their window on Alt+F4 while staying alive in background
        if (
            tgt_pid
            and tgt_proc
            and tgt_proc.lower() not in _CRITICAL_SYSTEM_PROCS
            and isinstance(fg_hwnd, int)
            and (not user32.IsWindow(fg_hwnd) or not user32.IsWindowVisible(fg_hwnd))
            and _is_pid_alive(tgt_pid)
        ):
            return True, f"window:close(窗口已关，但进程 {tgt_proc} 仍在后台驻留，可能最小化到托盘；如需彻底退出请用 window_op op=quit)"
        return True, "window:close"

    if op_k in ("maximize", "minimize", "restore", "snap_left", "snap_right") and user32 is not None:
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            blocked, why = is_desktop_or_shell_hwnd(hwnd, user32)
            if blocked:
                return False, f"当前前台为桌面({why})而非应用窗口，请先指定 app 参数（如 window_op(op='{op_k}', app='目标应用')）或先切换到目标窗口"
            if op_k in ("maximize", "minimize", "restore"):
                cmd_map = {"maximize": 3, "minimize": 6, "restore": 9}  # SW_MAXIMIZE / SW_MINIMIZE / SW_RESTORE
                user32.ShowWindow(hwnd, cmd_map[op_k])
                return True, f"window:{op_k}"

    hk_map = {
        "maximize": ["win", "up"],
        "minimize": ["win", "down"],
        "restore": ["win", "down"],
        "close": ["alt", "f4"],
        "quit": ["alt", "f4"],
        "snap_left": ["win", "left"],
        "snap_right": ["win", "right"],
        "switch_prev": ["alt", "tab"],
        "show_desktop": ["win", "d"],
        "task_view": ["win", "tab"],
    }
    hotkey_fn(hk_map[op_k])
    time.sleep(0.08)
    return True, f"window:{op_k}"


def execute_browser_op(
    op: str,
    *,
    url: str = "",
    query: str = "",
    tab_index: int = 0,
    hotkey_fn: Callable[[list[str]], None],
    type_fn: Callable[[str], None],
    open_url_fn: Callable[[str], bool] | None = None,
    prefer_address_bar: bool = False,
) -> tuple[bool, str]:
    op_k = (op or "").strip().lower()
    if op_k not in BROWSER_OPS:
        return False, f"不支持的浏览器操作: {op}"

    if op_k == "goto":
        target = (url or query or "").strip()
        if not target:
            return False, "缺少目标网址"
        if not target.lower().startswith(("https://", "http://")) and re.fullmatch(
            r"(?:[a-z0-9-]+\.)+[a-z]{2,12}(?::\d+)?(?:/\S*)?|\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/\S*)?",
            target,
            re.I,
        ):
            target = ("http://" if re.match(r"^\d{1,3}\.", target) else "https://") + target
        # When a browser is ALREADY foreground, navigate directly in the active browser tab via Ctrl+L
        # so multi-browser systems don't bounce the URL into a different default browser.
        if not prefer_address_bar and target.lower().startswith(("https://", "http://")) and open_url_fn is not None:
            if open_url_fn(target):
                return True, f"browser:goto:{target[:40]}"
        hotkey_fn(["ctrl", "l"])
        time.sleep(0.08)
        hotkey_fn(["ctrl", "a"])
        time.sleep(0.03)
        type_fn(target)
        time.sleep(0.05)
        hotkey_fn(["enter"])
        return True, f"browser:goto:{target[:40]}"

    if op_k == "find":
        q = (query or url or "").strip()
        hotkey_fn(["ctrl", "f"])
        time.sleep(0.08)
        if q:
            hotkey_fn(["ctrl", "a"])
            time.sleep(0.02)
            type_fn(q)
            time.sleep(0.04)
            hotkey_fn(["enter"])
        return True, f"browser:find:{q[:24]}"

    if op_k == "switch_tab":
        idx = max(1, min(9, int(tab_index or 1)))
        hotkey_fn(["ctrl", str(idx)])
        return True, f"browser:tab#{idx}"

    hk_map = {
        "new_tab": ["ctrl", "t"],
        "close_tab": ["ctrl", "w"],
        "reopen_tab": ["ctrl", "shift", "t"],
        "next_tab": ["ctrl", "tab"],
        "prev_tab": ["ctrl", "shift", "tab"],
        "back": ["alt", "left"],
        "forward": ["alt", "right"],
        "refresh": ["f5"],
    }
    hotkey_fn(hk_map[op_k])
    time.sleep(0.08)
    return True, f"browser:{op_k}"


# macOS "packages" are directories that `open` launches or installs instead of showing.
_MAC_PACKAGE_SUFFIXES = (
    ".app", ".appex", ".bundle", ".framework", ".kext", ".plugin", ".pkg", ".mpkg", ".prefpane", ".action",
    ".workflow", ".service", ".qlgenerator", ".saver", ".wdgt", ".xpc", ".scptd",
)


def _is_plain_folder(path: str) -> bool:
    real = os.path.realpath(path)
    return (os.path.isdir(real) and not real.lower().endswith(_MAC_PACKAGE_SUFFIXES)
            and not os.path.isfile(os.path.join(real, "Contents", "Info.plist")))


def _reveal_in_finder(path: str) -> None:
    subprocess.run(["/usr/bin/open", "-R", path], check=True, timeout=4, capture_output=True)


def execute_system_op(
    op: str,
    *,
    value: str = "",
    hotkey_fn: Callable[[list[str]], None],
    send_vk_fn: Callable[[int, bool], None] | None = None,
    startfile_fn: Callable[[str], Any] | None = None,
) -> tuple[bool, str, str]:
    """Execute a high-level Windows system primitive. Returns (ok, detail, extra_note)."""
    op_k = (op or "").strip().lower()
    if op_k not in SYSTEM_OPS:
        return False, f"不支持的系统操作: {op}", ""
    starter = startfile_fn or getattr(os, "startfile", None)

    if op_k == "settings":
        uri = resolve_settings_uri(value)
        if starter is None:
            return False, "当前平台不支持打开 Windows 设置", ""
        starter(uri)
        return True, f"system:settings({uri})", ""

    if op_k == "explorer_path":
        raw_path = (value or "").strip() or os.path.expanduser("~")
        if raw_path.lower() == "shell:appsfolder":
            if sys.platform == "win32":
                subprocess.Popen(["explorer.exe", "shell:AppsFolder"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True, "system:explorer(shell:AppsFolder)", ""
            return False, "当前平台不支持 shell:AppsFolder", ""
        if raw_path.lower().startswith("shell:::"):
            return False, "不支持用 explorer_path 操作虚拟 Shell CLSID，关闭或切换应用请改用 window_op/open_app", ""
        expanded = resolve_artifact_path(raw_path)
        if not os.path.exists(expanded):
            return False, f"路径不存在: {expanded}", ""
        # On macOS `open <path>` runs .command scripts and launches apps, so anything but a folder is only shown.
        if sys.platform == "darwin" and not _is_plain_folder(expanded):
            reveal = getattr(os, "revealfile", None) or _reveal_in_finder  # mac_desktop's version tracks focus.
            try:
                reveal(os.path.abspath(expanded))
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"无法在访达中显示: {exc}", ""
            return True, f"system:explorer_reveal({expanded[:48]})", f"已在访达中显示（未打开或运行）: {expanded}"
        if starter is None:
            return False, "当前平台不支持打开资源管理器", ""
        starter(expanded)
        return True, f"system:explorer({expanded[:48]})", ""

    if op_k == "check_file":
        art = check_file_artifact(value)
        if art["exists"]:
            return True, f"system:check_file(FOUND:{art['size']}B)", f"文件已落盘: {art['path']} ({art['size']} bytes)"
        return True, "system:check_file(MISSING)", f"文件不存在: {art['path']}"

    if op_k == "clipboard_copy":
        hotkey_fn(["ctrl", "c"])
        time.sleep(0.08)
        copied = _get_clipboard_text(300)
        return True, "system:clipboard_copy", f"剪贴板内容: {copied}" if copied else ""

    if op_k == "clipboard_paste":
        if value:
            _set_clipboard_text(value)
            time.sleep(0.04)
        hotkey_fn(["ctrl", "v"])
        return True, "system:clipboard_paste", ""

    if op_k == "clipboard_set":
        if _set_clipboard_text(value):
            return True, f"system:clipboard_set({len(value)} chars)", ""
        return False, "写入剪贴板失败", ""

    if op_k == "clipboard_read":
        txt = _get_clipboard_text(600)
        return True, f"system:clipboard_read({len(txt)} chars)", f"剪贴板内容: {txt or '(空)'}"

    if op_k == "volume_get":
        return get_master_volume_state()

    if op_k == "volume_set":
        pct = parse_volume_percent(value)
        if pct is None:
            return False, f"音量数值无效: {value!r}（请提供 0-100 的整数）", ""
        ok_v, desc_v = set_master_volume_percent(pct)
        return ok_v, desc_v, ""

    vk_map = {
        "volume_up": _VK_VOLUME_UP,
        "volume_down": _VK_VOLUME_DOWN,
        "volume_mute": _VK_VOLUME_MUTE,
        "media_play_pause": _VK_MEDIA_PLAY_PAUSE,
    }
    if op_k in vk_map and send_vk_fn is not None:
        vk = vk_map[op_k]
        repeats = 3 if op_k in ("volume_up", "volume_down") else 1
        for _ in range(repeats):
            send_vk_fn(vk, False)
            time.sleep(0.02)
            send_vk_fn(vk, True)
            time.sleep(0.02)
        return True, f"system:{op_k}", ""

    return False, f"系统操作未完成: {op_k}", ""


def parse_volume_percent(raw: Any) -> int | None:
    """Parse an exact volume level (0..100) from strings like '55', '55%', '55个百分点', or '0.55'."""
    s = str(raw or "").strip()
    if not s:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    if 0.0 < val < 1.0 and "%" not in s and "百分" not in s:
        val *= 100.0
    return max(0, min(100, int(round(val))))


def set_master_volume_percent(pct: int) -> tuple[bool, str]:
    """Set OS master output volume directly to an exact percentage (0..100) with zero external dependencies."""
    level = max(0, min(100, int(pct)))
    if sys.platform == "darwin":
        try:
            subprocess.run(["osascript", "-e", f"set volume output volume {level}"], check=True, timeout=3)
            return True, f"system:volume_set({level}%)"
        except Exception as exc:
            return False, f"设置 macOS 音量失败: {exc}"
    if sys.platform != "win32":
        import shutil

        wpctl = shutil.which("wpctl")
        pactl = shutil.which("pactl")
        cmd = (
            [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", f"{level}%"]
            if wpctl
            else ([pactl, "set-sink-volume", "@DEFAULT_SINK@", f"{level}%"] if pactl else None)
        )
        if not cmd:
            return False, "当前 Linux 环境未找到 wpctl / pactl"
        try:
            subprocess.run(cmd, check=True, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, f"system:volume_set({level}%)"
        except Exception as exc:
            return False, f"设置 Linux 音量失败: {exc}"

    # Pure-stdlib Win32 Core Audio COM: IMMDeviceEnumerator -> IAudioEndpointVolume::SetMasterVolumeLevelScalar
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        ole32 = ctypes.windll.ole32
        ole32.CLSIDFromString.argtypes = [wt.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.c_long
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long

        def _guid(s: str) -> _GUID:
            g = _GUID()
            if ole32.CLSIDFromString(s, ctypes.byref(g)) != 0:
                raise OSError(f"CLSIDFromString failed: {s}")
            return g

        def _vtbl(obj_ptr: ctypes.c_void_p, idx: int, restype: Any, *argtypes: Any):
            vtbl = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
            return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])

        clsid_enum = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        iid_enum = _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        iid_vol = _guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")

        hr_init = ole32.CoInitializeEx(None, 0x2)
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        vol_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(ctypes.byref(clsid_enum), None, 23, ctypes.byref(iid_enum), ctypes.byref(enum_ptr))
            if hr != 0 or not enum_ptr.value:
                return False, f"初始化音频设备枚举器失败 (0x{hr & 0xFFFFFFFF:08X})"
            hr = _vtbl(enum_ptr, 4, ctypes.c_long, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_void_p))(
                enum_ptr, 0, 1, ctypes.byref(dev_ptr)
            )
            if hr != 0 or not dev_ptr.value:
                return False, f"未找到默认音频输出设备 (0x{hr & 0xFFFFFFFF:08X})"
            hr = _vtbl(dev_ptr, 3, ctypes.c_long, ctypes.POINTER(_GUID), wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                dev_ptr, ctypes.byref(iid_vol), 23, None, ctypes.byref(vol_ptr)
            )
            if hr != 0 or not vol_ptr.value:
                return False, f"激活音频端点音量控制失败 (0x{hr & 0xFFFFFFFF:08X})"
            hr = _vtbl(vol_ptr, 7, ctypes.c_long, ctypes.c_float, ctypes.c_void_p)(vol_ptr, float(level) / 100.0, None)
            if hr != 0:
                return False, f"设置主音量失败 (0x{hr & 0xFFFFFFFF:08X})"
            # Unmute master audio automatically when setting a non-zero target volume (vtbl 14 = SetMute)
            if level > 0:
                try:
                    _vtbl(vol_ptr, 14, ctypes.c_long, wt.BOOL, ctypes.c_void_p)(vol_ptr, False, None)
                except Exception:
                    pass
            # Deterministic OS-level readback verification (vtbl 9 = GetMasterVolumeLevelScalar)
            actual_pct = level
            try:
                cur_scalar = ctypes.c_float(0.0)
                if _vtbl(vol_ptr, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(vol_ptr, ctypes.byref(cur_scalar)) == 0:
                    actual_pct = max(0, min(100, int(round(float(cur_scalar.value) * 100.0))))
            except Exception:
                pass
            return True, f"system:volume_set({level}%, verified={actual_pct}%)"
        finally:
            for ptr in (vol_ptr, dev_ptr, enum_ptr):
                if ptr.value:
                    try:
                        _vtbl(ptr, 2, wt.ULONG)(ptr)
                    except Exception:
                        pass
            if hr_init in (0, 1):
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass
    except Exception as exc:
        return False, f"设置 Windows 音量异常: {exc}"


def get_master_volume_state() -> tuple[bool, str, str]:
    """Read current OS master output volume (%) and mute state without clicking any GUI tray icon."""
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["osascript", "-e", "output volume of (get volume settings) & \",\" & output muted of (get volume settings)"],
                capture_output=True, text=True, check=True, timeout=3,
            )
            parts = [p.strip() for p in (r.stdout or "").split(",")]
            pct = max(0, min(100, int(parts[0]))) if parts and parts[0].isdigit() else 0
            muted = len(parts) > 1 and parts[1].lower() == "true"
            note = f"当前系统音量 {pct}%（{'已静音' if muted else '未静音'}）"
            return True, f"system:volume_get({pct}%, muted={muted})", note
        except Exception as exc:
            return False, f"读取 macOS 音量失败: {exc}", ""
    if sys.platform != "win32":
        import shutil

        wpctl = shutil.which("wpctl")
        pactl = shutil.which("pactl")
        try:
            if wpctl:
                r = subprocess.run([wpctl, "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, check=True, timeout=3)
                m = re.search(r"([0-9]+(?:\.[0-9]+)?)", r.stdout or "")
                pct = max(0, min(100, int(round(float(m.group(1)) * 100)))) if m else 0
                muted = "MUTED" in (r.stdout or "").upper()
                return True, f"system:volume_get({pct}%, muted={muted})", f"当前系统音量 {pct}%（{'已静音' if muted else '未静音'}）"
            if pactl:
                r = subprocess.run([pactl, "get-sink-volume", "@DEFAULT_SINK@"], capture_output=True, text=True, check=True, timeout=3)
                m = re.search(r"(\d+)%", r.stdout or "")
                pct = max(0, min(100, int(m.group(1)))) if m else 0
                return True, f"system:volume_get({pct}%)", f"当前系统音量 {pct}%"
            return False, "当前 Linux 环境未找到 wpctl / pactl", ""
        except Exception as exc:
            return False, f"读取 Linux 音量失败: {exc}", ""

    try:
        import ctypes
        import ctypes.wintypes as wt

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

        ole32 = ctypes.windll.ole32
        ole32.CLSIDFromString.argtypes = [wt.LPCWSTR, ctypes.POINTER(_GUID)]
        ole32.CLSIDFromString.restype = ctypes.c_long
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID), ctypes.c_void_p, wt.DWORD, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long

        def _guid(s: str) -> _GUID:
            g = _GUID()
            if ole32.CLSIDFromString(s, ctypes.byref(g)) != 0:
                raise OSError(f"CLSIDFromString failed: {s}")
            return g

        def _vtbl(obj_ptr: ctypes.c_void_p, idx: int, restype: Any, *argtypes: Any):
            vtbl = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
            return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])

        clsid_enum = _guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        iid_enum = _guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        iid_vol = _guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")

        hr_init = ole32.CoInitializeEx(None, 0x2)
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        vol_ptr = ctypes.c_void_p()
        try:
            hr = ole32.CoCreateInstance(ctypes.byref(clsid_enum), None, 23, ctypes.byref(iid_enum), ctypes.byref(enum_ptr))
            if hr != 0 or not enum_ptr.value:
                return False, f"初始化音频设备枚举器失败 (0x{hr & 0xFFFFFFFF:08X})", ""
            hr = _vtbl(enum_ptr, 4, ctypes.c_long, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_void_p))(
                enum_ptr, 0, 1, ctypes.byref(dev_ptr)
            )
            if hr != 0 or not dev_ptr.value:
                return False, f"未找到默认音频输出设备 (0x{hr & 0xFFFFFFFF:08X})", ""
            hr = _vtbl(dev_ptr, 3, ctypes.c_long, ctypes.POINTER(_GUID), wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                dev_ptr, ctypes.byref(iid_vol), 23, None, ctypes.byref(vol_ptr)
            )
            if hr != 0 or not vol_ptr.value:
                return False, f"激活音频端点音量控制失败 (0x{hr & 0xFFFFFFFF:08X})", ""
            cur_scalar = ctypes.c_float(0.0)
            hr = _vtbl(vol_ptr, 9, ctypes.c_long, ctypes.POINTER(ctypes.c_float))(vol_ptr, ctypes.byref(cur_scalar))
            if hr != 0:
                return False, f"读取主音量失败 (0x{hr & 0xFFFFFFFF:08X})", ""
            pct = max(0, min(100, int(round(float(cur_scalar.value) * 100.0))))
            muted = False
            try:
                m_val = wt.BOOL(0)
                if _vtbl(vol_ptr, 15, ctypes.c_long, ctypes.POINTER(wt.BOOL))(vol_ptr, ctypes.byref(m_val)) == 0:
                    muted = bool(m_val.value)
            except Exception:
                pass
            note = f"当前系统音量 {pct}%（{'已静音' if muted else '未静音'}）"
            return True, f"system:volume_get({pct}%, muted={muted})", note
        finally:
            for ptr in (vol_ptr, dev_ptr, enum_ptr):
                if ptr.value:
                    try:
                        _vtbl(ptr, 2, wt.ULONG)(ptr)
                    except Exception:
                        pass
            if hr_init in (0, 1):
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass
    except Exception as exc:
        return False, f"读取 Windows 音量异常: {exc}", ""
