"""Local desktop shortcuts and installed application launches."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

if __package__:
    from .app_catalog import LaunchResult, installed_apps, prewarm_app_catalog
    from .launch_intent import (
        is_app_name, parse_launch_goal, parse_open_request, resolve_web_search, resolve_web_site,
    )
    from .win_os_interface import set_master_volume_percent
else:
    from app_catalog import LaunchResult, installed_apps, prewarm_app_catalog
    from launch_intent import (
        is_app_name, parse_launch_goal, parse_open_request, resolve_web_search, resolve_web_site,
    )
    from win_os_interface import set_master_volume_percent

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_LINUX = not IS_WIN and not IS_MAC

if IS_MAC:
    if __package__:
        from . import mac_desktop as mac
    else:
        import mac_desktop as mac
    user32 = None
elif IS_WIN:
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
else:
    user32 = None
    if __package__:
        from . import linux_x11 as _lx
    else:
        import linux_x11 as _lx

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_KEYUP = 0x0002

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_SNAPSHOT = 0x2C

FAST_APP_MAP: dict[str, list[str] | str] = {
    "notepad": ["notepad.exe"],
    "记事本": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "计算器": ["calc.exe"],
    "msedge": "msedge.exe",
    "edge": "msedge.exe",
    "浏览器": "msedge.exe",
    "chrome": "chrome.exe",
    "clome": "chrome.exe",
    "chrome浏览器": "chrome.exe",
    "谷歌浏览器": "chrome.exe",
    "explorer": ["explorer.exe"],
    "文件管理器": ["explorer.exe"],
    "资源管理器": ["explorer.exe"],
    "我的电脑": ["explorer.exe"],
    "cmd": ["cmd.exe"],
    "命令提示符": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "终端": ["powershell.exe"],
    "settings": "ms-settings:",
    "设置": "ms-settings:",
    "系统设置": "ms-settings:",
    "control": ["control.exe"],
    "control panel": ["control.exe"],
    "控制面板": ["control.exe"],
    "taskmgr": ["taskmgr.exe"],
    "任务管理器": ["taskmgr.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "画图": ["mspaint.exe"],
    "画图软件": ["mspaint.exe"],
}

LINUX_APP_CANDIDATES: dict[str, tuple[list[str], ...]] = {
    "notepad": (["gnome-text-editor"], ["gedit"], ["mousepad"], ["kate"]),
    "记事本": (["gnome-text-editor"], ["gedit"], ["mousepad"], ["kate"]),
    "calc": (["gnome-calculator"], ["kcalc"], ["galculator"]),
    "calculator": (["gnome-calculator"], ["kcalc"], ["galculator"]),
    "计算器": (["gnome-calculator"], ["kcalc"], ["galculator"]),
    "msedge": (["microsoft-edge"], ["google-chrome"], ["chromium"], ["firefox"]),
    "edge": (["microsoft-edge"], ["google-chrome"], ["chromium"], ["firefox"]),
    "浏览器": (["google-chrome"], ["chromium"], ["firefox"]),
    "chrome": (["google-chrome"], ["chromium"], ["firefox"]),
    "谷歌浏览器": (["google-chrome"], ["chromium"], ["firefox"]),
    "firefox": (["firefox"],),
    "explorer": (["nautilus"], ["thunar"], ["dolphin"]),
    "文件管理器": (["nautilus"], ["thunar"], ["dolphin"]),
    "资源管理器": (["nautilus"], ["thunar"], ["dolphin"]),
    "我的电脑": (["nautilus"], ["thunar"], ["dolphin"]),
    "cmd": (["gnome-terminal"], ["xterm"], ["konsole"]),
    "命令提示符": (["gnome-terminal"], ["xterm"], ["konsole"]),
    "powershell": (["gnome-terminal"], ["xterm"], ["konsole"]),
    "terminal": (["gnome-terminal"], ["xterm"], ["konsole"]),
    "终端": (["gnome-terminal"], ["xterm"], ["konsole"]),
    "code": (["code"],),
    "vscode": (["code"],),
    "settings": (["gnome-control-center"],),
    "设置": (["gnome-control-center"],),
    "系统设置": (["gnome-control-center"],),
    "control panel": (["gnome-control-center"],),
    "控制面板": (["gnome-control-center"],),
    "taskmgr": (["gnome-system-monitor"], ["htop"]),
    "任务管理器": (["gnome-system-monitor"],),
}

VK_MAP: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11,
    "alt": 0x12, "esc": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "delete": 0x2E, "win": 0x5B, "f4": 0x73, "f5": 0x74, "f11": 0x7A,
    "vol_mute": VK_VOLUME_MUTE, "vol_down": VK_VOLUME_DOWN, "vol_up": VK_VOLUME_UP,
    "media_play": VK_MEDIA_PLAY_PAUSE, "prtsc": VK_SNAPSHOT,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK_MAP[_c] = ord(_c.upper())


if IS_WIN:
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

    class _UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("union", _UNION)]


def _linux_audio_cmd(action: str) -> bool:
    wpctl = shutil.which("wpctl")
    pactl = shutil.which("pactl")
    if action == "mute":
        cmd = [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"] if wpctl else ([pactl, "set-sink-mute", "@DEFAULT_SINK@", "toggle"] if pactl else None)
    elif action == "up":
        cmd = [wpctl, "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"] if wpctl else ([pactl, "set-sink-volume", "@DEFAULT_SINK@", "+10%"] if pactl else None)
    elif action == "down":
        cmd = [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", "10%-"] if wpctl else ([pactl, "set-sink-volume", "@DEFAULT_SINK@", "-10%"] if pactl else None)
    else:
        cmd = None
    if cmd:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    return False


def _tap_vk(vk: int, repeat: int = 1) -> None:
    if IS_LINUX:
        if vk == VK_VOLUME_MUTE and _linux_audio_cmd("mute"):
            return
        if vk == VK_VOLUME_UP and _linux_audio_cmd("up"):
            return
        if vk == VK_VOLUME_DOWN and _linux_audio_cmd("down"):
            return
        name_map = {
            VK_VOLUME_MUTE: "vol_mute",
            VK_VOLUME_UP: "vol_up",
            VK_VOLUME_DOWN: "vol_down",
            VK_MEDIA_PLAY_PAUSE: "media_play",
        }
        kname = name_map.get(vk)
        if kname:
            for _ in range(repeat):
                _lx.press_hotkey([kname])
        return
    for _ in range(repeat):
        arr = (_INPUT * 2)(
            _INPUT(type=INPUT_KEYBOARD, union=_UNION(ki=_KEYBDINPUT(vk, 0, 0, 0, 0))),
            _INPUT(type=INPUT_KEYBOARD, union=_UNION(ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0))),
        )
        user32.SendInput(2, arr, ctypes.sizeof(_INPUT))
        if repeat > 1:
            time.sleep(0.015)


def _hotkey(keys: list[str]) -> None:
    if IS_LINUX:
        _lx.press_hotkey(keys)
        return
    vks = [VK_MAP[k] for k in keys if k in VK_MAP]
    if not vks:
        return
    for vk in vks:
        inp = _INPUT(type=INPUT_KEYBOARD, union=_UNION(ki=_KEYBDINPUT(vk, 0, 0, 0, 0)))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        time.sleep(0.008)
    time.sleep(0.015)
    for vk in reversed(vks):
        inp = _INPUT(type=INPUT_KEYBOARD, union=_UNION(ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0)))
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        time.sleep(0.008)


def _scroll(dy: int) -> None:
    if IS_LINUX:
        _lx.send_scroll(dy)
        return
    inp = _INPUT(type=INPUT_MOUSE, union=_UNION(mi=_MOUSEINPUT(0, 0, ctypes.c_uint32(dy).value, MOUSEEVENTF_WHEEL, 0, 0)))
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


if sys.platform == "darwin":
    FAST_APP_MAP, _tap_vk, _hotkey, _scroll = mac.FAST_APP_MAP, mac.tap_vk, mac.press_hotkey, mac.scroll


def _launch_linux_desktop_app(spec: str) -> bool:
    """Resolve Ubuntu .desktop launchers (ignoring NoDisplay=true) or hyphenated binaries."""
    import shlex
    from pathlib import Path

    norm = re.sub(r"[\s\-_\.]+", "", spec.strip().lower())
    if not norm:
        return False
    desktop_dirs = (
        Path.home() / ".local/share/applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/snapd/desktop/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    )
    gtk_launch = shutil.which("gtk-launch")
    best_desktop: Path | None = None
    best_exec: str = ""
    for d in desktop_dirs:
        if not d.is_dir():
            continue
        for df in d.glob("*.desktop"):
            stem_norm = re.sub(r"[\s\-_\.]+", "", df.stem.lower())
            matched = norm == stem_norm or norm in stem_norm
            exec_line = ""
            no_display = False
            try:
                for line in df.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.strip().lower() == "nodisplay=true":
                        no_display = True
                        break
                    if line.startswith(("Name=", "Name[zh_CN]=", "GenericName=")):
                        val_norm = re.sub(r"[\s\-_\.]+", "", line.split("=", 1)[1].strip().lower())
                        if norm == val_norm or (len(norm) >= 3 and norm in val_norm):
                            matched = True
                    elif line.startswith("Exec=") and not exec_line:
                        exec_line = line.split("=", 1)[1].strip()
                        bin_base = os.path.basename(exec_line.split()[0].strip('"\''))
                        bin_norm = re.sub(r"[\s\-_\.]+", "", bin_base.lower())
                        if norm == bin_norm or (len(norm) >= 3 and norm in bin_norm):
                            matched = True
            except OSError:
                continue
            if no_display:
                continue
            if matched:
                best_desktop = df
                best_exec = exec_line
                if norm == stem_norm:
                    break
        if best_desktop is not None:
            break

    if best_desktop is not None:
        if gtk_launch:
            subprocess.Popen([gtk_launch, best_desktop.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if best_exec:
            parts = [p for p in shlex.split(best_exec) if not p.startswith("%")]
            if parts and shutil.which(parts[0]):
                subprocess.Popen(parts, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True

    for pdir in os.environ.get("PATH", "").split(os.pathsep):
        if not pdir or not os.path.isdir(pdir):
            continue
        try:
            for entry in os.listdir(pdir):
                if re.sub(r"[\s\-_\.]+", "", entry.lower()) == norm:
                    full = os.path.join(pdir, entry)
                    if os.path.isfile(full) and os.access(full, os.X_OK):
                        subprocess.Popen([full], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return True
        except OSError:
            continue
    return False


def launch_known_app(spec: str) -> bool:
    """Handle fixed aliases and explicit web navigation; never accept arbitrary URI schemes."""
    key = spec.strip().lower()
    target = FAST_APP_MAP.get(key)
    if key.startswith(("https://", "http://")):
        try:
            url = urlsplit(key)
            if not url.hostname or url.username is not None or any(c.isspace() for c in key):
                return False
        except ValueError:
            return False
        target = spec.strip()
        if IS_LINUX:
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            return False
    elif IS_LINUX:
        for argv in LINUX_APP_CANDIDATES.get(key, ()):
            if shutil.which(argv[0]):
                subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
        return _launch_linux_desktop_app(spec)
    if target is None:
        return False
    if isinstance(target, str):
        os.startfile(target)
    else:
        subprocess.Popen(target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def launch_local_app(name: str) -> LaunchResult:
    """Launch mapped OS built-in apps, installed Start Menu / Taskbar / Desktop apps, or well-known site aliases."""
    name = name.strip()
    if not is_app_name(name):
        return LaunchResult("blocked", "")
    low = name.lower()
    if low in (LINUX_APP_CANDIDATES if IS_LINUX else FAST_APP_MAP):
        try:
            if launch_known_app(name):
                return LaunchResult("launched", name)
        except (OSError, ValueError):
            # Fall through to installed Start Menu catalog & generic OS category fallback below!
            pass
    res = installed_apps.launch(name)
    if res.status == "launched":
        return res
    # Generic OS browser category fallback (opens the system's default HTTP browser when Edge/Chrome alias isn't on PATH)
    if low in ("浏览器", "browser", "默认浏览器", "网页浏览器"):
        for fallback_name in ("Microsoft Edge", "Google Chrome", "Firefox"):
            r_fb = installed_apps.launch(fallback_name)
            if r_fb.status == "launched":
                return r_fb
        try:
            if launch_known_app("https://www.bing.com"):
                return LaunchResult("launched", name)
        except (OSError, ValueError):
            pass
    site_url = resolve_web_site(name)
    if site_url:
        try:
            if launch_known_app(site_url):
                return LaunchResult("launched", name)
        except (OSError, ValueError):
            return LaunchResult("failed", name)
    return res


@dataclass
class ShortcutResult:
    matched: bool
    label: str = ""
    speak: str = ""
    elapsed_ms: float = 0.0
    launch: LaunchResult | None = None


# Strip polite wake prefixes so "QwenDive 帮我打开计算器" matches cleanly!
_PREFIX_RE = re.compile(
    r"^(?:hey\s*)?(?:qwendive|skydive|千跃|问跃|天问|小云|助手|请|麻烦|帮我|给我|帮忙|能不能|可以|把|一下)+\s*",
    re.I,
)
_SUFFIX_RE = re.compile(r"(?:吧|啊|呀|一下|好吗|行吗|谢谢|了)+$")


def _normalize_cmd(text: str) -> str:
    s = re.sub(r"[\s，。！？、,.!?;；：:]+", "", text.strip()).lower()
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX_RE.sub("", s)
        s = _SUFFIX_RE.sub("", s)
    return s


def try_execute_local_shortcut(text: str, annotate_only: bool = False) -> ShortcutResult:
    """Handle simple local actions and direct website/search launches; leave compound visual tasks to the gateway."""
    if annotate_only:
        return ShortcutResult(matched=False)

    t0 = time.perf_counter()
    raw = text.strip()

    # 1. Instant direct web search ("打开B站搜索何子桥" / "搜索何子桥，打开B站" / "百度搜XXX")
    ws = resolve_web_search(raw)
    if ws is not None:
        site_label, q, url, has_followup = ws
        if not has_followup:
            try:
                if launch_known_app(url):
                    return ShortcutResult(
                        True,
                        f"{site_label}搜索:{q}",
                        f"已打开{site_label}搜{q[:10]}。",
                        (time.perf_counter() - t0) * 1000.0,
                    )
            except (OSError, ValueError):
                pass

    # 1.5. Desktop / exact-volume shortcuts MUST precede generic `parse_open_request`
    # so "打开桌面" switches to Desktop (Win+D) instead of fuzzy-matching "远程桌面连接"!
    cmd_pre = _normalize_cmd(raw)
    if cmd_pre in ("打开桌面", "回到桌面", "显示桌面", "返回桌面"):
        _hotkey(["win", "d"])
        return ShortcutResult(True, "本地快捷键:显示桌面", "已回到桌面。", (time.perf_counter() - t0) * 1000.0)
    m_vol = re.fullmatch(
        r"(?:把)?(?:声音|音量)?(?:开到|调到|设为|设置为|调至|设到)(\d{1,3})(?:%|％|个百分点|百分点|度)?",
        cmd_pre,
    )
    if m_vol:
        pct = max(0, min(100, int(m_vol.group(1))))
        ok_v, _desc_v = set_master_volume_percent(pct)
        if ok_v:
            return ShortcutResult(True, f"音量->{pct}%", f"已将音量调到{pct}%。", (time.perf_counter() - t0) * 1000.0)

    # 2. Local app or well-known website launch ("打开计算器" / "打开B站")
    # If not found locally, return matched=False so the gateway VLM can still handle it!
    name = parse_open_request(raw)
    if name:
        result = launch_local_app(name)
        if result.status == "launched":
            return ShortcutResult(
                True,
                f"启动:{result.name}",
                f"已打开{result.name}。",
                (time.perf_counter() - t0) * 1000.0,
                result,
            )
        return ShortcutResult(matched=False)

    cmd = _normalize_cmd(raw)
    if not cmd or len(cmd) > 28:
        return ShortcutResult(matched=False)

    # Volume & media controls
    if cmd in ("静音", "取消静音", "声音关掉", "关声音", "静音电脑"):
        _tap_vk(VK_VOLUME_MUTE)
        return ShortcutResult(True, "切换静音", "已切换静音。", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("音量调大", "声音大一点", "大声点", "调大音量", "声音放大", "加音量"):
        _tap_vk(VK_VOLUME_UP, repeat=5)
        return ShortcutResult(True, "音量+10%", "音量调大了。", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("音量调小", "声音小一点", "小声点", "调小音量", "声音放小", "减音量"):
        _tap_vk(VK_VOLUME_DOWN, repeat=5)
        return ShortcutResult(True, "音量-10%", "音量调小了。", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("暂停播放", "继续播放", "播放暂停"):
        _tap_vk(VK_MEDIA_PLAY_PAUSE)
        return ShortcutResult(True, "播放/暂停", "好的。", (time.perf_counter() - t0) * 1000.0)

    # Scrolling
    if cmd in ("往下滑", "向下滚动", "往下滚", "下一页", "往下翻"):
        _scroll(-540)
        return ShortcutResult(True, "向下滚动", "", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("往上滑", "向上滚动", "往上滚", "上一页", "往上翻"):
        _scroll(540)
        return ShortcutResult(True, "向上滚动", "", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("滑到底部", "滚到底部", "去最下面"):
        _hotkey(["end"])
        return ShortcutResult(True, "跳到底部", "", (time.perf_counter() - t0) * 1000.0)
    if cmd in ("回到顶部", "滚到顶部", "去最上面"):
        _hotkey(["home"])
        return ShortcutResult(True, "回到顶部", "", (time.perf_counter() - t0) * 1000.0)

    # Instant editing / window hotkeys
    hotkeys: dict[str, tuple[list[str], str, str]] = {
        "复制": (["ctrl", "c"], "复制", ""),
        "粘贴": (["ctrl", "v"], "粘贴", ""),
        "剪切": (["ctrl", "x"], "剪切", ""),
        "全选": (["ctrl", "a"], "全选", ""),
        "撤销": (["ctrl", "z"], "撤销", ""),
        "撤回": (["ctrl", "z"], "撤销", ""),
        "保存": (["ctrl", "s"], "保存", "已保存。"),
        "刷新": (["f5"], "刷新", ""),
        "刷新页面": (["ctrl", "r"], "刷新页面", ""),
        "全屏": (["f11"], "切换全屏", ""),
        "退出全屏": (["f11"], "退出全屏", ""),
        "回到桌面": (["win", "d"], "显示桌面", "已回到桌面。"),
        "显示桌面": (["win", "d"], "显示桌面", "已回到桌面。"),
        "切换窗口": (["alt", "tab"], "切换窗口", ""),
        "上一个窗口": (["alt", "tab"], "切换窗口", ""),
        "关闭标签页": (["ctrl", "w"], "关闭标签页", ""),
        "新建标签页": (["ctrl", "t"], "新建标签页", ""),
        "恢复标签页": (["ctrl", "shift", "t"], "恢复标签页", "已恢复刚关的标签页。"),
        "截屏": (["win", "shift", "s"], "系统截图", "已打开截图工具。"),
        "截图": (["win", "shift", "s"], "系统截图", "已打开截图工具。"),
    }
    if cmd in hotkeys:
        ks, lbl, spk = hotkeys[cmd]
        _hotkey(ks)
        return ShortcutResult(True, f"本地快捷键:{lbl}", spk, (time.perf_counter() - t0) * 1000.0)

    return ShortcutResult(matched=False)
