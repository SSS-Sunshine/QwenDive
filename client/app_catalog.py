"""Read the Windows Start menu's AppsFolder in the background, keeping it local."""
from __future__ import annotations

import ntpath
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

if __package__:
    from .launch_intent import is_app_name
else:
    from launch_intent import is_app_name


_MENU = "应用程序文件夹" if sys.platform == "darwin" else "开始菜单"


@dataclass(frozen=True)
class LaunchResult:
    status: str
    name: str
    candidates: tuple[str, ...] = ()

    @property
    def message(self) -> str:
        if self.status == "ambiguous":
            if self.candidates == (self.name,):
                return f"找到多个同名的{self.name}，请在{_MENU}中选择。"
            return f"找到相似应用 {'、'.join(self.candidates)}。请说“打开”加完整名称。"
        return {
            "launched": f"已请求启动{self.name}。",
            "not_found": f"{_MENU}中没找到{self.name}。请核对应用名称。",
            "unavailable": f"暂时无法读取{_MENU}，请稍后重试。",
            "blocked": "请只提供本机应用名称。",
            "failed": f"未能启动{self.name}，请检查应用是否仍可用。",
        }[self.status]


@dataclass(frozen=True)
class AppEntry:
    name: str
    target: str
    source: str = "start_menu"  # "start_menu" | "taskbar" | "desktop"


_SHORTCUT_SUFFIX_RE = re.compile(
    r"(?:\s*[-–—]\s*(?:快捷方式|shortcut|ショートカット)|\s+(?:快捷方式|shortcut))(?:\s*\(\d+\))?$",
    re.I,
)
_GENERIC_EXE_STEMS = frozenset({
    "app", "application", "bin", "browser", "client", "desktop", "editor", "gui",
    "helper", "host", "index", "launch", "launcher", "loader", "main", "player",
    "program", "run", "runner", "service", "start", "starter", "stub", "tool",
    "update", "updater", "viewer", "win", "window",
})


def _strip_shortcut_suffix(name: str) -> str:
    """Strip standard OS shortcut suffixes (`- 快捷方式`, `- Shortcut`, `(2)`) without altering real names."""
    cleaned = _SHORTCUT_SUFFIX_RE.sub("", (name or "").strip()).strip()
    return cleaned or (name or "").strip()
_PACKAGE_ID = re.compile(r"[a-zA-Z0-9._-]+![a-zA-Z0-9._-]+")
_EXCLUDED_EXE = re.compile(
    r"install|setup|unins|update|upgrade|repair|^(?:cmd|powershell|pwsh|wscript|cscript|"
    r"rundll32|regsvr32|mshta|msiexec)\.exe$", re.I,
)


def _registered_app(name: str, app_id: str, package: str, target: str, args: str) -> AppEntry | None:
    # Only accept Shell-registered packaged apps or argument-free local executables.
    # Do not run arbitrary .lnk / .url files, protocol handlers or shortcut arguments.
    if not is_app_name(name) or args:
        return None
    if package:
        if _PACKAGE_ID.fullmatch(app_id) and app_id.startswith(package + "!"):
            return AppEntry(name, "shell:AppsFolder\\" + app_id)
    elif (re.fullmatch(r'[a-zA-Z]:\\[^:*?"<>|]+\.exe', target, re.I)
          and not _EXCLUDED_EXE.search(ntpath.basename(target))):
        return AppEntry(name, target)
    return None


def _read_mac_apps() -> tuple[AppEntry, ...]:
    if __package__:
        from .mac_desktop import native
    else:
        from mac_desktop import native
    # The Finder name follows the system language, so 计算器 and Calculator both match.
    names = {(name.removesuffix(".app"), path) for shown, path in native("apps")
             for name in (shown, os.path.basename(path))}
    return tuple(AppEntry(name, path) for name, path in sorted(names)
                 if is_app_name(name) and not _EXCLUDED_EXE.search(name))


def _read_shortcut_dirs(shell: Any) -> list[AppEntry]:
    """Safely index argument-free local `.exe` shortcuts pinned on Taskbar or Desktop.

    Passes every resolved shortcut target through `_registered_app()` so `.url`, scripts,
    installers, shells, and shortcuts with custom arguments are strictly rejected.
    """
    dirs: list[tuple[str, str]] = []
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        dirs.append((os.path.join(appdata, r"Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar"), "taskbar"))
    home = os.path.expanduser("~")
    if home:
        dirs.append((os.path.join(home, "Desktop"), "desktop"))
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
                if os.path.normcase(buf.value) != os.path.normcase(os.path.join(home, "Desktop")):
                    dirs.append((buf.value, "desktop"))
        except Exception:
            pass
    pub = os.environ.get("PUBLIC", "")
    if pub:
        dirs.append((os.path.join(pub, "Desktop"), "desktop"))

    out: list[AppEntry] = []
    for d, src_kind in dirs:
        if not d or not os.path.isdir(d):
            continue
        try:
            folder = shell.NameSpace(d)
            if folder is None:
                continue
            for item in folder.Items():
                try:
                    if not str(item.Path or "").lower().endswith(".lnk"):
                        continue
                    link = item.GetLink
                    target = str(getattr(link, "Path", "") or "")
                    args = str(getattr(link, "Arguments", "") or "").strip()
                    raw_name = re.sub(r"\.lnk$", "", str(item.Name or ""), flags=re.I).strip()
                    name = _strip_shortcut_suffix(raw_name)
                    entry = _registered_app(name, "", "", target, args)
                    if entry:
                        out.append(AppEntry(entry.name, entry.target, source=src_kind))
                except Exception:
                    continue
        except Exception:
            continue
    return out


def _read_apps() -> tuple[AppEntry, ...]:
    if sys.platform == "darwin":
        return _read_mac_apps()
    import comtypes.client

    comtypes.CoInitialize()
    try:
        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        folder = shell.NameSpace("shell:AppsFolder")
        apps: list[AppEntry] = []
        seen: set[tuple[str, str]] = set()
        # Index Taskbar pinned & Desktop `.lnk` launchers FIRST so user's pinned apps rank highest in hints!
        for entry in _read_shortcut_dirs(shell):
            sig = (_key(entry.name), entry.target.casefold())
            if sig not in seen:
                seen.add(sig)
                apps.append(entry)
        for item in folder.Items():
            try:
                entry = _registered_app(
                    item.Name, item.Path or "",
                    item.ExtendedProperty("System.AppUserModel.PackageFamilyName") or "",
                    item.ExtendedProperty("System.Link.TargetParsingPath") or "",
                    item.ExtendedProperty("System.Link.Arguments") or "",
                )
                if entry:
                    sig = (_key(entry.name), entry.target.casefold())
                    if sig not in seen:
                        seen.add(sig)
                        apps.append(entry)
            except (OSError, AttributeError, TypeError, comtypes.COMError):
                continue  # A broken shortcut must not hide the other applications.
        return tuple(apps)
    finally:
        comtypes.CoUninitialize()


def _key(name: str) -> str:
    base = _strip_shortcut_suffix(unicodedata.normalize("NFKC", name))
    return re.sub(r"[\s._·-]+", "", base.casefold())


def _uwp_package_tokens(target: str) -> set[str]:
    """Extract language-independent product tokens from UWP/Store `shell:AppsFolder\\...` IDs.

    Works uniformly across ALL Windows display languages (e.g. `Microsoft.WindowsCalculator_...!App`
    -> `{"windowscalculator", "calculator"}`, `Microsoft.WindowsNotepad_...!App` -> `{"windowsnotepad", "notepad"}`)
    without any per-language synonym table.
    """
    if not target or not target.startswith("shell:AppsFolder\\"):
        return set()
    body = target[len("shell:AppsFolder\\"):]
    pkg_part, _, app_part = body.partition("!")
    # Strip trailing Microsoft Store publisher hash (`_8wekyb3d8bbwe`)
    pkg_clean = re.sub(r"_[a-z0-9]{10,16}$", "", pkg_part, flags=re.I)
    tokens: set[str] = set()
    for raw in (pkg_clean, app_part):
        for seg in re.split(r"[._\-]+", raw):
            seg_low = seg.strip().lower()
            if len(seg_low) < 3 or seg_low in ("microsoft", "windows", "app", "desktop", "client", "uwp", "store"):
                continue
            tokens.add(seg_low)
            if seg_low.startswith("windows") and len(seg_low) > 9:
                tokens.add(seg_low[len("windows"):])
    return tokens


def _exe_stem_key(target: str) -> str:
    """Return normalized executable stem for local `.exe` targets (excluding generic stems like `launcher`)."""
    if not target or target.startswith(("shell:AppsFolder\\", "/")):
        return ""
    base = ntpath.basename(target)
    if not base.lower().endswith(".exe"):
        return ""
    stem = _key(ntpath.splitext(base)[0])
    if len(stem) < 2 or stem in _GENERIC_EXE_STEMS:
        return ""
    return stem


def _phonetic_en(s: str) -> str:
    """General English phonetic normalizer for ASR consonant confusions (v/w, ph/f, c/k/q, z/s, double letters)."""
    ascii_only = re.sub(r"[^a-z0-9]", "", s.lower())
    if not ascii_only:
        return ""
    p = ascii_only.replace("ph", "f").replace("ck", "k").replace("w", "v").replace("q", "k").replace("c", "k").replace("z", "s")
    return re.sub(r"(.)\1+", r"\1", p)


def _is_ordered_subseq(short: str, long: str) -> bool:
    if len(short) < 3 or len(short) > len(long):
        return False
    it = iter(long)
    return all(ch in it for ch in short)


def _suggest(query: str, apps: tuple[AppEntry, ...], *, limit: int = 3) -> tuple[str, ...]:
    scores: dict[str, float] = {}
    q_ph = _phonetic_en(query)
    q_cjk = "".join(ch for ch in query if "\u4e00" <= ch <= "\u9fff")
    for app in apps:
        label = _key(app.name)
        score = SequenceMatcher(None, query, label, autojunk=False).ratio()
        if len(query) >= 2 and (query in label or label in query):
            score = max(score, 0.72)
        # General 2-char CJK homophone/ASR-slip boost (e.g. "豆宝" -> "豆包"):
        # exact same length 2 and sharing first CJK character ranks into candidates cleanly.
        if q_cjk and len(q_cjk) == 2 and len(label) == 2 and label[0] == q_cjk[0]:
            score = max(score, 0.62)
        if q_ph and len(q_ph) >= 3:
            l_ph = _phonetic_en(label)
            if l_ph:
                ph_ratio = SequenceMatcher(None, q_ph, l_ph, autojunk=False).ratio()
                if ph_ratio >= 0.65:
                    score = max(score, ph_ratio)
                elif _is_ordered_subseq(q_ph, l_ph) and len(q_ph) / max(1, len(l_ph)) >= 0.45:
                    score = max(score, 0.64)
        if score >= 0.6:
            prev = scores.get(app.name, 0.0)
            if score > prev:
                scores[app.name] = score
    return tuple(sorted(scores, key=scores.get, reverse=True)[:limit])


class AppCatalog:
    """Serve immutable snapshots. Never block the speech worker on Shell COM."""

    def __init__(self) -> None:
        self._apps: tuple[AppEntry, ...] | None = None
        self._lock = threading.Lock()
        self._loading = False
        self._refresh_at = 0.0

    def prewarm(self) -> None:
        with self._lock:
            if self._loading or time.monotonic() < self._refresh_at:
                return
            self._loading = True
            threading.Thread(target=self._refresh, name="StartMenuIndex", daemon=True).start()

    def _refresh(self) -> None:
        try:
            apps = _read_apps()
        except Exception:
            # Missing COM support or a locked-down desktop. Never fall through to web search.
            apps = None
        with self._lock:
            self._apps = apps
            self._refresh_at = time.monotonic() + (300 if apps is not None else 10)
            self._loading = False

    def catalog_hints(self, query: str = "", *, limit: int = 20) -> list[str]:
        """Return grounded installed-app names on this PC (fuzzy/phonetic hits + Taskbar/Desktop shortcuts) for VLM reasoning."""
        apps = self._apps
        if not apps:
            return []
        seen: set[str] = set()
        out: list[str] = []

        def _add(n: str) -> None:
            k = _key(n)
            if n and k not in seen and len(out) < limit:
                seen.add(k)
                out.append(n)

        q_key = _key(query)
        if q_key:
            for cand in _suggest(q_key, apps, limit=min(8, limit)):
                _add(cand)
        for src_prio in ("taskbar", "desktop", "start_menu"):
            for app in apps:
                if app.source == src_prio:
                    _add(app.name)
                if len(out) >= limit:
                    return out
        return out

    def launch(self, name: str) -> LaunchResult:
        if not is_app_name(name):
            return LaunchResult("blocked", "")
        self.prewarm()
        apps = self._apps
        if apps is None:
            return LaunchResult("unavailable", name)
        key = _key(name)
        exact = {app.target.casefold(): app for app in apps if _key(app.name) == key}
        if not exact:
            # General secondary lookup: unique exact match against registered local `.exe` stem
            # OR language-independent UWP PackageFamilyName product token (works across ALL OS locales!).
            exe_hits = {
                app.target.casefold(): app
                for app in apps
                if _exe_stem_key(app.target) == key or (len(key) >= 4 and key in _uwp_package_tokens(app.target))
            }
            if len(exe_hits) == 1:
                exact = exe_hits
        if not exact:
            # General category-suffix disambiguation (e.g. "画图工具" -> unique exact "画图",
            # "浏览器客户端" -> unique exact base name) without overriding genuinely ambiguous siblings.
            stripped_kind = re.sub(r"(?:工具|软件|应用(?:程序)?|程序|客户端|app)$", "", name.strip(), flags=re.I).strip()
            sk = _key(stripped_kind)
            if sk and sk != key and len(sk) >= 2:
                kind_hits = {app.target.casefold(): app for app in apps if _key(app.name) == sk}
                if len(kind_hits) == 1:
                    exact = kind_hits
        if not exact and key in ("计算机", "计算器", "calculator", "calc"):
            # General OS calculator synonym normalization across Windows/macOS locales (including UWP package token)
            calc_keys = {"计算器", "calculator", "calc"}
            calc_hits = {
                app.target.casefold(): app
                for app in apps
                if _key(app.name) in calc_keys or "calculator" in _uwp_package_tokens(app.target)
            }
            if len(calc_hits) == 1:
                exact = calc_hits
        if not exact and len(key) >= 4:
            # Unique version/edition-suffix prefix match (e.g. "360极速浏览器" -> "360 极速浏览器X",
            # "Photoshop" -> "Photoshop 2025"): ONLY when the remaining suffix is a short version/edition tag
            # so a specific query ("QQ浏览器") can NEVER match a shorter unrelated sibling ("QQ").
            pref_hits: dict[str, AppEntry] = {}
            for app in apps:
                ak = _key(app.name)
                if ak.startswith(key) and 1 <= len(ak) - len(key) <= 4:
                    suffix = ak[len(key):]
                    if re.fullmatch(r"[0-9a-z]{1,4}|(?:专业|极速|企业|社区|青春|国际)?版", suffix):
                        pref_hits[app.target.casefold()] = app
            if len(pref_hits) == 1:
                exact = pref_hits
        if len(exact) > 1:
            return LaunchResult("ambiguous", name, (name,))
        if not exact:
            candidates = _suggest(key, apps)
            if candidates:
                return LaunchResult("ambiguous", name, candidates)
            return LaunchResult("not_found", name)
        app = next(iter(exact.values()))
        try:
            if app.target.startswith(("shell:AppsFolder\\", "/")):
                os.startfile(app.target)
            else:
                try:
                    subprocess.Popen([app.target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError as exc:
                    # WinError 740 (ERROR_ELEVATION_REQUIRED): UAC-manifested desktop executables must be
                    # launched via ShellExecute (`os.startfile`) instead of CreateProcess!
                    if sys.platform == "win32" and getattr(exc, "winerror", None) == 740:
                        os.startfile(app.target)
                    else:
                        raise
        except (OSError, ValueError):
            return LaunchResult("failed", app.name)
        return LaunchResult("launched", app.name)


installed_apps = AppCatalog()
prewarm_app_catalog = installed_apps.prewarm
