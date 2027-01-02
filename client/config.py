"""Shared Windows client and model downloader settings."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def dev_capture_media_enabled(value: str | None = None) -> bool:
    """Raw screen/microphone diagnostic capture is opt-in: only an explicit yes enables it."""
    if value is None:
        value = os.environ.get("QWENDIVE_DEV_CAPTURE_MEDIA", "")
    return value.strip().lower() in ("1", "true", "yes", "on")


def _dir_is_writable(directory: Path) -> bool:
    try:
        return directory.is_dir() and os.access(str(directory), os.W_OK)
    except OSError:
        return False


def resolve_profile_dir() -> Path:
    """Resolve mutable client state dir (voiceprint, SQLite memory, thumbnails, user `.env`)."""
    value = os.environ.get("QWENDIVE_PROFILE_DIR")
    if value:
        p = Path(value).expanduser()
        return p if p.is_absolute() else (ROOT / p)
    return Path.home() / ".qwendive"


def _is_immutable_bundle(directory: Path) -> bool:
    """macOS .app bundles must never be mutated at runtime (preserves signature & settings across DMG upgrades)."""
    return ".app/Contents/" in directory.as_posix()


def resolve_writable_env_path() -> Path:
    """Return writable `.env` path: app root when writable, or `~/.qwendive/.env` for `.app`/`.deb` installs."""
    if not _is_immutable_bundle(ROOT) and _dir_is_writable(ROOT):
        return ROOT / ".env"
    prof = resolve_profile_dir()
    try:
        prof.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return prof / ".env"


def load_defaults() -> None:
    """Lightweight .env loader checking app root and user profile dir (supports `.app`/`.deb` upgrades)."""
    user_env = resolve_profile_dir() / ".env"
    if not _is_immutable_bundle(ROOT) and _dir_is_writable(ROOT):
        candidates = (ROOT / ".env", ROOT / "client" / ".env", user_env)
    else:
        # Installed under `/Applications/QwenDive.app` or `/opt/qwendive`: user activation takes precedence!
        candidates = (user_env, ROOT / ".env", ROOT / "client" / ".env")
    for env_path in candidates:
        if not env_path.is_file():
            continue
        try:
            for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except (OSError, UnicodeError):
            continue


def resolve_models_dir() -> Path:
    """Resolve relative paths from the checkout, even when launched from the tray."""
    value = os.environ.get("QWENDIVE_MODELS_DIR") or "client/models"
    p = Path(value).expanduser()
    return p if p.is_absolute() else (ROOT / p)


load_defaults()
MODELS_DIR = resolve_models_dir()
SENSEVOICE_DIR = MODELS_DIR / "sense-voice-int8"
PROFILE_DIR = resolve_profile_dir()
