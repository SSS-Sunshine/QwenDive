"""Lossless `.env` configuration manager, validator, and connection prober for QwenDive.

Zero third-party dependencies (stdlib only) so both the PyQt5 visual settings center
and headless tests can read, validate, probe, and atomically write `.env` safely
without corrupting comments, formatting, or unrelated custom keys.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent


def resolve_default_env_path() -> Path:
    """Use repo/app `.env` when writable; use `~/.qwendive/.env` for macOS `.app` bundles and read-only installs."""
    if ".app/Contents/" not in ROOT.as_posix() and ROOT.is_dir() and os.access(str(ROOT), os.W_OK):
        return ROOT / ".env"
    prof = Path(os.environ.get("QWENDIVE_PROFILE_DIR") or (Path.home() / ".qwendive")).expanduser()
    return prof / ".env"


DEFAULT_ENV_PATH = resolve_default_env_path()
DEFAULT_TEMPLATE_PATH = ROOT / ".env.example"

VALID_API_STYLES = ("auto", "vllm", "dashscope", "openai")
VALID_REASONING_EFFORTS = ("none", "auto", "low", "medium", "high")
VALID_COMPLEX_EFFORTS = ("low", "medium", "high")
VALID_ASR_BACKENDS = ("sherpa", "cloud", "faster-whisper", "qwen3-asr")

# Keys managed by the Visual Settings Center.
MANAGED_KEYS: tuple[str, ...] = (
    "QWENDIVE_SERVER",
    "QWENDIVE_TOKEN",
    "QWENDIVE_VLLM_URL",
    "QWENDIVE_VLLM_MODEL",
    "QWENDIVE_API_KEY",
    "QWENDIVE_API_STYLE",
    "QWENDIVE_REASONING_EFFORT",
    "QWENDIVE_COMPLEX_REASONING_EFFORT",
    "QWENDIVE_THINKING_MAX_TOKENS",
    "QWENDIVE_SELF_VERIFY",
    "QWENDIVE_MAX_LANES",
    "QWENDIVE_CPU_GATEWAY",
    "QWENDIVE_MODELS_DIR",
    "QWENDIVE_ASR_BACKEND",
    "QWENDIVE_ASR_CLOUD_URL",
    "QWENDIVE_ASR_CLOUD_MODEL",
    "QWENDIVE_ASR_API_KEY",
    "QWENDIVE_WHISPER_MODEL",
    "QWENDIVE_COALESCE_MS",
    "QWENDIVE_DEV_MODE",
    "QWENDIVE_DEV_CAPTURE_MEDIA",
    "QWENDIVE_SHOW_SCREEN_INTRO",
    "QWENDIVE_AUTO_UPDATE",
    "QWENDIVE_LANG",
    "QWENDIVE_SELECTED_MODEL",
)

# Keys whose modification requires restarting the gateway process to take full effect.
GATEWAY_ONLY_KEYS: frozenset[str] = frozenset({
    "QWENDIVE_TOKEN",
    "QWENDIVE_VLLM_URL",
    "QWENDIVE_VLLM_MODEL",
    "QWENDIVE_API_KEY",
    "QWENDIVE_API_STYLE",
    "QWENDIVE_REASONING_EFFORT",
    "QWENDIVE_COMPLEX_REASONING_EFFORT",
    "QWENDIVE_THINKING_MAX_TOKENS",
    "QWENDIVE_SELF_VERIFY",
    "QWENDIVE_CPU_GATEWAY",
})

DEFAULT_VALUES: dict[str, str] = {
    "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
    "QWENDIVE_TOKEN": "qwendive-dev-token",
    "QWENDIVE_VLLM_URL": "http://127.0.0.1:8148/v1",
    "QWENDIVE_VLLM_MODEL": "Muse-Glimmer-1.5-30B-FP8",
    "QWENDIVE_API_KEY": "",
    "QWENDIVE_API_STYLE": "auto",
    "QWENDIVE_REASONING_EFFORT": "none",
    "QWENDIVE_COMPLEX_REASONING_EFFORT": "low",
    "QWENDIVE_THINKING_MAX_TOKENS": "1800",
    "QWENDIVE_SELF_VERIFY": "1",
    "QWENDIVE_MAX_LANES": "8",
    "QWENDIVE_CPU_GATEWAY": "1",
    "QWENDIVE_MODELS_DIR": "",
    "QWENDIVE_ASR_BACKEND": "sherpa",
    "QWENDIVE_ASR_CLOUD_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "QWENDIVE_ASR_CLOUD_MODEL": "qwen3-asr-flash",
    "QWENDIVE_ASR_API_KEY": "",
    "QWENDIVE_WHISPER_MODEL": "large-v3-turbo",
    "QWENDIVE_COALESCE_MS": "850",
    "QWENDIVE_DEV_MODE": "1",
    "QWENDIVE_DEV_CAPTURE_MEDIA": "0",
    "QWENDIVE_SHOW_SCREEN_INTRO": "0",
    "QWENDIVE_AUTO_UPDATE": "1",
    "QWENDIVE_LANG": "en",
    "QWENDIVE_SELECTED_MODEL": "",
}

PRESETS: dict[str, dict[str, Any]] = {
    "dashscope": {
        "title": "☁️ 阿里百炼 / DashScope 云端 API（零显卡推荐）",
        "subtitle": "无需本地显卡，本机 0 显存网关直连 qwen3.8-flash / qwen3-vl-plus",
        "values": {
            "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
            "QWENDIVE_VLLM_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "QWENDIVE_VLLM_MODEL": "qwen3.8-flash",
            "QWENDIVE_API_STYLE": "dashscope",
            "QWENDIVE_CPU_GATEWAY": "1",
        },
        "suggested_models": [
            "qwen3.8-flash",
            "qwen3-vl-plus",
            "qwen3-vl-flash",
            "qwen-vl-max",
        ],
    },
    "openai": {
        "title": "🌐 其他 OpenAI 兼容云端 API（零显卡）",
        "subtitle": "支持 SiliconFlow、OpenRouter、OpenAI 或自定义兼容端点",
        "values": {
            "QWENDIVE_SERVER": "ws://127.0.0.1:8151/ws/skydive-native",
            "QWENDIVE_VLLM_URL": "https://api.openai.com/v1",
            "QWENDIVE_VLLM_MODEL": "gpt-4o",
            "QWENDIVE_API_STYLE": "openai",
            "QWENDIVE_CPU_GATEWAY": "1",
        },
        "suggested_models": [
            "gpt-4o",
            "gpt-4o-mini",
            "Qwen/Qwen3-VL-32B-Instruct",
        ],
    },
    "remote_gpu": {
        "title": "🖥️ 自建远端 GPU 服务器（vLLM）",
        "subtitle": "连接你的 Linux GPU 服务器上的 Muse-Glimmer-1.5-30B-FP8 / Qwen4-35B-A3B-FP8 + 网关",
        "values": {
            "QWENDIVE_SERVER": "wss://YOUR_SERVER_HOST:8151/ws/skydive-native",
            "QWENDIVE_VLLM_URL": "http://127.0.0.1:8148/v1",
            "QWENDIVE_VLLM_MODEL": "Muse-Glimmer-1.5-30B-FP8",
            "QWENDIVE_API_STYLE": "vllm",
            "QWENDIVE_CPU_GATEWAY": "1",
        },
        "suggested_models": [
            "Muse-Glimmer-1.5-30B-FP8",
            "Qwen4-35B-A3B-FP8",
            "SkyCUA-27B",
            "Qwen/Qwen4-35B-A3B-FP8",
        ],
    },
}

_KEY_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_COMMENTED_KEY_RE = re.compile(r"^\s*#\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
INVITE_PLACEHOLDER_TOKENS: frozenset[str] = frozenset({
    "",
    "enter_your_invite_code",
    "change-me-to-a-strong-token",
    "your-invite-code",
    "your_invite_code",
})


def needs_invite_onboarding(server_url: str, token: str) -> bool:
    """True when a distributed beta package points to a non-loopback server but still needs a tester invite code."""
    srv = sanitize_env_value(server_url)
    tok = sanitize_env_value(token).lower()
    if not srv:
        return False
    host = (urlsplit(srv).hostname or "").lower()
    if not host or "your_server_host" in host or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return False
    return tok in INVITE_PLACEHOLDER_TOKENS


def generate_random_token() -> str:
    """Return a URL-safe strong random gateway token."""
    return "qd-" + secrets.token_urlsafe(24)


def _strip_inline_quotes(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def sanitize_env_value(val: str) -> str:
    """Strip CR/LF and outer whitespace/accidental quotes so `.env` lines stay single-line and valid."""
    cleaned = str(val or "").replace("\r", "").replace("\n", "").strip()
    return _strip_inline_quotes(cleaned)


def format_env_line(key: str, val: str) -> str:
    """Format a safe KEY=VALUE line, quoting only when needed (spaces, `#`, or leading/trailing special chars)."""
    clean = sanitize_env_value(val)
    if any(ch in clean for ch in (" ", "\t", "#", '"', "'")):
        escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
        return f'{key}="{escaped}"'
    return f"{key}={clean}"


def is_local_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h or h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return h.endswith(".local") or "." not in h


def read_env_file(env_path: Path | None = None) -> dict[str, str]:
    """Read key=value pairs from `.env` (UTF-8 / UTF-8-BOM safe)."""
    path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _KEY_LINE_RE.match(raw)
        if not m:
            continue
        key, raw_val = m.group(1).strip(), m.group(2).strip()
        # Strip unquoted trailing `# comment` safely (keep `#` inside quotes or URLs like `https://...`)
        if raw_val and raw_val[0] not in ('"', "'") and " #" in raw_val:
            raw_val = raw_val.split(" #", 1)[0].strip()
        out[key] = _strip_inline_quotes(raw_val)
    return out


def load_effective_settings(
    env_path: Path | None = None,
    *,
    include_process_env: bool = False,
) -> dict[str, str]:
    """Return effective settings for all MANAGED_KEYS (defaults <- bundled `.env` <- user `.env` <- optional `os.environ`)."""
    vals = dict(DEFAULT_VALUES)
    if env_path is None:
        bundled_env = ROOT / ".env"
        if bundled_env != DEFAULT_ENV_PATH and bundled_env.is_file():
            for k, v in read_env_file(bundled_env).items():
                if k in vals:
                    vals[k] = v
    file_vals = read_env_file(env_path)
    for k in MANAGED_KEYS:
        if k in file_vals:
            vals[k] = file_vals[k]
        elif include_process_env and k in os.environ:
            vals[k] = os.environ[k]
    return vals


def detect_preset(values: dict[str, str]) -> str:
    """Infer the active preset (`dashscope` | `openai` | `remote_gpu`) from current settings."""
    vlm_url = (values.get("QWENDIVE_VLLM_URL") or "").strip().lower()
    style = (values.get("QWENDIVE_API_STYLE") or "auto").strip().lower()
    server = (values.get("QWENDIVE_SERVER") or "").strip().lower()
    if style == "dashscope" or "dashscope" in vlm_url or "aliyuncs.com" in vlm_url:
        return "dashscope"
    vlm_host = (urlsplit(vlm_url).hostname or "").lower()
    srv_host = (urlsplit(server).hostname or "").lower()
    if style == "openai" or (vlm_host and not is_local_host(vlm_host)):
        return "openai"
    if srv_host and not is_local_host(srv_host):
        return "remote_gpu"
    if style == "vllm" or "127.0.0.1:8145" in vlm_url or "localhost:8145" in vlm_url:
        return "remote_gpu"
    return "dashscope"


def normalize_server_url(raw: str) -> str:
    """Normalize common user typos in `QWENDIVE_SERVER` (e.g. missing `/ws/skydive-native` path)."""
    s = sanitize_env_value(raw)
    if not s:
        return ""
    parsed = urlsplit(s)
    if parsed.scheme.lower() in ("ws", "wss") and parsed.hostname and parsed.path in ("", "/"):
        return urlunsplit((parsed.scheme.lower(), parsed.netloc, "/ws/skydive-native", parsed.query, ""))
    return s


def validate_settings(values: dict[str, str]) -> tuple[list[str], list[str]]:
    """Validate configuration values before writing `.env`. Returns `(errors, warnings)`."""
    errors: list[str] = []
    warnings: list[str] = []

    server = sanitize_env_value(values.get("QWENDIVE_SERVER", ""))
    if not server:
        errors.append("网关连接地址（QWENDIVE_SERVER）不能为空。")
    else:
        ps = urlsplit(server)
        if ps.scheme.lower() not in ("ws", "wss"):
            errors.append("网关连接地址必须以 ws://（本机）或 wss://（远端加密）开头。")
        elif not ps.hostname:
            errors.append("网关连接地址缺少有效的主机名或 IP。")
        elif "your_server_host" in ps.hostname.lower():
            errors.append("请把网关地址里的占位符 YOUR_SERVER_HOST 替换成真实的服务器 IP/域名，或切回「云端 API 零显卡」模式。")
        elif not ps.path or ps.path == "/":
            warnings.append("网关地址未包含路径，保存时会自动补全为 /ws/skydive-native。")

    token = sanitize_env_value(values.get("QWENDIVE_TOKEN", ""))
    if not token:
        errors.append("共享密钥（QWENDIVE_TOKEN）不能为空。")
    elif any(ch.isspace() for ch in token):
        errors.append("共享密钥（QWENDIVE_TOKEN）不能包含空格。")
    else:
        srv_host = (urlsplit(server).hostname or "").lower()
        if srv_host and not is_local_host(srv_host) and token in ("change-me-to-a-strong-token", "qwendive-dev-token"):
            warnings.append("连接公网/远端服务器时，建议点击「随机生成」更换默认共享密钥。")

    vlm_url = sanitize_env_value(values.get("QWENDIVE_VLLM_URL", ""))
    vlm_host = ""
    if not vlm_url:
        errors.append("模型接口地址（QWENDIVE_VLLM_URL）不能为空。")
    else:
        pv = urlsplit(vlm_url)
        vlm_host = (pv.hostname or "").lower()
        if pv.scheme.lower() not in ("http", "https"):
            errors.append("模型接口地址必须以 http:// 或 https:// 开头。")
        elif not vlm_host:
            errors.append("模型接口地址缺少有效的主机名。")
        elif ("dashscope" in vlm_host or "aliyuncs.com" in vlm_host) and "compatible-mode/v1" not in pv.path:
            warnings.append("阿里百炼兼容接口通常以 /compatible-mode/v1 结尾，请核对地址是否正确。")

    model = sanitize_env_value(values.get("QWENDIVE_VLLM_MODEL", ""))
    if not model:
        errors.append("模型名称（QWENDIVE_VLLM_MODEL）不能为空，例如 qwen3.8-flash 或 Qwen4-35B-A3B-FP8。")

    api_style = sanitize_env_value(values.get("QWENDIVE_API_STYLE", "auto")).lower() or "auto"
    if api_style not in VALID_API_STYLES:
        errors.append(f"API 方言（QWENDIVE_API_STYLE）必须是 {', '.join(VALID_API_STYLES)} 之一。")

    api_key = sanitize_env_value(values.get("QWENDIVE_API_KEY", ""))
    is_cloud_vlm = bool(vlm_host and not is_local_host(vlm_host)) or api_style in ("dashscope", "openai")
    if is_cloud_vlm:
        if not api_key:
            errors.append("当前为云端 API 模式，请填写云端 API Key（QWENDIVE_API_KEY）。")
        elif "your-dashscope-api-key" in api_key.lower() or "你的" in api_key:
            errors.append("请将云端 API Key 里的占位文字替换为真实的 API Key。")
        elif any(ch.isspace() for ch in api_key):
            errors.append("云端 API Key 中包含多余空格，请检查粘贴内容。")

    effort = sanitize_env_value(values.get("QWENDIVE_REASONING_EFFORT", "none")).lower() or "none"
    if effort not in VALID_REASONING_EFFORTS:
        errors.append(f"推理档位（QWENDIVE_REASONING_EFFORT）必须是 {', '.join(VALID_REASONING_EFFORTS)} 之一。")

    ceffort = sanitize_env_value(values.get("QWENDIVE_COMPLEX_REASONING_EFFORT", "low")).lower() or "low"
    if ceffort not in VALID_COMPLEX_EFFORTS:
        errors.append(f"复杂任务自动升档目标必须是 {', '.join(VALID_COMPLEX_EFFORTS)} 之一。")

    try:
        mtok = int(sanitize_env_value(values.get("QWENDIVE_THINKING_MAX_TOKENS", "1800")) or "1800")
        if not (600 <= mtok <= 4096):
            errors.append("思考最大输出 Token（QWENDIVE_THINKING_MAX_TOKENS）需在 600 到 4096 之间。")
    except ValueError:
        errors.append("思考最大输出 Token（QWENDIVE_THINKING_MAX_TOKENS）必须是整数。")

    try:
        lanes = int(sanitize_env_value(values.get("QWENDIVE_MAX_LANES", "8")) or "8")
        if not (1 <= lanes <= 8):
            errors.append("最大并发通道数（QWENDIVE_MAX_LANES）需在 1 到 8 之间。")
    except ValueError:
        errors.append("最大并发通道数（QWENDIVE_MAX_LANES）必须是 1 到 8 的整数。")

    models_dir = sanitize_env_value(values.get("QWENDIVE_MODELS_DIR", ""))
    if models_dir:
        mp = Path(models_dir).expanduser()
        resolved_mp = mp if mp.is_absolute() else (ROOT / mp)
        if not resolved_mp.exists():
            warnings.append(f"指定的本地语音模型目录尚不存在：{resolved_mp}（首次运行可先执行 download_models.py）。")

    asr_backend = sanitize_env_value(values.get("QWENDIVE_ASR_BACKEND", "sherpa")).lower() or "sherpa"
    if asr_backend not in VALID_ASR_BACKENDS:
        errors.append(f"语音识别引擎（QWENDIVE_ASR_BACKEND）必须是 {', '.join(VALID_ASR_BACKENDS)} 之一。")
    elif asr_backend == "cloud":
        asr_url = sanitize_env_value(values.get("QWENDIVE_ASR_CLOUD_URL", ""))
        pa = urlsplit(asr_url)
        if not asr_url or pa.scheme.lower() not in ("http", "https") or not pa.hostname:
            errors.append("云端语音识别接口地址（QWENDIVE_ASR_CLOUD_URL）必须以 http:// 或 https:// 开头。")
        asr_key = sanitize_env_value(values.get("QWENDIVE_ASR_API_KEY", "")) or api_key
        if not asr_key:
            errors.append("已选择云端语音识别（cloud），请填写 ASR API Key 或复用上方的云端 API Key。")
        elif any(ch.isspace() for ch in asr_key):
            errors.append("云端语音识别 API Key 中包含多余空格，请检查粘贴内容。")

    try:
        cms = int(sanitize_env_value(values.get("QWENDIVE_COALESCE_MS", "850")) or "850")
        if cms != 0 and not (200 <= cms <= 2500):
            errors.append("换气防断句合并窗口（QWENDIVE_COALESCE_MS）需为 0（关闭）或 200 到 2500 毫秒。")
    except ValueError:
        errors.append("换气防断句合并窗口（QWENDIVE_COALESCE_MS）必须是整数。")

    return errors, warnings


def save_env_file(
    values: dict[str, str],
    env_path: Path | None = None,
    template_path: Path | None = None,
) -> tuple[Path, set[str]]:
    """Atomically save managed keys to `.env`, preserving comments, layout, and unrelated custom keys.

    Returns `(saved_path, changed_keys)`.
    """
    target = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    template = Path(template_path) if template_path is not None else DEFAULT_TEMPLATE_PATH
    bundled_env = ROOT / ".env"
    seed_from_bundled = (
        template_path is None
        and env_path is None
        and not target.is_file()
        and bundled_env.is_file()
        and target.resolve() != bundled_env.resolve()
    )

    old_values = read_env_file(bundled_env) if seed_from_bundled else read_env_file(target)
    sanitized: dict[str, str] = {}
    for k in MANAGED_KEYS:
        if k not in values:
            continue
        raw_v = values[k]
        if k == "QWENDIVE_SERVER":
            sanitized[k] = normalize_server_url(raw_v)
        elif k in ("QWENDIVE_API_STYLE", "QWENDIVE_REASONING_EFFORT", "QWENDIVE_COMPLEX_REASONING_EFFORT", "QWENDIVE_ASR_BACKEND"):
            sanitized[k] = sanitize_env_value(raw_v).lower()
        else:
            sanitized[k] = sanitize_env_value(raw_v)

    # Read existing `.env`, or seed from read-only bundled `.env` (`.deb`/`.app`) before `.env.example`
    source_lines: list[str]
    if target.is_file():
        source_lines = target.read_text(encoding="utf-8-sig").splitlines()
    elif seed_from_bundled:
        source_lines = bundled_env.read_text(encoding="utf-8-sig").splitlines()
    elif template.is_file():
        source_lines = template.read_text(encoding="utf-8-sig").splitlines()
    else:
        source_lines = [
            "# QwenDive Configuration (managed by Visual Settings Center)",
            "# NEVER commit `.env` to Git!",
            "",
        ]

    # Track which managed keys have active (uncommented) occurrences in the existing file
    active_keys_in_file: set[str] = set()
    for line in source_lines:
        m = _KEY_LINE_RE.match(line)
        if m:
            active_keys_in_file.add(m.group(1).strip())

    written_keys: set[str] = set()
    out_lines: list[str] = []

    for line in source_lines:
        m = _KEY_LINE_RE.match(line)
        if m:
            key = m.group(1).strip()
            if key in sanitized:
                val = sanitized[key]
                if key in written_keys:
                    # Deduplicate repeated definitions of the same managed key
                    continue
                if val == "" and key in ("QWENDIVE_API_KEY", "QWENDIVE_ASR_API_KEY", "QWENDIVE_MODELS_DIR"):
                    out_lines.append(f"# {key}=")
                else:
                    out_lines.append(format_env_line(key, val))
                written_keys.add(key)
                continue
            out_lines.append(line)
            continue

        # Uncomment a matching `# KEY=...` template line if key isn't active elsewhere and user set a non-empty value
        cm = _COMMENTED_KEY_RE.match(line)
        if cm:
            ckey = cm.group(1).strip()
            if ckey in sanitized and ckey not in active_keys_in_file and ckey not in written_keys and sanitized[ckey] != "":
                out_lines.append(format_env_line(ckey, sanitized[ckey]))
                written_keys.add(ckey)
                continue

        out_lines.append(line)

    # Append any managed keys that weren't present in the template/existing file
    appended: list[str] = []
    for k in MANAGED_KEYS:
        if k in sanitized and k not in written_keys:
            if sanitized[k] == "" and k in ("QWENDIVE_API_KEY", "QWENDIVE_ASR_API_KEY", "QWENDIVE_MODELS_DIR"):
                continue
            appended.append(format_env_line(k, sanitized[k]))
    if appended:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        out_lines.extend(appended)

    content = "\n".join(out_lines) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".env.tmp.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if sys.platform != "win32":
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    # Mirror updated values into current process env so newly opened modules immediately see them
    for k, v in sanitized.items():
        if v:
            os.environ[k] = v
        elif k in ("QWENDIVE_API_KEY", "QWENDIVE_ASR_API_KEY", "QWENDIVE_MODELS_DIR"):
            os.environ.pop(k, None)

    changed: set[str] = set()
    for k, new_v in sanitized.items():
        if old_values.get(k, "") != new_v:
            changed.add(k)
    return target, changed


@dataclass
class ProbeStatus:
    ok: bool
    title: str
    detail: str
    latency_ms: float = 0.0


def _build_gateway_api_url(ws_url: str, api_path: str) -> str:
    p = urlsplit(normalize_server_url(ws_url))
    scheme = "https" if p.scheme.lower() == "wss" else "http"
    return urlunsplit((scheme, p.netloc, api_path, "", ""))


def _build_gateway_health_url(ws_url: str) -> str:
    return _build_gateway_api_url(ws_url, "/api/health")


def verify_invite_code(ws_url: str, token: str, timeout_s: float = 4.5) -> dict[str, Any]:
    """Verify a beta invite code (or master token) against `POST /api/beta/verify`."""
    tok = sanitize_env_value(token)
    if not tok or tok.lower() in INVITE_PLACEHOLDER_TOKENS:
        return {"ok": False, "reason_code": "empty", "message": "请先粘贴你的专属体验码。"}
    url = _build_gateway_api_url(ws_url, "/api/beta/verify")
    payload = json.dumps({"token": tok}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {tok}",
            "User-Agent": f"QwenDive-BetaClient/{_client_app_version()}",
        },
        method="POST",
    )
    try:
        if __package__:
            from .tls_pinning import resolve_pinned_cert_sha256, urlopen_pinned
        else:
            from tls_pinning import resolve_pinned_cert_sha256, urlopen_pinned
        pin = resolve_pinned_cert_sha256()
        opener_ctx = urlopen_pinned(req, timeout=timeout_s, allow_self_signed=True, cert_sha256=pin) if pin else urllib.request.urlopen(req, timeout=timeout_s, context=_ssl_context_for_url(url, allow_self_signed=True))
        with opener_ctx as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(data, dict):
                return data
            return {"ok": True, "reason_code": "ok", "message": "验证通过"}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="ignore")
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("message"):
                return data
        except Exception:
            pass
        if exc.code == 404:
            return {"ok": True, "reason_code": "legacy_gateway", "message": "服务端为旧版网关，将在连接时核验密钥。"}
        if exc.code in (401, 403):
            return {"ok": False, "reason_code": "invalid", "message": f"体验码无效、已过期或已停用（HTTP {exc.code}）。"}
        return {"ok": False, "reason_code": f"http_{exc.code}", "message": f"服务器返回异常状态 HTTP {exc.code}。"}
    except Exception as exc:
        return {
            "ok": False,
            "reason_code": "network",
            "message": f"暂时无法连接到体验服务器，请检查网络后重试（{type(exc).__name__}）。",
        }


def _client_app_version() -> str:
    try:
        if __package__:
            from .version import APP_VERSION
        else:
            from version import APP_VERSION
        return APP_VERSION
    except Exception:
        return "0.6"


def _ssl_context_for_url(url: str, *, allow_self_signed: bool = False) -> ssl.SSLContext | None:
    if not url.lower().startswith("https://"):
        return None
    if allow_self_signed:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()


def probe_gateway(ws_url: str, timeout_s: float = 3.5, token: str = "") -> ProbeStatus:
    """Probe the QwenDive Gateway `/api/health` endpoint (and optionally verify beta invite code)."""
    health_url = _build_gateway_health_url(ws_url)
    t0 = time.perf_counter()
    req = urllib.request.Request(health_url, headers={"User-Agent": f"QwenDive-Settings/{_client_app_version()}"})
    try:
        if __package__:
            from .tls_pinning import resolve_pinned_cert_sha256, urlopen_pinned
        else:
            from tls_pinning import resolve_pinned_cert_sha256, urlopen_pinned
        pin = resolve_pinned_cert_sha256()
        opener_ctx = urlopen_pinned(req, timeout=timeout_s, allow_self_signed=True, cert_sha256=pin) if pin else urllib.request.urlopen(req, timeout=timeout_s, context=_ssl_context_for_url(health_url, allow_self_signed=True))
        with opener_ctx as resp:
            ms = (time.perf_counter() - t0) * 1000.0
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
            ver = body.get("version", "?")
            model = body.get("vlm_model", "?")
            vlm_ok = body.get("vlm_ok", False)
            effort = body.get("reasoning_effort", "none")
            seats = ""
            if "active_sessions" in body and "max_sessions" in body:
                seats = f" · 在线 {body['active_sessions']}/{body['max_sessions']}"
            tok_clean = sanitize_env_value(token)
            if tok_clean and body.get("multi_user_enabled"):
                vres = verify_invite_code(ws_url, tok_clean, timeout_s=min(timeout_s, 3.0))
                if not vres.get("ok"):
                    return ProbeStatus(
                        False,
                        f"网关在线但体验码未通过 ({ms:.0f} ms)",
                        str(vres.get("message") or "体验码无效或已过期"),
                        ms,
                    )
                ulbl = vres.get("user_label") or ""
                if ulbl:
                    seats += f" · 账号:{ulbl}"
            if vlm_ok:
                return ProbeStatus(True, f"网关已连通 ({ms:.0f} ms)", f"v{ver} · 模型 {model} 在线 · 推理档位 {effort}{seats}", ms)
            return ProbeStatus(False, f"网关已启动但模型未就绪 ({ms:.0f} ms)", f"v{ver} · 配置模型 {model} 暂不可达，请核对后端 URL / API Key{seats}", ms)
    except urllib.error.HTTPError as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return ProbeStatus(False, f"网关返回 HTTP {exc.code}", f"地址：{health_url}", ms)
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        host = (urlsplit(health_url).hostname or "").lower()
        hint = "请先运行 server\\scripts\\start_gateway_win.bat 启动本机网关。" if is_local_host(host) else "请检查服务器地址、8151 端口放行与网络连通性。"
        return ProbeStatus(False, "网关未连通", f"{hint}（{type(exc).__name__}: {str(exc)[:80]}）", ms)


def probe_model_endpoint(vlm_url: str, api_key: str = "", timeout_s: float = 4.5) -> ProbeStatus:
    """Probe the configured VLM / Cloud OpenAI-compatible endpoint (`/models`) with Bearer auth."""
    base = sanitize_env_value(vlm_url).rstrip("/")
    if not base:
        return ProbeStatus(False, "未填写模型接口地址", "请先填写 QWENDIVE_VLLM_URL")
    models_url = f"{base}/models"
    headers = {"User-Agent": f"QwenDive-Settings/{_client_app_version()}"}
    key = sanitize_env_value(api_key)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    t0 = time.perf_counter()
    req = urllib.request.Request(models_url, headers=headers)
    is_local = is_local_host(urlsplit(models_url).hostname or "")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s, context=_ssl_context_for_url(models_url, allow_self_signed=is_local)) as resp:
            ms = (time.perf_counter() - t0) * 1000.0
            raw = resp.read().decode("utf-8", errors="ignore")
            try:
                data = json.loads(raw)
                n_models = len(data.get("data") or [])
                detail = f"认证通过，接口返回 {n_models} 个可用模型。" if n_models else "认证与网络连通正常。"
            except Exception:
                detail = "接口返回 HTTP 200，连通正常。"
            return ProbeStatus(True, f"模型接口已连通 ({ms:.0f} ms)", detail, ms)
    except urllib.error.HTTPError as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        if exc.code in (401, 403):
            return ProbeStatus(False, f"模型鉴权失败 (HTTP {exc.code})", "API Key 无效、过期或无该模型权限，请核对 QWENDIVE_API_KEY。", ms)
        if not is_local and exc.code in (404, 405):
            # Some OpenAI-compatible gateways disable GET /models even when auth & endpoint are valid.
            return ProbeStatus(True, f"云端端点可达 ({ms:.0f} ms)", f"端点已响应 (HTTP {exc.code})，未报鉴权错误。", ms)
        return ProbeStatus(False, f"模型接口返回 HTTP {exc.code}", f"地址：{models_url}", ms)
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        if is_local:
            return ProbeStatus(False, "本地模型端口未就绪", f"若连接远端 GPU 服务器，网关跑在远端时本机无需开启 8145（可只看上方「网关」状态）。", ms)
        return ProbeStatus(False, "模型接口无法连接", f"请检查网络/代理与接口地址（{type(exc).__name__}: {str(exc)[:80]}）。", ms)


def probe_connections(values: dict[str, str], timeout_s: float = 4.0) -> tuple[ProbeStatus, ProbeStatus]:
    """Run both gateway health probe and model endpoint probe."""
    gw = probe_gateway(
        values.get("QWENDIVE_SERVER", ""),
        timeout_s=min(timeout_s, 3.5),
        token=values.get("QWENDIVE_TOKEN", ""),
    )
    vlm_url = sanitize_env_value(values.get("QWENDIVE_VLLM_URL", ""))
    srv_host = (urlsplit(values.get("QWENDIVE_SERVER", "")).hostname or "").lower()
    vlm_host = (urlsplit(vlm_url).hostname or "").lower()
    # When pointing to a remote GPU gateway, the gateway already checks its own loopback 127.0.0.1:8145 vLLM!
    if srv_host and not is_local_host(srv_host) and vlm_host and is_local_host(vlm_host):
        if gw.ok:
            llm = ProbeStatus(True, "远端模型已由网关确认在线", "vLLM 运行在远端 GPU 服务器回环端口，已通过上方网关自检。")
        else:
            llm = ProbeStatus(False, "等待远端网关连通后自动核验", "vLLM 运行在远端服务器本机端口，先确保上方网关已连通。")
    else:
        llm = probe_model_endpoint(vlm_url, values.get("QWENDIVE_API_KEY", ""), timeout_s=timeout_s)
    return gw, llm
