"""Background Auto-Updater for QwenDive Packaged Clients (Startup + 60s Periodic Poll).

Flow:
  1. Checks immediately on startup (short non-blocking delay) and every 60 seconds thereafter.
  2. Primary feed: the connected QwenDive Gateway (`GET https://<host>:8151/api/client/latest`),
     providing fast domestic download directly from the server.
  3. Fallback feed: GitHub Releases API (`https://api.github.com/repos/SSS-Sunshine/QwenDive/releases/latest`).
  4. Automatically downloads the matching platform installer in a background thread into
     `~/.qwendive/updates/<version>/<filename>` with atomic rename & optional SHA-256 verification.
  5. Emits `on_update_ready(version, notes, local_path)` so the GUI shows a clickable button
     waiting for the user to confirm before running the installer and restarting.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

if __package__:
    from .config import PROFILE_DIR, ROOT
    from .tls_pinning import is_safe_update_url, make_ssl_context, resolve_pinned_cert_sha256, urlopen_pinned
    from .version import APP_VERSION, is_newer_version
else:
    from config import PROFILE_DIR, ROOT
    from tls_pinning import is_safe_update_url, make_ssl_context, resolve_pinned_cert_sha256, urlopen_pinned
    from version import APP_VERSION, is_newer_version

DEFAULT_GITHUB_REPO = "SSS-Sunshine/QwenDive"
DEFAULT_CHECK_INTERVAL_S = 60.0


def derive_gateway_http_base(server_wss: str) -> str:
    """Convert `wss://host:8151/ws/skydive-native` -> `https://host:8151`."""
    raw = (server_wss or "").strip()
    if not raw:
        return ""
    sp = urlsplit(raw)
    if not sp.hostname:
        return ""
    scheme = "https" if sp.scheme.lower() in ("wss", "https") else "http"
    host = sp.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{sp.port}" if sp.port else ""
    return f"{scheme}://{host}{port}"


def detect_platform_asset_key(app_root: Path | None = None) -> str:
    """Pick the matching installer flavor for the current OS / installation layout."""
    root = app_root or ROOT
    if sys.platform == "win32":
        # Prefer Setup EXE when installed via Inno Setup (or default packaged Windows install)
        if (root / "unins000.exe").is_file() or (root / "unins000.dat").is_file():
            return "windows_setup"
        # Portable ZIP without uninstaller -> keep portable zip if available, else fallback to setup exe
        if (root / "QwenDive.exe").is_file() and not (root / "unins000.exe").is_file():
            return "windows_zip"
        return "windows_setup"
    if sys.platform == "darwin":
        return "macos_dmg"
    return "ubuntu_deb"


def _make_ssl_context(allow_self_signed: bool, *, cert_sha256: str = "") -> ssl.SSLContext:
    return make_ssl_context(allow_self_signed=allow_self_signed, cert_sha256=cert_sha256)


def _http_get_json(
    url: str,
    *,
    allow_self_signed: bool = False,
    cert_sha256: str = "",
    timeout_s: float = 8.0,
) -> dict[str, Any] | None:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"QwenDive-Updater/{APP_VERSION}",
        },
        method="GET",
    )
    with urlopen_pinned(req, timeout=timeout_s, allow_self_signed=allow_self_signed, cert_sha256=cert_sha256) as resp:
        if getattr(resp, "status", 200) != 200:
            return None
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _parse_github_release(data: dict[str, Any]) -> dict[str, Any] | None:
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return None
    ver = tag.lstrip("vV")
    assets = data.get("assets") or []
    platforms: dict[str, dict[str, Any]] = {}
    for a in assets:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        sz = int(a.get("size") or 0)
        low = name.lower()
        if not url:
            continue
        entry = {"filename": name, "url": url, "size": sz, "sha256": ""}
        if low.endswith(".exe") and "setup" in low:
            platforms["windows_setup"] = entry
        elif low.endswith(".zip") and "win" in low:
            platforms["windows_zip"] = entry
        elif low.endswith(".deb"):
            platforms["ubuntu_deb"] = entry
        elif low.endswith(".tar.gz") and "ubuntu" in low:
            platforms["ubuntu_tar"] = entry
        elif low.endswith(".dmg"):
            platforms["macos_dmg"] = entry
    return {
        "version": ver,
        "tag": tag,
        "release_notes": str(data.get("body") or "")[:1200],
        "published_at": str(data.get("published_at") or ""),
        "platforms": platforms,
        "source": "github",
    }


def fetch_latest_manifest(
    server_wss: str = "",
    *,
    github_repo: str = DEFAULT_GITHUB_REPO,
    timeout_s: float = 8.0,
    current_version: str = "",
) -> dict[str, Any] | None:
    """Fetch latest release manifest from Gateway first, falling back to GitHub if unreachable or stale."""
    gw_manifest: dict[str, Any] | None = None
    gw_base = derive_gateway_http_base(server_wss)
    cert_pin = resolve_pinned_cert_sha256()
    if gw_base:
        try:
            data = _http_get_json(
                f"{gw_base}/api/client/latest",
                allow_self_signed=True,
                cert_sha256=cert_pin,
                timeout_s=timeout_s,
            )
            if isinstance(data, dict) and data.get("version") and isinstance(data.get("platforms"), dict):
                data.setdefault("source", "gateway")
                gw_manifest = data
                # Fast path: if gateway already advertises a strictly newer version, return immediately!
                if not current_version or is_newer_version(str(data["version"]), current_version):
                    return data
        except Exception:
            pass

    gh_manifest: dict[str, Any] | None = None
    if github_repo:
        try:
            gh = _http_get_json(
                f"https://api.github.com/repos/{github_repo}/releases/latest",
                allow_self_signed=False,
                timeout_s=timeout_s,
            )
            if isinstance(gh, dict):
                gh_manifest = _parse_github_release(gh)
        except Exception:
            pass

    if gh_manifest and gw_manifest:
        if is_newer_version(str(gh_manifest.get("version") or ""), str(gw_manifest.get("version") or "")):
            return gh_manifest
        return gw_manifest
    return gw_manifest or gh_manifest


def select_platform_asset(manifest: dict[str, Any], preferred_key: str) -> dict[str, Any] | None:
    platforms = manifest.get("platforms")
    if not isinstance(platforms, dict):
        return None
    if preferred_key in platforms and isinstance(platforms[preferred_key], dict):
        return platforms[preferred_key]
    # Graceful cross-flavor fallback on Windows (setup <-> zip) and Ubuntu (deb <-> tar)
    fallbacks = {
        "windows_zip": ("windows_setup",),
        "windows_setup": ("windows_zip",),
        "ubuntu_deb": ("ubuntu_tar",),
    }
    for alt in fallbacks.get(preferred_key, ()):
        if alt in platforms and isinstance(platforms[alt], dict):
            return platforms[alt]
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def download_update_asset(
    url: str,
    *,
    dest_dir: Path,
    filename: str,
    expected_sha256: str = "",
    expected_size: int = 0,
    allow_self_signed: bool = True,
    require_sha256: bool = False,
    cert_sha256: str = "",
    timeout_s: float = 300.0,
    cancel_ev: threading.Event | None = None,
) -> Path:
    """Download an installer cleanly with HTTPS check, TLS pin verification, atomic rename, and SHA-256 verification."""
    if not is_safe_update_url(url):
        raise ValueError(f"Blocked insecure update URL: {url}")
    clean_sha = expected_sha256.strip().lower()
    if require_sha256 and not re.fullmatch(r"[0-9a-f]{64}", clean_sha):
        raise ValueError("Refusing unverified update without valid 64-hex SHA-256 digest")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name)
    if not safe_name:
        raise ValueError("Invalid update filename")
    dest_dir.mkdir(parents=True, exist_ok=True)
    final_path = dest_dir / safe_name

    # Reuse already verified download so periodic checks never re-download the same version
    if final_path.is_file() and final_path.stat().st_size > 0:
        if clean_sha:
            if _sha256_file(final_path) == clean_sha:
                return final_path
        elif not require_sha256 and (expected_size <= 0 or final_path.stat().st_size == expected_size):
            return final_path

    part_path = final_path.with_suffix(final_path.suffix + ".part")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"QwenDive-Updater/{APP_VERSION}"},
        method="GET",
    )
    eff_pin = cert_sha256 or (resolve_pinned_cert_sha256() if allow_self_signed else "")
    h = hashlib.sha256()
    written = 0
    with urlopen_pinned(req, timeout=timeout_s, allow_self_signed=allow_self_signed, cert_sha256=eff_pin) as resp:
        with part_path.open("wb") as out:
            while True:
                if cancel_ev is not None and cancel_ev.is_set():
                    raise RuntimeError("Update download cancelled")
                chunk = resp.read(128 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                written += len(chunk)

    if written <= 0:
        part_path.unlink(missing_ok=True)
        raise RuntimeError("Downloaded update file is empty")
    if clean_sha and h.hexdigest().lower() != clean_sha:
        part_path.unlink(missing_ok=True)
        raise RuntimeError("Downloaded update SHA-256 mismatch")
    if not clean_sha and expected_size > 0 and written != expected_size:
        part_path.unlink(missing_ok=True)
        raise RuntimeError(f"Downloaded update size mismatch: got {written}, expected {expected_size}")

    os.replace(part_path, final_path)
    return final_path


def apply_downloaded_update(installer_path: Path, app_root: Path | None = None) -> tuple[bool, str]:
    """Launch the downloaded installer / updater script so the running app can exit cleanly."""
    p = Path(installer_path).resolve()
    if not p.is_file():
        return False, f"更新包不存在：{p}"

    low = p.name.lower()
    if sys.platform == "win32":
        creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if low.endswith(".exe"):
            # Inno Setup silent upgrade: closes running instance, keeps existing `.env`, auto-restarts new QwenDive.exe!
            subprocess.Popen(
                [str(p), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
                creationflags=creation_flags,
                close_fds=True,
            )
            return True, "正在启动自动安装更新，完成后将自动重启 QwenDive…"
        if low.endswith(".zip"):
            target_dir = (app_root or ROOT).resolve()
            pid = os.getpid()
            ps_script = Path(tempfile.gettempdir()) / f"qwendive_update_{pid}.ps1"
            ps_body = (
                f"$ErrorActionPreference = 'SilentlyContinue'\n"
                f"try {{ Wait-Process -Id {pid} -Timeout 15 }} catch {{}}\n"
                f"Start-Sleep -Milliseconds 600\n"
                f"$tmp = Join-Path $env:TEMP ('qd_upd_' + [guid]::NewGuid().ToString('N'))\n"
                f"Expand-Archive -Path '{str(p)}' -DestinationPath $tmp -Force\n"
                f"$src = Get-ChildItem -Path $tmp -Directory | Select-Object -First 1\n"
                f"if ($src) {{ $srcPath = $src.FullName }} else {{ $srcPath = $tmp }}\n"
                f"Get-ChildItem -Path $srcPath -Force | Where-Object {{ $_.Name -ne '.env' }} | ForEach-Object {{\n"
                f"  Copy-Item -Path $_.FullName -Destination '{str(target_dir)}' -Recurse -Force\n"
                f"}}\n"
                f"Remove-Item -Path $tmp -Recurse -Force\n"
                f"$exe = Join-Path '{str(target_dir)}' 'QwenDive.exe'\n"
                f"if (Test-Path $exe) {{ Start-Process -FilePath $exe -WorkingDirectory '{str(target_dir)}' }}\n"
            )
            ps_script.write_text(ps_body, encoding="utf-8-sig")
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps_script)],
                creationflags=creation_flags,
                close_fds=True,
            )
            return True, "正在自动替换便携版文件，完成后将自动重启 QwenDive…"
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
        return True, "已打开新版 .dmg，请将其拖入应用程序覆盖更新。"
    else:
        subprocess.Popen(["xdg-open", str(p)])
        return True, f"已下载更新包：{p}，请按提示完成安装。"

    return False, f"暂不支持自动安装该文件类型：{p.name}"


class AutoUpdateMonitor:
    """Periodic background update checker & auto-downloader (startup + every 60s)."""

    def __init__(
        self,
        *,
        get_server_wss: Callable[[], str],
        on_update_ready: Callable[[str, str, Path], None],
        on_log: Callable[[str], None] | None = None,
        current_version: str = APP_VERSION,
        interval_s: float | None = None,
        initial_delay_s: float = 2.0,
        updates_dir: Path | None = None,
        app_root: Path | None = None,
    ):
        self._get_server_wss = get_server_wss
        self._on_update_ready = on_update_ready
        self._on_log = on_log
        self.current_version = current_version
        if interval_s is None:
            try:
                interval_s = max(15.0, float(os.environ.get("QWENDIVE_UPDATE_INTERVAL_S", str(DEFAULT_CHECK_INTERVAL_S))))
            except ValueError:
                interval_s = DEFAULT_CHECK_INTERVAL_S
        self.interval_s = float(interval_s)
        self.initial_delay_s = max(0.0, float(initial_delay_s))
        self.updates_dir = updates_dir or (PROFILE_DIR / "updates")
        self.app_root = app_root or ROOT
        self.enabled: bool = os.environ.get("QWENDIVE_AUTO_UPDATE", "1").strip().lower() not in ("0", "false", "no", "off")

        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._notified_version: str = ""
        self._downloading_version: str = ""
        self.ready_version: str = ""
        self.ready_path: Path | None = None
        self.ready_notes: str = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._loop, name="qwendive-updater", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()

    def check_once(self) -> bool:
        """Perform one check+download cycle synchronously. Returns True if an update is ready."""
        if not self.enabled or self._stop_ev.is_set():
            return False
        server_wss = ""
        try:
            server_wss = self._get_server_wss() or ""
        except Exception:
            pass

        manifest = fetch_latest_manifest(server_wss, current_version=self.current_version)
        if not manifest:
            return False
        remote_ver = str(manifest.get("version") or "").strip()
        if not is_newer_version(remote_ver, self.current_version):
            return False
        if remote_ver == self._notified_version and self.ready_path and self.ready_path.is_file():
            return True

        asset_key = detect_platform_asset_key(self.app_root)
        asset = select_platform_asset(manifest, asset_key)
        if not asset or not asset.get("url") or not asset.get("filename"):
            return False

        if self._downloading_version == remote_ver:
            return False
        self._downloading_version = remote_ver
        try:
            if self._on_log:
                self._on_log(f"⬆️ 检测到新版本 v{remote_ver}（当前 v{self.current_version}），正在后台自动下载…")
            from_gw = manifest.get("source") == "gateway"
            dl_url = str(asset["url"])
            is_gh_url = urlsplit(dl_url).hostname in ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
            local_path = download_update_asset(
                dl_url,
                dest_dir=self.updates_dir / remote_ver,
                filename=str(asset["filename"]),
                expected_sha256=str(asset.get("sha256") or ""),
                expected_size=int(asset.get("size") or 0),
                allow_self_signed=(from_gw and not is_gh_url),
                require_sha256=(from_gw and not is_gh_url),
                cert_sha256=(resolve_pinned_cert_sha256() if (from_gw and not is_gh_url) else ""),
                cancel_ev=self._stop_ev,
            )
            notes = str(manifest.get("release_notes") or "").strip()
            self.ready_version = remote_ver
            self.ready_path = local_path
            self.ready_notes = notes
            self._notified_version = remote_ver
            if self._on_log:
                self._on_log(f"✨ 新版本 v{remote_ver} 已自动下载完成，点击「立即更新」按钮即可升级！")
            self._on_update_ready(remote_ver, notes, local_path)
            return True
        except Exception as exc:
            if self._on_log:
                self._on_log(f"⚠️ 自动下载新版本 v{remote_ver} 失败（下分钟将重试）：{exc}")
            return False
        finally:
            self._downloading_version = ""

    def _loop(self) -> None:
        if self.initial_delay_s > 0:
            if self._stop_ev.wait(self.initial_delay_s):
                return
        while not self._stop_ev.is_set():
            try:
                self.check_once()
            except Exception:
                pass
            if self._stop_ev.wait(self.interval_s):
                return
