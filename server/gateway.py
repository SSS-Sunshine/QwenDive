"""QwenDive-Gateway v5.0 — Ultra-Lean 0-GPU Full-Duplex Desktop Co-Pilot Gateway (`:8151` HTTPS/WSS).

Core Capabilities:
  1. Single NAT Port (`8151/TCP`) Dual-WSS Transport:
       - `/ws/skydive-native`: Full-duplex control, edge ASR transcripts, UIA trees, episodic memory & actions
       - `/ws/skydive-video` : Dedicated parallel 1080p H.264 AUD stream (zero head-of-line blocking)
  2. Native vLLM XGrammar `json_schema` decoding with `enable_thinking: False` -> 100% valid JSON
  3. StructAgent / Agent-S2 Causal State Ledger (`plan / completed / next_step`) + Post-Action Fresh Frame Sync
  4. Anti-Fake-Explain Guard + Live Mid-Flight Steering (`live_steering`) vs Chained Task Queuing (`turn_queue`)
  5. 0 MiB GPU footprint in default CPU-gateway mode (`QWENDIVE_CPU_GATEWAY=1`) when ASR/VAD/CAM++ run on laptop edge.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import struct
import time
import uuid
import zlib
from typing import Any

import av
import httpx
import numpy as np
from PIL import Image
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

if __package__:
    from .approval import contains_sensitive_command, voice_decision
    from .duplex_lanes import (
        DEFAULT_LANES,
        LaneManager,
        LaneSlot,
        SharedDuplexContext,
        SpeculativeResult,
        VllmBackendPool,
        clamp_max_lanes,
        classify_duplex_intent,
        extract_partial_json_string,
        parse_vllm_urls,
    )
    from .voice_pipeline import (
        DualStreamingTTS,
        SenseVoiceASR,
        SileroStreamVAD,
        fast_addressee_screen,
        has_early_preempt,
        is_in_call_app,
    )
else:
    from approval import contains_sensitive_command, voice_decision
    from duplex_lanes import (
        DEFAULT_LANES,
        LaneManager,
        LaneSlot,
        SharedDuplexContext,
        SpeculativeResult,
        VllmBackendPool,
        clamp_max_lanes,
        classify_duplex_intent,
        extract_partial_json_string,
        parse_vllm_urls,
    )
    from voice_pipeline import (
        DualStreamingTTS,
        SenseVoiceASR,
        SileroStreamVAD,
        fast_addressee_screen,
        has_early_preempt,
        is_in_call_app,
    )

SYSTEM2_VLLM_URL = os.environ.get("QWENDIVE_VLLM_URL", "http://127.0.0.1:8145/v1").rstrip("/")
SYSTEM2_VLLM_URLS = parse_vllm_urls(os.environ.get("QWENDIVE_VLLM_URLS"), SYSTEM2_VLLM_URL)
SYSTEM2_MODEL = os.environ.get("QWENDIVE_VLLM_MODEL", "Qwen4-35B-A3B-FP8")
DEFAULT_MAX_LANES = clamp_max_lanes(os.environ.get("QWENDIVE_MAX_LANES"), DEFAULT_LANES)
LAPTOP_AGENT_TOKEN = os.environ.get("QWENDIVE_TOKEN", os.environ.get("SKYDIVE_AGENT_TOKEN", "qwendive-dev-token"))

app = FastAPI(title="QwenDive-Gateway", version="5.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
CPU_GATEWAY_ONLY = os.environ.get("QWENDIVE_CPU_GATEWAY", "1") == "1"

_asr: SenseVoiceASR | None = None
_tts: DualStreamingTTS | None = None
_vllm_pool = VllmBackendPool(SYSTEM2_VLLM_URLS)
_http = httpx.AsyncClient(
    timeout=httpx.Timeout(45.0, connect=5.0),
    limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
)
_native_sessions: dict[str, "NativeSkydiveSession"] = {}

# Precomputed G.711 u-law -> int16 PCM lookup table (zero-dependency 0.1ms decode for 3x smaller voice!)
def _build_ulaw_table() -> np.ndarray:
    u = (~np.arange(256, dtype=np.int32)) & 0xFF
    sign = u & 0x80
    exp = (u >> 4) & 0x07
    mant = u & 0x0F
    t = ((mant << 3) + 0x84) << exp
    t = np.where(sign != 0, 0x84 - t, t - 0x84)
    return t.astype(np.int16)

_ULAW_TO_PCM16 = _build_ulaw_table()


def decode_compressed_ulaw_to_pcm16(payload: bytes) -> bytes:
    raw_u = zlib.decompress(payload)
    idx = np.frombuffer(raw_u, dtype=np.uint8)
    return _ULAW_TO_PCM16[idx].tobytes()


class H264LiveDecoder:
    """Zero-latency stateful PyAV H.264 Annex-B AU decoder (0-frame delay, <2 ms/frame at 1920x1080)."""

    AUD = b"\x00\x00\x00\x01\x09"

    def __init__(self) -> None:
        self.codec = av.CodecContext.create("h264", "r")
        # CRITICAL: thread_count=1 disables FF_THREAD_FRAME (which buffers 16+ frames on high-core servers!)
        self.codec.thread_count = 1
        self.frames_decoded = 0
        self.decode_errors = 0

    def feed(self, chunk: bytes) -> Image.Image | None:
        if not chunk:
            return None
        latest_im: Image.Image | None = None
        try:
            if chunk.startswith(self.AUD):
                # Clean complete Access Unit framed by client on AUD (00 00 00 01 09) -> zero parse fragmentation!
                for frame in self.codec.decode(av.Packet(chunk)):
                    self.frames_decoded += 1
                    latest_im = frame.to_image()
            else:
                for pkt in self.codec.parse(chunk):
                    for frame in self.codec.decode(pkt):
                        self.frames_decoded += 1
                        latest_im = frame.to_image()
        except Exception as e:
            self.decode_errors += 1
            if self.decode_errors <= 5:
                print(f"[H264] decode note #{self.decode_errors}: {e}", flush=True)
        return latest_im


def _ensure_voice_models() -> tuple[SenseVoiceASR | None, DualStreamingTTS | None]:
    global _asr, _tts
    if CPU_GATEWAY_ONLY:
        # QwenDive v5.0 Lean 2-GPU Architecture: ASR + VAD + Voiceprint run on laptop edge (~20 ms)!
        # Gateway uses 0 MiB GPU so ONLY GPU 6+7 (Qwen4-35B-A3B-FP8) are occupied!
        return None, None
    if _asr is None:
        _asr = SenseVoiceASR()
    if _tts is None:
        _tts = DualStreamingTTS()
    return _asr, _tts


@app.on_event("startup")
async def on_startup() -> None:
    await asyncio.to_thread(_ensure_voice_models)


@app.on_event("shutdown")
async def on_shutdown() -> None:
    await _http.aclose()


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    """Robustly extract top-level JSON object (even with nested `actions: [...]` list)."""
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.S).strip()
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(s[start : i + 1])
                    except Exception:
                        return None
    return None


# Keep schema decoding and shorthand normalization in sync.
BATCH_TIMEOUT_S = 18.0
BATCH_REPLY_RESERVE_S = 2.0

ACTION_TYPES = [
    "key_down", "key_up", "key_hold", "mouse_down", "mouse_up", "mouse_hold",
    "mouse_move_relative", "drag", "release_all",
    "focus_window", "open_app", "click", "double_click", "right_click", "type",
    "hotkey", "scroll", "wait", "annotate", "callout", "bg_subtask", "recall_memory",
]

# Constrain the planner response to the desktop action schema.
QWENDIVE_STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "addressed": {"type": "boolean"},
        "reason": {"type": "string"},
        "plan": {"type": "array", "items": {"type": "string"}},
        "completed": {"type": "array", "items": {"type": "string"}},
        "next_step": {"type": "string"},
        "progress": {"type": "string"},
        "done": {"type": "boolean"},
        "sensitive": {"type": "boolean"},
        "speak": {"type": "string"},
        "explanation": {"type": "string"},
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "act": {
                        "type": "string",
                        "enum": ACTION_TYPES,
                    },
                    "app": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "text": {"type": "string"},
                    "title": {"type": "string"},
                    "clear": {"type": "boolean"},
                    "press_enter": {"type": "boolean"},
                    "click_first": {"type": "boolean"},
                    "keys": {"type": "array", "items": {"type": "string"}},
                    "key": {"type": "string"},
                    "button": {"type": "string", "enum": ["left", "right"]},
                    "dx": {"type": "integer"},
                    "dy": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                    "ms": {"type": "integer"},
                    "circle": {"type": "boolean"},
                    "duration_ms": {"type": "integer"},
                    "cmd": {"type": "string"},
                    "query": {"type": "string"},
                    "minutes": {"type": "number"},
                    "label": {"type": "string"},
                },
                "required": ["act"],
            },
        },
    },
    "required": ["addressed", "done", "sensitive", "speak", "actions"],
}

# Static prefix-cached system prompts (cached permanently in vLLM GPU HBM + XGrammar schema-enforced!)
# Combines StructAgent/Agent-S2 Causal State Ledger (`plan`/`completed`/`next_step`) + UIA + Callouts!
_SKYDIVE_SYSTEM_BASE = (
    "You are QwenDive (千跃), an autonomous full-duplex Windows voice-and-screen co-pilot capable of BOTH instant actions and multi-step long-horizon tasks.\n"
    "FIRST decide whether the user is speaking TO YOU (addressed=true) OR talking to another person / on a call / muttering to themselves (addressed=false).\n"
    "Follow the exact JSON schema strictly:\n"
    '- If NOT addressed to you: {"addressed":false,"reason":"简短原因","done":true,"sensitive":false,"speak":"","actions":[]}\n'
    '- If addressed to you: maintain a clear `plan` (2-4 concise milestones for multi-step goals), `completed` (finished milestones), `next_step` (what remains AFTER this step; "" ONLY when entire goal is visually complete!), `progress` (e.g. "1/3"), `done` (true ONLY when ALL milestones in `plan` are visually complete!), `sensitive`, `speak` (<=24字极简状态, empty "" during intermediate steps), and `actions`.\n'
    "Valid action objects (normalized coords 0..1000 — prefer exact UIA coordinates when matching UIA controls are listed!):\n"
    '  {"act":"focus_window","app":"Antigravity|msedge|Code|notepad|WeChat|...","label":"切换到已打开窗口"}\n'
    '  {"act":"open_app","app":"notepad|calc|msedge|chrome|explorer|cmd|powershell|settings|https://...","label":"打开应用或网页"}\n'
    '  {"act":"click","x":500,"y":500,"label":"点击"}\n'
    '  {"act":"double_click","x":500,"y":500,"label":"双击"}\n'
    '  {"act":"right_click","x":500,"y":500,"label":"右键"}\n'
    '  {"act":"type","x":500,"y":500,"text":"内容","clear":false,"press_enter":false,"click_first":true,"label":"输入"}\n'
    '  {"act":"hotkey","keys":["ctrl","c"],"label":"快捷键"}\n'
    '  {"act":"scroll","x":500,"y":500,"dy":-450,"label":"滚动"}\n'
    '  {"act":"key_hold","key":"w","duration_ms":1000} or {"act":"mouse_hold","button":"left","duration_ms":500} at current cursor (left/right).\n'
    '  {"act":"mouse_move_relative","dx":300,"dy":-20,"duration_ms":250} for camera motion, signed input deltas ±5000, positive right/down, not degrees.\n'
    '  {"act":"drag","x":200,"y":300,"x2":600,"y2":300,"duration_ms":400} left drag, normalized endpoints.\n'
    '  For simultaneous actions use key_down/key_up (key) or mouse_down/mouse_up (button) around moves or waits in ONE batch. Pair all downs. release_all ends holds. Gesture duration_ms 1..5000, total continuous hold <6s. Keep each batch below 16s including waits.\n'
    '  {"act":"wait","ms":500,"label":"等待加载"}\n'
    '  {"act":"annotate","x":500,"y":500,"label":"短标记"}\n'
    '  {"act":"callout","x":500,"y":500,"title":"卡片标题","text":"必填60~180字干货讲解，基于屏幕真实内容写清是什么/怎么用/核心特点，绝不能写空话！","circle":true,"duration_ms":14000}\n'
    '  {"act":"bg_subtask","title":"任务简名","cmd":"PowerShell只读/诊断命令","label":"后台执行"}\n'
    '  {"act":"recall_memory","query":"关键词","minutes":60,"label":"回溯记忆"}\n'
    "Rules:\n"
    "1. SWITCH TO EXISTING DESKTOP APPS WITH `focus_window` FIRST! ALWAYS inspect `WINS` (format: `ProcessName.exe | WindowTitle`) BEFORE guessing any URL! If the user mentions an app like `Antigravity` / `VS Code` / `Edge` / `WeChat` that is ALREADY open in `WINS` (e.g. `Antigravity.exe | ...`), NEVER open a fake website like `anti.gravity.engineering` — IMMEDIATELY call `{\"act\":\"focus_window\",\"app\":\"Antigravity\"}`!\n"
    "2. LIVE USER STEERING HAS HIGHEST PRIORITY: If `LIVE_USER_STEERING` is present, IMMEDIATELY obey the user's mid-flight correction and abandon any wrong path!\n"
    "3. AUTONOMOUS LONG-HORIZON STATE LEDGER: Maintain `plan`, `completed`, `next_step`. NEVER set `done:true` until EVERY milestone is VISIBLY COMPLETE on screen! Keep waits short (`<=800ms`, or `1200ms` after opening URLs).\n"
    "4. REAL EXPLANATIONS ONLY (NEVER FAKE-EXPLAIN!): When user asks to 讲解/总结/解释/介绍 what is on screen, DO NOT just say '已为你讲解' or keep scrolling endlessly! IMMEDIATELY read the actual visible content on screen and write a real 60-160 Chinese-char explanation in BOTH `explanation` AND `callout.text` placed beside the content (`x:520, y:360` or target coords), then set `done:true`!\n"
    "5. DIRECT URL JUMPS: GitHub search -> `https://github.com/search?q=<kw>&type=repositories`, Bilibili -> `https://search.bilibili.com/all?keyword=<kw>`, Baidu -> `https://www.baidu.com/s?wd=<kw>`.\n"
    "6. SELECTIVE EXECUTION: Only return `addressed:false` on unmistakable third-party human chat / meeting talk. NEVER ignore user corrections or complaints.\n"
    "7. UIA GROUNDING & STUCK RECOVERY: Prefer exact `(x,y)` from `UIA_CONTROLS`. If `STUCK_WARNING` appears, NEVER repeat the same failed action — switch strategy immediately!"
)

COMPOUND_GOAL_HINTS = (
    "并", "然后", "接着", "再", "点进", "点开", "进去", "播放", "全屏", "找到", "下载", "写进", "总结", "发给", "回复", "选择", "第一个", "第二个",
)


def _is_compound_goal(text: str) -> bool:
    return any(k in text for k in COMPOUND_GOAL_HINTS)

PLAN_MODE_KEYWORDS = (
    "后台", "整理", "分析", "查日志", "跑测试", "pytest", "git", "脚本", "代码", "文件", "目录", "排查",
    "回想", "分钟前", "刚才那个", "对比", "然后", "接着", "并且", "再把", "点进", "点开", "进去", "找到", "总结写",
)


def _should_use_planning_mode(text: str, step: int = 1) -> bool:
    if step >= 2:
        return True
    low = text.lower()
    return any(k in low for k in PLAN_MODE_KEYWORDS)

SKYDIVE_SYSTEM_CONTROL = _SKYDIVE_SYSTEM_BASE + "\nMODE: LIVE CONTROL — act fast with 1-4 batched actions when addressed=true."
SKYDIVE_SYSTEM_ANNOTATE = _SKYDIVE_SYSTEM_BASE + "\nMODE: ANNOTATE-ONLY — DO NOT click or type! Only use `annotate` and `speak` when addressed=true."
SKYDIVE_SYSTEM_PARALLEL_QA = (
    "You are QwenDive's PARALLEL READ-ONLY QA LANE running concurrently alongside other lanes.\n"
    "Output ONLY valid JSON matching the schema. Keep `actions` empty or a single `callout`.\n"
    "Rules:\n"
    "1. NEVER repeat, narrate, or perform the peer actuator lane's desktop actions (e.g. do NOT say '先打开记事本'). "
    "Use ACTIVE_PEER_LANES and SHARED_CONTEXT ONLY to resolve pronouns like '刚才那个/这个主题/刚才提到的内容/上面的报错'.\n"
    "2. Put a direct, concrete, substantive answer (40~180 Chinese chars) to GOAL_UTTERANCE inside `explanation` "
    "(and inside `callout.text` if pointing at screen content). NEVER output empty filler like '好的，这是两个建议的标题' without giving the actual titles/content!\n"
    "3. Set `done=true`, `addressed=true`, and put a concise <=24 char summary in `speak`."
)


def _normalize_actions(raw_actions: Any) -> list[dict[str, Any]]:
    """Normalize both canonical `{"act": ...}` and compact shorthand dicts safely."""
    if not isinstance(raw_actions, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_actions:
        if not isinstance(item, dict):
            continue
        if item.get("act"):
            out.append(item)
            continue
        for k in ACTION_TYPES:
            if k in item:
                a = dict(item)
                val = a.pop(k)
                a["act"] = k
                if k == "open_app" and isinstance(val, str):
                    a.setdefault("app", val)
                elif k == "wait" and isinstance(val, (int, float)):
                    a.setdefault("ms", int(val))
                elif k == "hotkey" and isinstance(val, list):
                    a.setdefault("keys", val)
                elif isinstance(val, (list, tuple)) and len(val) >= 2:
                    a.setdefault("x", val[0])
                    a.setdefault("y", val[1])
                out.append(a)
                break
    return out


def _is_explain_request(text: str) -> bool:
    return any(k in text for k in ("讲解", "解释", "总结", "介绍", "啥意思", "什么意思", "讲一下", "说说这个"))


def _is_lazy_meta_text(text: str) -> bool:
    s = (text or "").strip()
    if len(s) < 26:
        return True
    return any(p in s for p in ("已为你讲解", "已讲解", "已总结", "已解释", "已找到并讲解")) and len(s) < 42


async def _generate_real_screen_explanation(frame_b64: str, user_text: str, fg: str) -> str:
    """Guaranteed high-quality visual explanation directly grounded in the 1080p screen (ZERO fake meta-filler!)."""
    payload = {
        "model": SYSTEM2_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是 QwenDive 桌面视觉讲解助手。直接根据截图里真实显示的文字、项目、代码或界面内容，"
                    "用 80~160 字干练中文讲清「它是什么、核心功能/架构、关键亮点」。禁止说「已为你讲解」「好的我来讲解」等空话，直接输出干货！"
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{frame_b64}"}},
                    {"type": "text", "text": f"当前窗口：{fg}\n用户想了解：{user_text}\n请直接基于屏幕内容给出干货讲解："},
                ],
            },
        ],
        "temperature": 0.2,
        "max_tokens": 260,
        "stream": False,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
    }
    try:
        r = await _http.post(f"{SYSTEM2_VLLM_URL}/chat/completions", json=payload, timeout=18.0)
        r.raise_for_status()
        txt = (r.json()["choices"][0]["message"].get("content") or "").strip()
        return re.sub(r"[`*_#]+", "", txt)[:220]
    except Exception:
        return ""


async def _plan_skydive_windows_batch(
    frame_b64: str,
    user_text: str,
    history: list[str],
    win_ctx: dict[str, Any],
    annotate_only: bool = False,
    addressee_ctx: dict[str, Any] | None = None,
    *,
    on_stream_text: Any = None,
    backend_url: str | None = None,
    qa_lane_mode: bool = False,
) -> tuple[dict[str, Any] | None, float, str]:
    """Plan a desktop step using the current UI tree, screen and conversation context."""
    sw = int(win_ctx.get("screen_w", 2560))
    sh = int(win_ctx.get("screen_h", 1440))
    fg = win_ctx.get("foreground_title", "(unknown)")
    open_wins = win_ctx.get("open_windows", [])[:8]
    uia_raw = win_ctx.get("uia") or []
    uia_str = " ".join(
        f"#{e.get('id')}{e.get('t')}\"{str(e.get('n',''))[:18]}\"({e.get('x')},{e.get('y')})"
        for e in uia_raw[:28]
    ) or "none"
    hist_txt = " | ".join(history[-5:]) if history else "none"
    actx = addressee_ctx or {}
    call_app = is_in_call_app(fg) or any(is_in_call_app(w) for w in open_wins[:3])
    overheard = " | ".join(actx.get("recent_overheard", [])[-4:]) or "none"
    mem_recent = " ; ".join(actx.get("memory_recent", [])[-5:]) or "none"
    last_age = actx.get("last_turn_age_s", 999.0)
    last_ai = actx.get("last_ai_said", "")
    prox = actx.get("proximity", "close")
    vp_zone = actx.get("voiceprint_zone", "owner")
    force_addr = bool(actx.get("force_addressed", False))
    drew_ink = bool(actx.get("user_drew_ink", False))
    aed = actx.get("aed_tags") or []

    use_plan = _should_use_planning_mode(user_text, step=int(actx.get("step", 1)))
    track = "plan" if use_plan else "fast"

    if qa_lane_mode:
        sys_prompt = SKYDIVE_SYSTEM_PARALLEL_QA
    else:
        sys_prompt = SKYDIVE_SYSTEM_ANNOTATE if annotate_only else SKYDIVE_SYSTEM_CONTROL
    step_num = int(actx.get("step", 1))
    stuck_hint = str(actx.get("stuck_hint", ""))
    ledger_plan = actx.get("goal_plan") or []
    ledger_done = actx.get("goal_completed") or []
    live_steer = actx.get("live_steering") or []
    shared_ctx_block = str(actx.get("shared_context") or "").strip()
    user_prompt = (
        f"STEP:{step_num}/10 MODE:{track} SCREEN:{sw}x{sh} FG:{fg} CALL_APP:{str(call_app).lower()} USER_DREW_INK:{str(drew_ink).lower()}\n"
        f"WINS:{json.dumps(open_wins, ensure_ascii=False)}\n"
        f"UIA_CONTROLS:{uia_str}\n"
        f"STATE_LEDGER: plan={json.dumps(ledger_plan, ensure_ascii=False)} completed={json.dumps(ledger_done, ensure_ascii=False)}\n"
        f"CONV: last_ai_age={last_age:.1f}s last_ai={last_ai!r} proximity={prox} vp={vp_zone} aed={aed} force_addressed={str(force_addr).lower()}\n"
        f"{(shared_ctx_block + chr(10)) if shared_ctx_block else ''}"
        f"MEMORY_RECENT:{mem_recent}\n"
        f"RECENT_HEARD:{overheard}\n"
        f"HIST:{hist_txt}\n"
        f"{('URGENT_LIVE_USER_STEERING:' + ' | '.join(live_steer) + chr(10)) if live_steer else ''}"
        f"{('STUCK_WARNING:' + stuck_hint + chr(10)) if stuck_hint else ''}"
        f"GOAL_UTTERANCE:{user_text}"
    )

    text_only_mode = os.environ.get("QWENDIVE_TEXT_ONLY_MODEL", "0") == "1" or not frame_b64
    user_content: Any = (
        user_prompt
        if text_only_mode
        else [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{frame_b64}"}},
            {"type": "text", "text": user_prompt},
        ]
    )

    # Both tracks use structured decoding. Planning gets a larger output budget.
    payload: dict[str, Any] = {
        "model": SYSTEM2_MODEL,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.1,
        "max_tokens": 580 if use_plan else 360,
        "stream": True,
        "reasoning_effort": "none",
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "qwendive_step", "schema": QWENDIVE_STEP_SCHEMA},
        },
    }
    t0 = time.perf_counter()
    buf = ""
    chosen_url = backend_url or _vllm_pool.acquire()
    owns_lease = backend_url is None
    ttft_ms: float | None = None
    last_emit_t = 0.0
    last_emitted_text = ""
    try:
        async with _http.stream("POST", f"{chosen_url}/chat/completions", json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                ds = line[6:].strip()
                if ds == "[DONE]":
                    break
                try:
                    ch = json.loads(ds)
                    delta = ch["choices"][0]["delta"].get("content") or ""
                except Exception:
                    continue
                if delta:
                    now_t = time.perf_counter()
                    if ttft_ms is None:
                        ttft_ms = (now_t - t0) * 1000.0
                    buf += delta
                    if on_stream_text is not None and (now_t - last_emit_t) >= 0.08:
                        stream_txt = (
                            extract_partial_json_string(buf, "explanation")
                            or extract_partial_json_string(buf, "text")
                            or extract_partial_json_string(buf, "speak")
                        ).strip()
                        if len(stream_txt) >= 6 and len(stream_txt) >= len(last_emitted_text) + 6:
                            last_emit_t = now_t
                            last_emitted_text = stream_txt
                            try:
                                await on_stream_text(stream_txt, ttft_ms)
                            except Exception:
                                pass
                    parsed = _extract_json_object(buf)
                    if parsed is not None:
                        parsed["actions"] = _normalize_actions(parsed.get("actions"))
                        return parsed, (time.perf_counter() - t0) * 1000.0, track
    finally:
        if owns_lease:
            _vllm_pool.release(chosen_url)
    parsed = _extract_json_object(buf)
    if parsed is not None:
        parsed["actions"] = _normalize_actions(parsed.get("actions"))
    else:
        print(f"[PARSE-WARN] track={track} raw_len={len(buf)} preview={buf[:200]!r}", flush=True)
    return parsed, (time.perf_counter() - t0) * 1000.0, track


@app.get("/api/health")
@app.get("/api/skydive/health")
async def api_health():
    vlm_ok = False
    try:
        r = await _http.get(f"{SYSTEM2_VLLM_URLS[0]}/models", timeout=2.0)
        vlm_ok = r.status_code == 200
    except Exception:
        pass

    return JSONResponse(
        {
            "status": "ok",
            "service": "QwenDive-Gateway",
            "version": "5.1.0",
            "gateway_gpu_usage": "0 MiB (CPU Gateway — Edge SenseVoice + CAM++ on Laptop)" if CPU_GATEWAY_ONLY else "server_voice_enabled",
            "asr_mode": "edge_sensevoice_int8 + cam++_voiceprint" if CPU_GATEWAY_ONLY else (_asr.backend_name if _asr else "initializing"),
            "vlm_url": SYSTEM2_VLLM_URLS[0],
            "vlm_backends": _vllm_pool.inflight_counts(),
            "max_lanes": DEFAULT_MAX_LANES,
            "vlm_model": SYSTEM2_MODEL,
            "vlm_ok": vlm_ok,
            "nat_port_required": "8151/TCP (HTTPS + WSS)",
        }
    )


class NativeSkydiveSession:
    """Unified Full-Duplex Native Windows Desktop Skydive Session (Voice + Vision + Direct OS Actions)."""

    def __init__(self, ws: WebSocket, asr: SenseVoiceASR | None, tts: DualStreamingTTS | None):
        self.ws = ws
        self.asr = asr
        self.tts = tts
        self.vad = SileroStreamVAD() if not CPU_GATEWAY_ONLY else None
        self.send_lock = asyncio.Lock()

        self.safety_mode: str = "smart"  # "smart" (sensitive-only) | "strict" (every batch) | "auto"
        self.listen_mode: str = "smart"  # "smart" (selective addressee gate!) | "wake" (wake-word) | "always"
        self.annotate_only: bool = False
        self.tts_engine: str = "client_sapi"  # Instant crystal-clear native Windows TTS (<20ms, zero garble!)
        self.voice_key: str = "xiaoxiao"
        self.ptt_active: bool = False
        self.last_addressed_ts: float = 0.0
        self.last_ai_said: str = ""
        self.recent_overheard: list[str] = []

        self.turn_id: int = 0
        self.active_task: asyncio.Task | None = None
        self.turn_queue: list[dict[str, Any]] = []  # Chained actuator tasks
        self.live_steering: list[str] = []  # INSTANT mid-flight user corrections injected into step+1!
        self.lanes = LaneManager(max_lanes=DEFAULT_MAX_LANES, on_change=self.send_json)
        self.shared_ctx = SharedDuplexContext(max_entries=16)
        self._last_early_steer: str = ""
        self._last_spec_text: str = ""
        self.pending_exec: dict[str, asyncio.Future] = {}
        self.pending_frame_fut: asyncio.Future | None = None
        self.pending_approval_ev: asyncio.Event | None = None
        self.pending_approval_ok: bool = False
        self.latest_frame_b64: str = ""
        self.canvas_im: Image.Image | None = None
        self.canvas_ts: float = 0.0
        self.canvas_dirty: bool = False
        self.keyframes_rx: int = 0
        self.patches_rx: int = 0
        self.h264_frames_rx: int = 0
        self.bytes_rx: int = 0
        self.h264_dec = H264LiveDecoder()
        self.win_ctx: dict[str, Any] = {"screen_w": 2560, "screen_h": 1440}
        self.history: list[str] = []
        self.closed = False
        self.early_preempt_fired = False
        self._ptt_chunks: list[np.ndarray] = []

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self.closed:
            return
        async with self.send_lock:
            try:
                await self.ws.send_json(payload)
            except Exception:
                self.closed = True

    async def speak(self, turn_id: int, text: str) -> None:
        if self.closed or turn_id != self.turn_id or not text.strip():
            return
        clean_txt = re.sub(r"[`*_#\[\]<>|~]+", "", text).strip()
        if not clean_txt:
            return
        await self.send_json({"type": "state", "state": "speaking", "caption": clean_txt})
        # Lock echo gate immediately before client plays voice so speakers can NEVER re-trigger mic!
        if self.vad is not None:
            self.vad.set_ai_speaking(True)
        if self.tts_engine == "client_sapi" or self.tts is None:
            # Instant (<20ms) zero-garble local Windows SAPI5 playback directly on the user's laptop!
            await self.send_json({"type": "speak_text", "turn_id": turn_id, "text": clean_txt})
            return
        ab, mime, ms = await self.tts.synthesize_clause(clean_txt, engine=self.tts_engine, voice_key=self.voice_key)
        if ab and turn_id == self.turn_id:
            await self.send_json(
                {
                    "type": "tts_audio",
                    "turn_id": turn_id,
                    "mime": mime,
                    "audio_b64": base64.b64encode(ab).decode("ascii"),
                    "text": clean_txt,
                    "tts_ms": round(ms, 1),
                }
            )
        else:
            self.vad.set_ai_speaking(False, tail_cooldown_s=0.1)

    def apply_binary_keyframe(self, payload: bytes) -> None:
        """Apply raw binary Full-HD keyframe (0x01 + <HH w,h + JPEG bytes) — ZERO Base64!"""
        if len(payload) < 5:
            return
        w, h = struct.unpack(">HH", payload[:4])
        img_bytes = payload[4:]
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        if im.size != (w, h):
            im = im.resize((w, h), Image.Resampling.BILINEAR)
        self.canvas_im = im
        self.canvas_ts = time.perf_counter()
        self.canvas_dirty = False
        # Zero re-encode cost when sending keyframe directly to local 127.0.0.1 vLLM!
        self.latest_frame_b64 = base64.b64encode(img_bytes).decode("ascii")
        self.keyframes_rx += 1
        self.bytes_rx += len(payload)
        if self.pending_frame_fut is not None and not self.pending_frame_fut.done():
            self.pending_frame_fut.set_result({"image_b64": self.latest_frame_b64, "win_ctx": self.win_ctx})
            self.pending_frame_fut = None

    def apply_binary_patch(self, payload: bytes) -> None:
        """Patch ONLY the changed dirty rectangle onto the live Full-HD canvas in <1 ms!"""
        if len(payload) < 9 or self.canvas_im is None:
            return
        x, y, pw, ph = struct.unpack(">HHHH", payload[:8])
        patch = Image.open(io.BytesIO(payload[8:])).convert("RGB")
        if patch.size != (pw, ph):
            patch = patch.resize((pw, ph), Image.Resampling.BILINEAR)
        self.canvas_im.paste(patch, (x, y))
        self.canvas_ts = time.perf_counter()
        self.canvas_dirty = True
        self.patches_rx += 1
        self.bytes_rx += len(payload)
        if self.pending_frame_fut is not None and not self.pending_frame_fut.done():
            self.pending_frame_fut.set_result({"image_b64": self.get_canvas_b64(), "win_ctx": self.win_ctx})
            self.pending_frame_fut = None

    def apply_binary_tiles(self, payload: bytes) -> None:
        """Apply 8x4 Full-HD Multi-Tile Delta Batch (0x03 + uint8 count + [uint8 idx, uint32 len, jpeg]...)."""
        if len(payload) < 2 or self.canvas_im is None:
            return
        w, h = self.canvas_im.size
        cols, rows = 8, 4
        tw, th = w // cols, h // rows
        n_tiles = payload[0]
        off = 1
        applied = 0
        for _ in range(n_tiles):
            if off + 5 > len(payload):
                break
            tidx, tlen = struct.unpack(">BI", payload[off : off + 5])
            off += 5
            if off + tlen > len(payload):
                break
            tile_bytes = payload[off : off + tlen]
            off += tlen
            r, c = divmod(tidx, cols)
            if 0 <= r < rows and 0 <= c < cols:
                tile = Image.open(io.BytesIO(tile_bytes)).convert("RGB")
                self.canvas_im.paste(tile, (c * tw, r * th))
                applied += 1
        if applied:
            self.canvas_ts = time.perf_counter()
            self.canvas_dirty = True
            self.patches_rx += applied
            self.bytes_rx += len(payload)
            if self.pending_frame_fut is not None and not self.pending_frame_fut.done():
                self.pending_frame_fut.set_result({"image_b64": self.get_canvas_b64(), "win_ctx": self.win_ctx})
                self.pending_frame_fut = None

    def apply_h264_chunk(self, chunk: bytes) -> None:
        """Decode raw H.264 Full-HD Annex-B NAL chunk into live 1920x1080 canvas in <3 ms."""
        im = self.h264_dec.feed(chunk)
        self.bytes_rx += len(chunk)
        if im is not None:
            self.canvas_im = im
            self.canvas_ts = time.perf_counter()
            self.canvas_dirty = True
            self.h264_frames_rx += 1
            if self.pending_frame_fut is not None and not self.pending_frame_fut.done():
                self.pending_frame_fut.set_result({"image_b64": self.get_canvas_b64(), "win_ctx": self.win_ctx})
                self.pending_frame_fut = None

    def get_canvas_b64(self) -> str:
        """Return crisp Full-HD 1920x1080 JPEG base64 for loopback 127.0.0.1 vLLM (zero WAN overhead!)."""
        if self.canvas_im is not None and (self.canvas_dirty or not self.latest_frame_b64):
            buf = io.BytesIO()
            self.canvas_im.save(buf, format="JPEG", quality=82)
            self.latest_frame_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            self.canvas_dirty = False
        return self.latest_frame_b64

    async def request_fresh_frame(self, timeout_s: float = 3.5, min_ts: float = 0.0) -> tuple[str, dict[str, Any]]:
        """ZERO-WAIT on step 1 if warm; on step >= 2 (`min_ts > 0`), waits cleanly for a POST-ACTION H.264 frame
        so long-horizon multi-step tasks ALWAYS see the real updated UI instead of a stale pre-click frame!"""
        if min_ts > 0.0 and self.canvas_im is not None:
            deadline = time.perf_counter() + 1.1
            while self.canvas_ts < min_ts and time.perf_counter() < deadline:
                await asyncio.sleep(0.05)
            return self.get_canvas_b64(), self.win_ctx

        if self.canvas_im is not None and (time.perf_counter() - self.canvas_ts) < 30.0:
            return self.get_canvas_b64(), self.win_ctx
        if self.latest_frame_b64 and self.canvas_im is None:
            return self.latest_frame_b64, self.win_ctx
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self.pending_frame_fut = fut
        await self.send_json({"type": "capture_now"})
        try:
            res = await asyncio.wait_for(fut, timeout=timeout_s)
            return res.get("image_b64", self.get_canvas_b64()), res.get("win_ctx", self.win_ctx)
        except asyncio.TimeoutError:
            self.pending_frame_fut = None
            return self.get_canvas_b64(), self.win_ctx

    async def execute_batch_on_client(
        self, actions: list[dict[str, Any]], mode: str = "fast", timeout_s: float = BATCH_TIMEOUT_S
    ) -> dict[str, Any]:
        req_id = uuid.uuid4().hex[:10]
        fut = asyncio.get_running_loop().create_future()
        self.pending_exec[req_id] = fut
        # Leave time for post-action capture, history recording and the reply.
        reserve_s = min(BATCH_REPLY_RESERVE_S, timeout_s / 2)
        budget_ms = max(1, int((timeout_s - reserve_s) * 1000))
        try:
            await self.send_json({
                "type": "exec_batch", "req_id": req_id, "mode": mode,
                "actions": actions, "budget_ms": budget_ms,
            })
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            await self.send_json({"type": "cancel_batch", "req_id": req_id})
            return {"ok": False, "error": "client_timeout"}
        finally:
            self.pending_exec.pop(req_id, None)

    async def trigger_barge_in(self, reason: str) -> None:
        self.turn_id += 1
        self.turn_queue.clear()
        self.live_steering.clear()
        self._last_early_steer = ""
        self._last_spec_text = ""
        if self.pending_approval_ev is not None:
            self.pending_approval_ok = False
            self.pending_approval_ev.set()
        self.lanes.cancel_all()
        if self.active_task is not None and not self.active_task.done():
            self.active_task.cancel()
            self.active_task = None
        for fut in list(self.pending_exec.values()):
            if not fut.done():
                fut.set_result({"ok": False, "error": "aborted"})
        self.pending_exec.clear()
        await self.send_json({"type": "barge_in", "turn_id": self.turn_id, "reason": reason})
        await self.send_json({"type": "state", "state": "interrupted", "caption": f"⚡ 已中断 ({reason})"})
        await self.lanes.notify()

    async def run_turn(
        self,
        turn_id: int,
        user_text: str,
        force_addressed: bool = False,
        rms_peak: float | None = None,
        override_frame_b64: str | None = None,
        aed_tags: list[str] | None = None,
        memory_recent: list[str] | None = None,
        utt_id: str = "",
        voiceprint_zone: str = "owner",
        lane_id: str = "A0",
    ) -> None:
        """Autonomous long-horizon loop (up to 12 steps) with post-action fresh-frame sync, UIA, callouts & stuck recovery."""
        self.history = []
        self.live_steering.clear()
        self.shared_ctx.record_user(lane_id, "actuator", user_text)
        goal_plan: list[str] = []
        goal_completed: list[str] = []
        last_action_sig = ""
        stuck_hint = ""
        last_exec_end_ts = 0.0
        if force_addressed:
            await self.send_json({"type": "state", "state": "acting", "caption": f"正在处理：{user_text}"})

        for step in range(1, 11):
            if turn_id != self.turn_id:
                return
            t_f0 = time.perf_counter()
            text_only_mode = os.environ.get("QWENDIVE_TEXT_ONLY_MODEL", "0") == "1"
            if step == 1 and override_frame_b64:
                frame_b64, ctx = override_frame_b64, self.win_ctx
            elif text_only_mode:
                frame_b64, ctx = "", self.win_ctx
            else:
                frame_b64, ctx = await self.request_fresh_frame(min_ts=last_exec_end_ts if step >= 2 else 0.0)
            frame_ms = (time.perf_counter() - t_f0) * 1000.0
            if not frame_b64 and not text_only_mode:
                await self.speak(turn_id, "还没拿到桌面画面，请稍试一下。")
                return

            now_t = time.perf_counter()
            last_age = (now_t - self.last_addressed_ts) if self.last_addressed_ts > 0 else 999.0
            prox = "close" if (rms_peak is None or rms_peak >= 0.032) else "medium"
            steer_batch = list(self.live_steering)
            self.live_steering.clear()
            actx = {
                "step": step,
                "stuck_hint": stuck_hint,
                "live_steering": steer_batch,
                "goal_plan": goal_plan,
                "goal_completed": goal_completed,
                "last_turn_age_s": last_age,
                "last_ai_said": self.last_ai_said,
                "recent_overheard": self.recent_overheard,
                "shared_context": self.shared_ctx.format_for_prompt(
                    self_lane_id=lane_id, active_lanes=self.lanes.active_lanes()
                ),
                "memory_recent": memory_recent or [],
                "aed_tags": aed_tags or [],
                "voiceprint_zone": voiceprint_zone,
                "user_drew_ink": bool(step == 1 and override_frame_b64),
                "proximity": prox,
                "force_addressed": force_addressed or (step > 1) or (self.listen_mode == "always") or bool(override_frame_b64),
            }

            plan, plan_ms, track = await _plan_skydive_windows_batch(
                frame_b64=frame_b64,
                user_text=user_text,
                history=self.history,
                win_ctx=ctx,
                annotate_only=self.annotate_only,
                addressee_ctx=actx,
            )
            if plan is None and turn_id == self.turn_id:
                # 1-time automatic recovery retry if ever truncated
                plan, plan_ms, track = await _plan_skydive_windows_batch(
                    frame_b64=frame_b64,
                    user_text=user_text,
                    history=self.history,
                    win_ctx=ctx,
                    annotate_only=self.annotate_only,
                    addressee_ctx=actx,
                )
            if plan is None or turn_id != self.turn_id:
                await self.speak(turn_id, "这步没解析出来，你可以换种说法告诉我。")
                return

            # Layer-3 Selective Execution Gate: silently ignore non-addressed side-talk / muttering!
            if step == 1 and not actx["force_addressed"] and plan.get("addressed") is False:
                reason = str(plan.get("reason") or "非对QwenDive说话")[:24]
                self.recent_overheard.append(f"[旁白:{reason}] {user_text}")
                self.recent_overheard = self.recent_overheard[-6:]
                print(
                    f"[IGNORED-L3] track={track} llm={plan_ms:.0f}ms reason={reason!r} rms={rms_peak} text={user_text!r}",
                    flush=True,
                )
                await self.send_json({"type": "ignored", "text": user_text, "reason": reason, "llm_ms": round(plan_ms, 1)})
                return

            if step == 1:
                self.last_addressed_ts = time.perf_counter()
                self.recent_overheard.append(f"[用户指令] {user_text}")
                self.recent_overheard = self.recent_overheard[-6:]
                if utt_id:
                    await self.send_json({"type": "command_confirmed", "utt_id": utt_id})

            actions = plan.get("actions") or []
            speak_txt = str(plan.get("speak") or "").strip()
            explain_txt = str(plan.get("explanation") or "").strip()
            progress_txt = str(plan.get("progress") or "").strip()
            next_step_txt = str(plan.get("next_step") or "").strip()
            if isinstance(plan.get("plan"), list) and plan["plan"] and not goal_plan:
                goal_plan = [str(x)[:48] for x in plan["plan"][:6]]
            if isinstance(plan.get("completed"), list) and plan["completed"]:
                goal_completed = [str(x)[:48] for x in plan["completed"][:6]]
            done = bool(plan.get("done", False))
            sensitive = bool(plan.get("sensitive", False))

            # STRUCTAGENT DETERMINISTIC LONG-HORIZON STATE-LEDGER GUARD:
            if next_step_txt and next_step_txt.lower() not in ("none", "无", "已完成", "done"):
                done = False
            elif goal_plan and len(goal_plan) >= 2 and len(goal_completed) < len(goal_plan) and step < len(goal_plan):
                done = False
            act_types = {str(a.get("act", "")).lower() for a in actions}
            if step == 1 and done and _is_compound_goal(user_text) and act_types and act_types.issubset({"open_app", "wait"}):
                done = False
                speak_txt = ""
                if not progress_txt:
                    progress_txt = f"1/{max(2, len(goal_plan))} 已打开目标页"

            # ANTI-FAKE-EXPLAIN GUARD: If user asked to explain/summarize and we are finishing (or have no real text),
            # GUARANTEE a real 80-180 char screen-grounded callout card instead of lazy "已为你讲解"!
            exec_preview = [a for a in actions if str(a.get("act", "")).lower() not in ("annotate", "callout")]
            has_callout = any(str(a.get("act", "")).lower() == "callout" for a in actions)
            if _is_explain_request(user_text) and (done or not exec_preview or (has_callout)):
                best_co = next((a for a in actions if str(a.get("act", "")).lower() == "callout"), None)
                cur_text = str((best_co or {}).get("text") or explain_txt or "").strip()
                if _is_lazy_meta_text(cur_text):
                    real_exp = await _generate_real_screen_explanation(frame_b64, user_text, str(ctx.get("foreground_title", "")))
                    if real_exp:
                        if best_co is not None:
                            best_co["text"] = real_exp
                        else:
                            actions.append(
                                {
                                    "act": "callout",
                                    "x": 520,
                                    "y": 360,
                                    "title": "屏幕内容讲解",
                                    "text": real_exp,
                                    "circle": False,
                                    "duration_ms": 15000,
                                }
                            )
                        explain_txt = real_exp
                        done = True
                        if not speak_txt:
                            speak_txt = real_exp[:22]

            if not done:
                speak_txt = ""
            if speak_txt and done:
                self.last_ai_said = speak_txt

            # Render visual annotations AND anywhere-on-screen contextual callout cards!
            for a in actions:
                act_k = str(a.get("act", "")).lower()
                if act_k == "callout":
                    co_body = str(a.get("text") or explain_txt or speak_txt)[:240]
                    await self.send_json(
                        {
                            "type": "callout",
                            "x": int(a.get("x", 500)),
                            "y": int(a.get("y", 500)),
                            "title": str(a.get("title") or a.get("label") or "QwenDive 讲解")[:32],
                            "text": co_body,
                            "circle": bool(a.get("circle", True)),
                            "duration_ms": max(5000, min(25000, int(a.get("duration_ms", 14000)))),
                        }
                    )
                elif act_k in ("click", "double_click", "right_click", "type", "annotate", "scroll"):
                    await self.send_json(
                        {
                            "type": "annotate",
                            "x": int(a.get("x", 500)),
                            "y": int(a.get("y", 500)),
                            "label": str(a.get("label") or a.get("act"))[:44],
                            "kind": "circle" if act_k == "annotate" else "click",
                            "duration_ms": 3800 if act_k == "annotate" else 1800,
                        }
                    )

            exec_actions = [a for a in actions if str(a.get("act", "")).lower() not in ("annotate", "callout")]
            # Command rules can add an approval requirement, never clear a planner flag.
            sensitive = sensitive or contains_sensitive_command(exec_actions)
            spoken_in_parallel = False
            if exec_actions and not self.annotate_only:
                need_gate = (self.safety_mode == "strict") or (self.safety_mode == "smart" and sensitive)
                if need_gate:
                    ev = asyncio.Event()
                    self.pending_approval_ev = ev
                    self.pending_approval_ok = False
                    summary = " → ".join(str(a.get("label") or a.get("act")) for a in exec_actions[:3])
                    await self.send_json({"type": "approval_request", "summary": summary, "sensitive": sensitive})
                    await self.speak(turn_id, f"涉及敏感操作：{summary}，确认执行吗？")
                    try:
                        await asyncio.wait_for(ev.wait(), timeout=25.0)
                    except asyncio.TimeoutError:
                        self.pending_approval_ok = False
                    finally:
                        self.pending_approval_ev = None
                    # Voice decisions and timeouts must dismiss the same UI as a click.
                    await self.send_json({"type": "approval_closed"})
                    if not self.pending_approval_ok or turn_id != self.turn_id:
                        await self.speak(turn_id, "好的，已取消。")
                        return

                cap_prefix = f"[{progress_txt}] " if progress_txt else f"[{step}] "
                await self.send_json(
                    {
                        "type": "state",
                        "state": "acting",
                        "caption": cap_prefix + " → ".join(str(a.get("label") or a.get("act")) for a in exec_actions[:3]),
                    }
                )
                t_e0 = time.perf_counter()
                if done and speak_txt:
                    spoken_in_parallel = True
                    _, res = await asyncio.gather(
                        self.speak(turn_id, speak_txt),
                        self.execute_batch_on_client(exec_actions, mode=track),
                    )
                else:
                    res = await self.execute_batch_on_client(exec_actions, mode=track)
                exec_ms = (time.perf_counter() - t_e0) * 1000.0
                last_exec_end_ts = time.perf_counter()
                print(
                    f"[TURN {turn_id}.{step} {track.upper()}] frame={frame_ms:.0f}ms llm={plan_ms:.0f}ms exec={exec_ms:.0f}ms uia={len(ctx.get('uia') or [])} done={done} h264_rx={self.h264_frames_rx} err={self.h264_dec.decode_errors} req={user_text!r}",
                    flush=True,
                )
                if res.get("image_b64"):
                    self.latest_frame_b64 = res["image_b64"]
                prev_fg = str(self.win_ctx.get("foreground_title", ""))
                if res.get("win_ctx"):
                    self.win_ctx = res["win_ctx"]
                new_fg = str(self.win_ctx.get("foreground_title", ""))

                signature_fields = ("act", "x", "y", "app", "text", "key", "button",
                                    "dx", "dy", "x2", "y2", "duration_ms")
                cur_sig = json.dumps([[a.get(k) for k in signature_fields] for a in exec_actions],
                                     ensure_ascii=False)
                if cur_sig == last_action_sig and prev_fg == new_fg:
                    stuck_hint = f"Repeated action {cur_sig[:60]} did not change window ({new_fg}). Try different UIA coordinates, scroll, hotkey, or direct URL!"
                else:
                    stuck_hint = ""
                last_action_sig = cur_sig

                self.history.append(
                    f"Step {step} ({progress_txt or track}): {[a.get('label') or a.get('act') for a in exec_actions]} -> ok={res.get('ok')} fg={new_fg[:24]} ({res.get('detail', '')})"
                )
                self.shared_ctx.record_assistant(
                    lane_id,
                    "actuator",
                    f"执行 {[a.get('label') or a.get('act') for a in exec_actions]} -> ok={res.get('ok')}",
                )
                if not res.get("ok"):
                    await self.speak(turn_id, f"操作暂停了：{res.get('error', '已中断')}。")
                    return
            else:
                print(
                    f"[TURN {turn_id}.{step} {track.upper()}] frame={frame_ms:.0f}ms llm={plan_ms:.0f}ms qa_or_callout h264_rx={self.h264_frames_rx} err={self.h264_dec.decode_errors} req={user_text!r}",
                    flush=True,
                )

            if done or not exec_actions:
                if speak_txt or explain_txt:
                    self.shared_ctx.record_assistant(lane_id, "actuator", (explain_txt or speak_txt)[:160])
                if speak_txt and not spoken_in_parallel:
                    await self.speak(turn_id, speak_txt)
                    spoken_in_parallel = True
                break
            await asyncio.sleep(0.20)

        if turn_id == self.turn_id and not spoken_in_parallel:
            await self.send_json({"type": "state", "state": "listening", "caption": "聆听中"})

    async def handle_partial_utterance(self, text: str, win_ctx: dict[str, Any] | None = None) -> None:
        """Mid-sentence full-duplex reaction BEFORE the user finishes speaking!

        Solves the classic 'waits until I finish talking' critique via 3 mechanisms:
          1. Instant mid-sentence abort (`停一下/别动/...`) -> zero-wait barge-in
          2. Early live steering while an actuator lane is busy -> step+1 adapts mid-sentence
          3. Speculative visual prefill on a background lane -> warms vLLM & pre-plans before EOS
        """
        clean = (text or "").strip()
        if not clean or self.closed:
            return
        if win_ctx:
            self.win_ctx = win_ctx

        actuator_busy = self.lanes.has_active_role("actuator") or (
            self.active_task is not None and not self.active_task.done()
        )
        qa_busy = len(self.lanes.active_lanes("qa"))

        intent = classify_duplex_intent(
            clean,
            actuator_busy=actuator_busy,
            qa_busy_count=qa_busy,
            annotate_only=self.annotate_only,
            has_early_preempt_flag=has_early_preempt(clean),
        )
        if intent == "abort":
            await self.trigger_barge_in("mid_sentence_stop")
            return

        if intent == "steering" and actuator_busy and len(clean) >= 3 and clean != self._last_early_steer:
            self._last_early_steer = clean
            self.live_steering.append(clean)
            self.live_steering = self.live_steering[-4:]
            await self.send_json({"type": "steering_ack", "text": clean, "early": True})
            return

        # Speculative visual prefill when partial is informative enough (>= 4 chars)
        text_only_mode = os.environ.get("QWENDIVE_TEXT_ONLY_MODEL", "0") == "1"
        if len(clean) < 4 or clean == self._last_spec_text:
            return
        if not text_only_mode and not self.canvas_im and not self.latest_frame_b64:
            return
        self._last_spec_text = clean

        async def _run_spec(lane: LaneSlot) -> None:
            frame_b64 = "" if text_only_mode else self.get_canvas_b64()
            if (not frame_b64 and not text_only_mode) or lane.cancel_event.is_set():
                return
            await self.send_json({"type": "speculative_hint", "lane_id": lane.lane_id, "text": clean})
            backend = _vllm_pool.acquire()
            self.lanes.update_status(lane.lane_id, "speculating", backend_url=backend)
            try:
                plan, plan_ms, track = await _plan_skydive_windows_batch(
                    frame_b64=frame_b64,
                    user_text=clean,
                    history=self.history,
                    win_ctx=self.win_ctx,
                    annotate_only=True if intent == "parallel_qa" else self.annotate_only,
                    addressee_ctx={
                        "step": 1,
                        "force_addressed": True,
                        "last_ai_said": self.last_ai_said,
                        "recent_overheard": self.recent_overheard,
                        "shared_context": self.shared_ctx.format_for_prompt(
                            self_lane_id=lane.lane_id, active_lanes=self.lanes.active_lanes()
                        ),
                    },
                    backend_url=backend,
                    qa_lane_mode=(intent == "parallel_qa"),
                )
                if plan is not None and not lane.cancel_event.is_set():
                    self.lanes.store_speculative(
                        SpeculativeResult(
                            partial_text=clean,
                            frame_ts=self.canvas_ts,
                            plan=plan,
                            plan_ms=plan_ms,
                            track=track,
                        )
                    )
            finally:
                _vllm_pool.release(backend)

        self.lanes.spawn_lane("speculative", clean, _run_spec)

    async def _run_qa_lane(self, lane: LaneSlot, item: dict[str, Any]) -> None:
        """Lock-free concurrent Visual QA / Callout streaming lane (runs in parallel with actuator & other QA lanes!)."""
        user_text = item["text"]
        utt_id = item.get("utt_id", "")
        override_frame_b64 = item.get("override_frame_b64")
        self.shared_ctx.record_user(lane.lane_id, "qa", user_text)
        if item.get("force_addr"):
            await self.send_json(
                {
                    "type": "transcript_final",
                    "lane_id": lane.lane_id,
                    "text": user_text,
                    "asr_ms": round(item.get("asr_ms", 0.0), 1),
                }
            )

        frame_b64 = override_frame_b64 or self.get_canvas_b64()
        ctx = self.win_ctx
        text_only_mode = os.environ.get("QWENDIVE_TEXT_ONLY_MODEL", "0") == "1"
        if not frame_b64 and not text_only_mode:
            frame_b64, ctx = await self.request_fresh_frame()
        if (not frame_b64 and not text_only_mode) or lane.cancel_event.is_set():
            return

        # Spread concurrent callout cards cleanly across screen columns so parallel lanes never overlap!
        qa_idx = max(0, len(self.lanes.active_lanes("qa")) - 1)
        default_x = [520, 260, 760, 380, 640][qa_idx % 5]
        default_y = [320, 360, 360, 560, 560][qa_idx % 5]
        card_title = f"[{lane.lane_id}] 并发讲解"

        cached = self.lanes.consume_speculative(user_text)
        if cached is not None:
            plan, plan_ms, track = cached.plan, cached.plan_ms, f"{cached.track}+spec"
        else:
            backend = _vllm_pool.acquire()
            self.lanes.update_status(lane.lane_id, "thinking", backend_url=backend)

            async def _on_stream(partial_txt: str, ttft_ms: float) -> None:
                if lane.cancel_event.is_set():
                    return
                self.lanes.update_status(lane.lane_id, "streaming", ttft_ms=ttft_ms)
                await self.lanes.notify()
                await self.send_json(
                    {
                        "type": "callout_stream",
                        "lane_id": lane.lane_id,
                        "x": default_x,
                        "y": default_y,
                        "title": card_title,
                        "text": partial_txt[:240],
                        "circle": False,
                        "streaming": True,
                        "duration_ms": 15000,
                    }
                )

            try:
                now_t = time.perf_counter()
                last_age = (now_t - self.last_addressed_ts) if self.last_addressed_ts > 0 else 999.0
                actx = {
                    "step": 1,
                    "last_turn_age_s": last_age,
                    "last_ai_said": self.last_ai_said,
                    "recent_overheard": self.recent_overheard,
                    "shared_context": self.shared_ctx.format_for_prompt(
                        self_lane_id=lane.lane_id, active_lanes=self.lanes.active_lanes()
                    ),
                    "memory_recent": item.get("memory_recent") or [],
                    "aed_tags": item.get("aed_tags") or [],
                    "voiceprint_zone": item.get("voiceprint_zone", "owner"),
                    "user_drew_ink": bool(override_frame_b64),
                    "proximity": "close",
                    "force_addressed": bool(item.get("force_addr") or self.listen_mode == "always" or override_frame_b64),
                }
                plan, plan_ms, track = await _plan_skydive_windows_batch(
                    frame_b64=frame_b64,
                    user_text=user_text,
                    history=self.history,
                    win_ctx=ctx,
                    annotate_only=True,
                    addressee_ctx=actx,
                    on_stream_text=_on_stream,
                    backend_url=backend,
                    qa_lane_mode=True,
                )
            finally:
                _vllm_pool.release(backend)

        if plan is None or lane.cancel_event.is_set():
            return

        if not item.get("force_addr") and self.listen_mode != "always" and not override_frame_b64 and plan.get("addressed") is False:
            reason = str(plan.get("reason") or "非对QwenDive说话")[:24]
            self.recent_overheard.append(f"[旁白:{reason}] {user_text}")
            self.recent_overheard = self.recent_overheard[-6:]
            await self.send_json({"type": "ignored", "text": user_text, "reason": reason, "llm_ms": round(plan_ms, 1)})
            return

        self.last_addressed_ts = time.perf_counter()
        self.recent_overheard.append(f"[并发问答:{lane.lane_id}] {user_text}")
        self.recent_overheard = self.recent_overheard[-6:]
        if utt_id:
            await self.send_json({"type": "command_confirmed", "utt_id": utt_id})

        actions = plan.get("actions") or []
        speak_txt = str(plan.get("speak") or "").strip()
        explain_txt = str(plan.get("explanation") or "").strip()
        best_co = next((a for a in actions if str(a.get("act", "")).lower() == "callout"), None)
        co_raw = str((best_co or {}).get("text") or "").strip()
        # Prefer the richer substantive answer between `explanation` and `callout.text`
        body_txt = explain_txt if len(explain_txt) >= len(co_raw) else co_raw
        if not body_txt:
            body_txt = speak_txt
        if _is_lazy_meta_text(body_txt):
            real_exp = await _generate_real_screen_explanation(frame_b64, user_text, str(ctx.get("foreground_title", "")))
            if real_exp:
                body_txt = real_exp
                if not speak_txt:
                    speak_txt = real_exp[:24]

        co_x = int((best_co or {}).get("x", default_x))
        co_y = int((best_co or {}).get("y", default_y))
        co_title = str((best_co or {}).get("title") or (best_co or {}).get("label") or card_title)[:32]
        if not co_title.startswith("["):
            co_title = f"[{lane.lane_id}] {co_title}"[:32]
        if body_txt:
            self.shared_ctx.record_assistant(lane.lane_id, "qa", body_txt[:160])
            await self.send_json(
                {
                    "type": "callout",
                    "lane_id": lane.lane_id,
                    "x": co_x,
                    "y": co_y,
                    "title": co_title,
                    "text": body_txt[:240],
                    "circle": bool((best_co or {}).get("circle", False)),
                    "duration_ms": max(8000, min(25000, int((best_co or {}).get("duration_ms", 15000)))),
                }
            )
        if speak_txt:
            self.last_ai_said = speak_txt
            await self.send_json({"type": "speak_text", "lane_id": lane.lane_id, "turn_id": self.turn_id, "text": speak_txt})
        print(
            f"[QA-LANE {lane.lane_id} {track.upper()}] llm={plan_ms:.0f}ms active_lanes={self.lanes.active_count}/{self.lanes.max_lanes} req={user_text!r}",
            flush=True,
        )

    async def dispatch_utterance(
        self,
        text: str,
        asr_ms: float = 0.0,
        rms_peak: float | None = None,
        force_direct: bool = False,
        override_frame_b64: str | None = None,
        aed_tags: list[str] | None = None,
        memory_recent: list[str] | None = None,
        utt_id: str = "",
        voiceprint_zone: str = "owner",
    ) -> None:
        clean = text.strip()
        if not clean:
            return
        self._last_early_steer = ""
        self._last_spec_text = ""

        if self.pending_approval_ev is not None:
            decision = voice_decision(clean)
            if decision is not None:
                self.pending_approval_ok = decision
                self.pending_approval_ev.set()
                await self.send_json({"type": "transcript_final", "text": clean, "asr_ms": round(asr_ms, 1)})
                return

        actuator_busy = self.lanes.has_active_role("actuator") or (
            self.active_task is not None and not self.active_task.done()
        )
        qa_busy = len(self.lanes.active_lanes("qa"))
        intent = classify_duplex_intent(
            clean,
            actuator_busy=actuator_busy,
            qa_busy_count=qa_busy,
            annotate_only=self.annotate_only,
            has_early_preempt_flag=has_early_preempt(clean),
        )

        # 1. Mid-execution STOP / FRUSTRATED ABORT -> instant multi-lane barge-in!
        if intent == "abort":
            await self.trigger_barge_in("voice_stop")
            return

        # 2. Layer 1 + Layer 2 Fast Addressee Gate (<0.2 ms)
        in_followup = (self.last_addressed_ts > 0) and ((time.perf_counter() - self.last_addressed_ts) <= 15.0)
        fg_now = str(self.win_ctx.get("foreground_title", ""))
        in_call_now = is_in_call_app(fg_now)
        if not force_direct and not override_frame_b64:
            dec, reason = fast_addressee_screen(
                clean,
                rms_peak=rms_peak,
                in_followup=in_followup or actuator_busy or (qa_busy > 0),
                pending_approval=self.pending_approval_ev is not None,
                is_acting=actuator_busy,
                listen_mode=self.listen_mode,
                voiceprint_zone=voiceprint_zone,
                in_call=in_call_now,
            )
            if dec == "ignore":
                self.recent_overheard.append(f"[旁白:{reason}] {clean}")
                self.recent_overheard = self.recent_overheard[-6:]
                print(f"[IGNORED-L2] reason={reason!r} rms={rms_peak} text={clean!r}", flush=True)
                await self.send_json({"type": "ignored", "text": clean, "reason": reason, "llm_ms": 0.0})
                return
            force_addr = dec == "pass"
        else:
            force_addr = True

        item = {
            "text": clean,
            "asr_ms": asr_ms,
            "rms_peak": rms_peak,
            "force_addr": force_addr,
            "override_frame_b64": override_frame_b64,
            "aed_tags": aed_tags,
            "memory_recent": memory_recent,
            "utt_id": utt_id,
            "voiceprint_zone": voiceprint_zone,
        }

        # 3. TRUE MULTI-LANE FULL-DUPLEX DISPATCH (2..8 concurrent lanes!):
        #    - Read-only QA / screen explanation -> spawn an independent lock-free QA lane IMMEDIATELY!
        #      (Runs concurrently alongside the actuator lane AND alongside other streaming QA lanes!)
        if intent == "parallel_qa":
            slot = self.lanes.spawn_lane("qa", clean, lambda l: self._run_qa_lane(l, item))
            if slot is not None:
                print(
                    f"[FULL-DUPLEX QA SPAWNED {slot.lane_id} ({self.lanes.active_count}/{self.lanes.max_lanes})] {clean!r}",
                    flush=True,
                )
                return
            # All N lanes are full -> fall back gracefully to queue
            self.turn_queue.append(item)
            await self.send_json({"type": "queued", "text": clean, "queue_len": len(self.turn_queue)})
            return

        if actuator_busy:
            if intent == "queued_action":
                self.turn_queue.append(item)
                print(f"[FULL-DUPLEX QUEUED #{len(self.turn_queue)}] {clean!r}", flush=True)
                await self.send_json({"type": "queued", "text": clean, "queue_len": len(self.turn_queue)})
            else:
                self.live_steering.append(clean)
                self.live_steering = self.live_steering[-4:]
                print(f"[LIVE-STEERING INJECTED] {clean!r}", flush=True)
                await self.send_json({"type": "steering_ack", "text": clean})
            return

        self._launch_turn_chain(item)

    def _launch_turn_chain(self, first_item: dict[str, Any]) -> None:
        self.turn_id += 1
        my_turn = self.turn_id

        async def _chain(lane: LaneSlot) -> None:
            cur: dict[str, Any] | None = first_item
            while cur is not None and my_turn == self.turn_id and not self.closed and not lane.cancel_event.is_set():
                try:
                    self.lanes.update_status(lane.lane_id, "acting")
                    await self.lanes.notify()
                    if cur["force_addr"]:
                        await self.send_json(
                            {
                                "type": "transcript_final",
                                "lane_id": lane.lane_id,
                                "turn_id": my_turn,
                                "text": cur["text"],
                                "asr_ms": round(cur["asr_ms"], 1),
                            }
                        )
                    await self.run_turn(
                        my_turn,
                        cur["text"],
                        force_addressed=cur["force_addr"],
                        rms_peak=cur["rms_peak"],
                        override_frame_b64=cur["override_frame_b64"],
                        aed_tags=cur["aed_tags"],
                        memory_recent=cur["memory_recent"],
                        utt_id=cur.get("utt_id", ""),
                        voiceprint_zone=cur.get("voiceprint_zone", "owner"),
                        lane_id=lane.lane_id,
                    )
                except asyncio.CancelledError:
                    return
                except Exception as e:
                    await self.send_json({"type": "state", "state": "listening", "caption": f"异常: {e}"})
                # Seamlessly drain any chained tasks queued while actuator was busy
                cur = self.turn_queue.pop(0) if self.turn_queue else None

        slot = self.lanes.spawn_lane("actuator", first_item["text"], _chain)
        self.active_task = slot.task if slot is not None else None


@app.websocket("/ws/skydive-video")
async def ws_skydive_video(ws: WebSocket):
    """Dedicated parallel Video Channel on the SAME 8151/TCP NAT port — ZERO Head-of-Line blocking for voice!

    Accepts:
      - `0x05` + raw H.264 Annex-B zero-latency NAL chunks (1920x1080 Full-HD, ~0.7-4 KB P-frames!)
      - `0x01` / `0x02` / `0x03` binary Keyframe / Dirty-Rect / 8x4 Multi-Tile fallback packets
      - JSON `{"type": "win_ctx", ...}` foreground window context
    """
    token = ws.query_params.get("token", "")
    sid = ws.query_params.get("session", "")
    if LAPTOP_AGENT_TOKEN and token != LAPTOP_AGENT_TOKEN:
        await ws.close(code=4401)
        return
    await ws.accept()
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            sess = _native_sessions.get(sid)
            if sess is None:
                continue
            if msg.get("bytes") is not None:
                raw_b = msg["bytes"]
                if not raw_b:
                    continue
                tag = raw_b[0]
                if tag == 0x05 and len(raw_b) > 1:
                    await asyncio.to_thread(sess.apply_h264_chunk, raw_b[1:])
                elif tag == 0x01 and len(raw_b) > 8:
                    await asyncio.to_thread(sess.apply_binary_keyframe, raw_b[1:])
                elif tag == 0x02 and len(raw_b) > 12:
                    await asyncio.to_thread(sess.apply_binary_patch, raw_b[1:])
                elif tag == 0x03 and len(raw_b) > 6:
                    await asyncio.to_thread(sess.apply_binary_tiles, raw_b[1:])
            elif msg.get("text"):
                try:
                    d = json.loads(msg["text"])
                    if d.get("type") == "win_ctx" and d.get("win_ctx"):
                        sess.win_ctx = d["win_ctx"]
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass


@app.websocket("/ws/skydive-native")
async def ws_skydive_native(ws: WebSocket):
    """Unified Control & Voice Channel for the native Windows PyQt5 Skydive Floating App."""
    token = ws.query_params.get("token", "")
    sid = ws.query_params.get("session", "") or uuid.uuid4().hex[:12]
    if LAPTOP_AGENT_TOKEN and token != LAPTOP_AGENT_TOKEN:
        await ws.close(code=4401)
        return
    await ws.accept()
    asr, tts = await asyncio.to_thread(_ensure_voice_models)
    sess = NativeSkydiveSession(ws, asr, tts)
    _native_sessions[sid] = sess
    await sess.send_json(
        {
            "type": "ready",
            "session": sid,
            "asr_model": "Edge SenseVoice-Small int8 + CAM++ Voiceprint" if CPU_GATEWAY_ONLY else (asr.backend_name if asr else "edge"),
            "local_tts": bool(tts and tts.local_available),
            "safety_mode": sess.safety_mode,
            "tts_engine": sess.tts_engine,
            "max_lanes": sess.lanes.max_lanes,
            "vllm_backends": len(_vllm_pool.urls),
            "full_duplex_mode": "multi-lane",
            "video_transport": "QwenDive Dual-Channel H.264 1920x1080 AUD + Windows UIA Tree",
        }
    )

    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if msg.get("bytes") is not None:
                raw_b = msg["bytes"]
                if not raw_b:
                    continue
                # Multiplexed SkyStream Binary Protocol:
                #   0x01 = Full-HD Keyframe (raw JPEG, zero Base64!)
                #   0x02 = Full-HD Dirty-Rect Delta Patch (only changed pixels, ~4-15 KB!)
                #   0x00 = 16 kHz int16 PCM audio chunk (or legacy raw PCM without prefix)
                tag = raw_b[0]
                if tag == 0x01 and len(raw_b) > 8:
                    await asyncio.to_thread(sess.apply_binary_keyframe, raw_b[1:])
                    continue
                if tag == 0x02 and len(raw_b) > 12:
                    await asyncio.to_thread(sess.apply_binary_patch, raw_b[1:])
                    continue
                if tag == 0x03 and len(raw_b) > 6:
                    await asyncio.to_thread(sess.apply_binary_tiles, raw_b[1:])
                    continue
                if tag == 0x05 and len(raw_b) > 1:
                    await asyncio.to_thread(sess.apply_h264_chunk, raw_b[1:])
                    continue
                if tag == 0x04 and len(raw_b) > 2:
                    pcm_b = decode_compressed_ulaw_to_pcm16(raw_b[1:])
                elif tag == 0x00 and (len(raw_b) % 2 == 1):
                    pcm_b = raw_b[1:]
                else:
                    pcm_b = raw_b

                # Push-to-Talk mode: accumulate clean audio directly without VAD cutoffs
                if sess.ptt_active:
                    arr = np.frombuffer(pcm_b, dtype=np.int16).astype(np.float32) / 32768.0
                    sess._ptt_chunks.append(arr)
                    continue

                # Free-speech full-duplex mode with strict acoustic echo gate (only when server ASR active)
                if sess.vad is None or asr is None:
                    continue
                events = sess.vad.ingest_pcm16(pcm_b)
                for ev in events:
                    if ev.kind == "speech_start":
                        sess.early_preempt_fired = False
                        await sess.send_json({"type": "state", "state": "user_speaking", "caption": "🎙️ 正在听你说..."})
                    elif ev.kind == "speech_partial" and ev.audio_f32 is not None:
                        ptxt, pms = await asyncio.to_thread(asr.transcribe, ev.audio_f32, 16000, True)
                        if ptxt:
                            await sess.send_json({"type": "transcript_partial", "text": ptxt, "asr_ms": round(pms, 1)})
                            if not sess.early_preempt_fired and has_early_preempt(ptxt):
                                sess.early_preempt_fired = True
                                await sess.trigger_barge_in("mid_sentence_stop")
                    elif ev.kind == "speech_end" and ev.audio_f32 is not None:
                        ftxt, fms = await asyncio.to_thread(asr.transcribe, ev.audio_f32, 16000, False)
                        if ftxt:
                            await sess.dispatch_utterance(ftxt, asr_ms=fms)
                        else:
                            await sess.send_json({"type": "state", "state": "listening", "caption": "聆听中"})
                continue

            txt = msg.get("text")
            if not txt:
                continue
            try:
                data = json.loads(txt)
            except Exception:
                continue
            mtype = data.get("type", "")

            if mtype == "win_ctx":
                if data.get("win_ctx"):
                    sess.win_ctx = data["win_ctx"]
            elif mtype == "frame":
                b64 = data.get("image_b64", "")
                if b64:
                    sess.latest_frame_b64 = b64
                    sess.canvas_ts = time.perf_counter()
                if data.get("win_ctx"):
                    sess.win_ctx = data["win_ctx"]
                if sess.pending_frame_fut is not None and not sess.pending_frame_fut.done():
                    sess.pending_frame_fut.set_result({"image_b64": sess.latest_frame_b64, "win_ctx": sess.win_ctx})
                    sess.pending_frame_fut = None
            elif mtype == "exec_result":
                rid = data.get("req_id", "")
                fut = sess.pending_exec.pop(rid, None)
                if fut is not None and not fut.done():
                    fut.set_result(data)
            elif mtype == "tts_state":
                if sess.vad is not None:
                    sess.vad.set_ai_speaking(bool(data.get("playing", False)), tail_cooldown_s=0.22)
            elif mtype == "local_transcript_partial":
                pt = str(data.get("text", "")).strip()
                if pt:
                    await sess.handle_partial_utterance(pt, win_ctx=data.get("win_ctx"))
            elif mtype == "cancel_lane":
                lid = str(data.get("lane_id", "")).strip()
                if lid and sess.lanes.cancel_lane(lid):
                    await sess.lanes.notify()
            elif mtype == "local_transcript":
                # QwenDive v5.0 Edge ASR path: laptop ran SenseVoice-Small int8 + Adaptive CAM++ locally!
                if data.get("win_ctx"):
                    sess.win_ctx = data["win_ctx"]
                ut = str(data.get("text", "")).strip()
                if ut:
                    print(
                        f"[EDGE-ASR] {data.get('asr_ms', 0)}ms vp={data.get('voiceprint_zone')}({data.get('voiceprint_score')}) aed={data.get('aed_tags')} ink={bool(data.get('draw_overlay_b64'))} text={ut!r}",
                        flush=True,
                    )
                    await sess.dispatch_utterance(
                        ut,
                        asr_ms=float(data.get("asr_ms", 0.0)),
                        rms_peak=data.get("rms_peak"),
                        force_direct=False,
                        override_frame_b64=data.get("draw_overlay_b64"),
                        aed_tags=data.get("aed_tags"),
                        memory_recent=data.get("memory_recent"),
                        utt_id=str(data.get("utt_id", "")),
                        voiceprint_zone=str(data.get("voiceprint_zone", "owner")),
                    )
            elif mtype == "speech_eos":
                if not sess.ptt_active and sess.vad is not None and asr is not None:
                    rms_peak = data.get("rms_peak")
                    audio, _dur_ms = sess.vad.flush_utterance()
                    if audio is not None:
                        if rms_peak is None:
                            rms_peak = float(np.sqrt(np.mean(audio * audio) + 1e-12)) * 2.2
                        ftxt, fms = await asyncio.to_thread(asr.transcribe, audio, 16000, False)
                        print(f"[EOS-ASR] {fms:.0f}ms rms={rms_peak:.3f} text={ftxt!r}", flush=True)
                        if ftxt:
                            await sess.dispatch_utterance(ftxt, asr_ms=fms, rms_peak=float(rms_peak))
                        else:
                            await sess.send_json({"type": "state", "state": "listening", "caption": "聆听中"})
                    else:
                        await sess.send_json({"type": "state", "state": "listening", "caption": "聆听中"})
            elif mtype == "ptt_start":
                sess.ptt_active = True
                sess._ptt_chunks.clear()
                await sess.trigger_barge_in("ptt_press")
                await sess.send_json({"type": "state", "state": "user_speaking", "caption": "🎙️ 按住说话中（松开即执行）..."})
            elif mtype == "ptt_end":
                sess.ptt_active = False
                if sess._ptt_chunks:
                    audio = np.concatenate(sess._ptt_chunks)
                    sess._ptt_chunks.clear()
                    ftxt, fms = await asyncio.to_thread(asr.transcribe, audio, 16000, False)
                    if ftxt:
                        await sess.dispatch_utterance(ftxt, asr_ms=fms)
                    else:
                        await sess.send_json({"type": "state", "state": "listening", "caption": "没听清，请再说一次"})
                else:
                    await sess.send_json({"type": "state", "state": "listening", "caption": "就绪 · 直接说话或按住右Alt"})
            elif mtype == "text_input":
                ut = str(data.get("text", "")).strip()
                if ut:
                    await sess.dispatch_utterance(ut, asr_ms=0.0, force_direct=True)
            elif mtype == "manual_barge_in":
                await sess.trigger_barge_in("user_esc")
            elif mtype == "approval_decision":
                if sess.pending_approval_ev is not None:
                    sess.pending_approval_ok = data.get("approved") is True
                    sess.pending_approval_ev.set()
            elif mtype == "config":
                if data.get("safety_mode") in ("smart", "strict", "auto"):
                    sess.safety_mode = data["safety_mode"]
                if data.get("listen_mode") in ("smart", "wake", "always"):
                    sess.listen_mode = data["listen_mode"]
                if "annotate_only" in data:
                    sess.annotate_only = bool(data["annotate_only"])
                if data.get("tts_engine") in ("client_sapi", "local", "edge"):
                    sess.tts_engine = data["tts_engine"]
                if "voice_key" in data:
                    sess.voice_key = str(data["voice_key"])
                if "max_lanes" in data:
                    sess.lanes.set_max_lanes(data["max_lanes"])
                    await sess.lanes.notify()
    except WebSocketDisconnect:
        pass
    finally:
        sess.closed = True
        if _native_sessions.get(sid) is sess:
            _native_sessions.pop(sid, None)
        sess.lanes.cancel_all()
        if sess.active_task and not sess.active_task.done():
            sess.active_task.cancel()


@app.get("/")
async def root_info():
    return JSONResponse(
        {
            "status": "ok",
            "service": "QwenDive-Gateway",
            "version": "5.1.0",
            "max_lanes": DEFAULT_MAX_LANES,
            "vllm_backends": len(_vllm_pool.urls),
            "health": "/api/health",
        }
    )
