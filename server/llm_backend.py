"""Unified OpenAI-compatible LLM backend adapter for vLLM, Alibaba Cloud Bailian (DashScope), llama.cpp, and OpenAI.

Allows zero-code switching via `.env`:
  - Local vLLM (default): XGrammar `json_schema` + `reasoning_effort: "none"` + `chat_template_kwargs: {"enable_thinking": false}`
  - Alibaba Cloud Bailian / DashScope (`dashscope.aliyuncs.com`, e.g. `qwen3.8-flash`, `qwen3-vl-plus`):
      `Authorization: Bearer <QWENDIVE_API_KEY>` + top-level `enable_thinking: false` + auto fallback if `json_schema` is rejected
  - Generic OpenAI-compatible cloud APIs (OpenRouter, SiliconFlow, OpenAI, llama.cpp):
      Standard payload + automatic HTTP 400 downgrade (`json_schema` -> `json_object` -> plain JSON)
"""
from __future__ import annotations

import ipaddress
import os
from typing import Any
from urllib.parse import urlsplit

# Per-backend runtime capability downgrades learned on HTTP 400 (avoids repeated failed retries).
# Keys: base_url -> set of disabled features: {"json_schema", "json_object", "enable_thinking", "vllm_kwargs"}
_DISABLED_FEATURES: dict[str, set[str]] = {}


VALID_REASONING_EFFORTS = ("none", "auto", "low", "medium", "high", "xhigh")
_ACTIVE_THINKING_EFFORTS = ("low", "medium", "high", "xhigh")


def resolve_reasoning_effort_config(default: str = "none") -> str:
    raw = os.environ.get("QWENDIVE_REASONING_EFFORT", default).strip().lower()
    return raw if raw in VALID_REASONING_EFFORTS else default


def resolve_complex_reasoning_effort(default: str = "low") -> str:
    raw = os.environ.get("QWENDIVE_COMPLEX_REASONING_EFFORT", default).strip().lower()
    return raw if raw in _ACTIVE_THINKING_EFFORTS else default


def resolve_thinking_max_tokens(default: int = 1800) -> int:
    try:
        val = int(os.environ.get("QWENDIVE_THINKING_MAX_TOKENS", str(default)))
        return max(600, min(4096, val))
    except (TypeError, ValueError):
        return default


def resolve_api_key() -> str:
    return (
        os.environ.get("QWENDIVE_API_KEY")
        or os.environ.get("DASHSCOPE_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()


def resolve_backend_base_url() -> str:
    return (
        os.environ.get("QWENDIVE_VLLM_URL")
        or os.environ.get("DASHSCOPE_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "http://127.0.0.1:8145/v1"
    ).strip().rstrip("/")


def _is_local_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h or h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return h.endswith(".local") or "." not in h


def detect_api_style(base_url: str, configured: str | None = None) -> str:
    style = (configured if configured is not None else os.environ.get("QWENDIVE_API_STYLE", "auto")).strip().lower()
    if style in ("vllm", "dashscope", "openai"):
        return style
    host = (urlsplit(base_url).hostname or "").lower()
    if "dashscope" in host or "aliyuncs.com" in host:
        return "dashscope"
    if _is_local_host(host):
        return "vllm"
    return "openai"


def build_auth_headers(api_key: str | None = None) -> dict[str, str]:
    key = resolve_api_key() if api_key is None else api_key.strip()
    if not key:
        return {}
    return {"Authorization": f"Bearer {key}"}


def mark_feature_unsupported(base_url: str, feature: str) -> None:
    _DISABLED_FEATURES.setdefault(base_url.rstrip("/"), set()).add(feature)


def reset_capabilities() -> None:
    _DISABLED_FEATURES.clear()


def build_chat_payload(
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    *,
    temperature: float = 0.1,
    max_tokens: int = 360,
    stream: bool = False,
    schema_name: str | None = None,
    schema: dict[str, Any] | None = None,
    api_style: str | None = None,
    disable_thinking: bool = True,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    style = detect_api_style(base_url, api_style)
    disabled = _DISABLED_FEATURES.get(base_url.rstrip("/"), set())

    effort = (reasoning_effort or "").strip().lower()
    if effort not in ("none", *_ACTIVE_THINKING_EFFORTS):
        effort = "none" if disable_thinking else "low"

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": stream,
    }

    if effort == "none":
        if style == "vllm" and "vllm_kwargs" not in disabled:
            payload["reasoning_effort"] = "none"
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        elif style == "dashscope" and "enable_thinking" not in disabled:
            payload["enable_thinking"] = False
    else:
        if style == "vllm" and "vllm_kwargs" not in disabled:
            payload["reasoning_effort"] = effort
            payload["chat_template_kwargs"] = {"enable_thinking": True}
        elif style == "dashscope" and "enable_thinking" not in disabled:
            payload["enable_thinking"] = True
        elif style == "openai" and "reasoning_effort" not in disabled:
            payload["reasoning_effort"] = effort

    if schema is not None and schema_name:
        if "json_schema" not in disabled:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema},
            }
        elif "json_object" not in disabled:
            payload["response_format"] = {"type": "json_object"}

    return payload


def downgrade_on_bad_request(base_url: str, payload: dict[str, Any], error_text: str = "") -> bool:
    """Record the highest-risk unsupported parameter after an HTTP 400 and return True if caller should retry."""
    key = base_url.rstrip("/")
    disabled = _DISABLED_FEATURES.setdefault(key, set())
    low = (error_text or "").lower()

    if "chat_template_kwargs" in payload and (
        "chat_template_kwargs" in low or "reasoning_effort" in low or "extra_forbidden" in low or "unrecognized" in low
    ):
        disabled.add("vllm_kwargs")
        return True
    if "reasoning_effort" in payload and "chat_template_kwargs" not in payload and (
        "reasoning_effort" in low or "extra_forbidden" in low or "unrecognized" in low or "unknown" in low
    ):
        disabled.add("reasoning_effort")
        return True
    if "enable_thinking" in payload and ("enable_thinking" in low or "thinking" in low):
        disabled.add("enable_thinking")
        return True
    rf = payload.get("response_format") or {}
    if rf.get("type") == "json_schema" and "json_schema" not in disabled:
        disabled.add("json_schema")
        return True
    if rf.get("type") == "json_object" and "json_object" not in disabled:
        disabled.add("json_object")
        return True
    if "chat_template_kwargs" in payload and "vllm_kwargs" not in disabled:
        disabled.add("vllm_kwargs")
        return True
    if "reasoning_effort" in payload and "reasoning_effort" not in disabled:
        disabled.add("reasoning_effort")
        return True
    if "enable_thinking" in payload and "enable_thinking" not in disabled:
        disabled.add("enable_thinking")
        return True
    return False
