"""SkyCUA-27B dual-speed CUA backend adapter for QwenDive Gateway.

Translates between QwenDive's multimodal desktop/mobile step loop and SkyCUA's
official v1 HTTP wire protocol (`POST /v1/cua/act`, `GET /readyz`):
  - Maintains per-turn episode history + up to 9 aligned prior screenshots.
  - Translates all 17 SkyCUA v4 actions (normalized 0..1) into QwenDive actions
    (normalized 0..1000) for both Desktop (Windows/macOS/Linux) and Android.
  - Routes GUI operations to SkyCUA-27B (`skycua_dual` / `skycua_fast`) while
    allowing non-GUI conversation, screen explanation, annotation, and self-control
    to delegate cleanly to the Gateway's default chat VLM.
"""
from __future__ import annotations

import base64
import io
import os
import re
import time
from typing import Any
from uuid import uuid4

import httpx
from PIL import Image

try:
    from .utterance import parse_request
except ImportError:
    from utterance import parse_request  # type: ignore[no-redef]


_KEY_ALIASES: dict[str, str] = {
    "return": "enter",
    "kp_enter": "enter",
    "escape": "esc",
    "backspace": "backspace",
    "back_space": "backspace",
    "control": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "alt_l": "alt",
    "alt_r": "alt",
    "option": "alt",
    "shift_l": "shift",
    "shift_r": "shift",
    "super": "win",
    "super_l": "win",
    "super_r": "win",
    "meta": "win",
    "meta_l": "win",
    "meta_r": "win",
    "command": "cmd",
    "cmd_l": "cmd",
    "cmd_r": "cmd",
    "page_up": "pageup",
    "prior": "pageup",
    "pgup": "pageup",
    "page_down": "pagedown",
    "next": "pagedown",
    "pgdn": "pagedown",
    "del": "delete",
    "ins": "insert",
    "spacebar": "space",
    "arrow_up": "up",
    "arrow_down": "down",
    "arrow_left": "left",
    "arrow_right": "right",
    "caps_lock": "capslock",
    "print_screen": "printscreen",
}

_CHAT_OR_SELF_CONTROL_RE = re.compile(
    r"^(?:你好|您好|在吗|哈喽|嗨|早上好|晚上好|谢谢|多谢|再见|拜拜|hello|hi|hey|thanks|thank\s+you|bye)[\s!！。.,，?？]*$"
    r"|(?:切换模型|换个模型|换模型|什么模型|当前模型|闭麦|开麦|静音|取消静音|语音播报|打开语音|关闭语音|休眠|待机|退出持续|关闭持续|开启持续|持续模式)"
    r"|(?:音量|静音|剪贴板|powershell|终端命令|后台执行|后台运行|回溯记忆|刚刚看过|刚才看过)",
    re.I,
)

_EXPLAIN_RE = re.compile(
    r"讲解|解释|总结|介绍|啥意思|什么意思|讲一下|说说这个|这是什么|这是啥|这个是什么|这是干嘛|这是做什么|屏幕上是什么"
    r"|what\s+is\s+this|what's\s+this|explain|summarize|describe\s+(?:this|the)\s+screen",
    re.I,
)

_ANNOTATE_RE = re.compile(
    r"圈出来|画圈|标出|标记|标注|指出来|高光|框出|涂鸦|画个|画一|箭头|划线|下划线|擦掉|清除标注"
    r"|circle|highlight|annotate|draw\s+(?:a|an|the)|sketch|doodle",
    re.I,
)


def resolve_skycua_mode(default: str = "skycua_dual") -> str:
    raw = (os.environ.get("QWENDIVE_SKYCUA_MODE") or default).strip().lower()
    if raw in ("skycua_fast", "skycua_dual", "native_no_think", "native_think"):
        return raw
    return default


def resolve_skycua_max_history_frames(default: int = 2) -> int:
    """Resolve bounded prior-frame count for SkyCUA turns (keeps GPU ViT cache within VRAM)."""
    raw = (os.environ.get("QWENDIVE_SKYCUA_MAX_HISTORY_FRAMES") or "").strip()
    if not raw:
        return max(0, min(9, int(default)))
    try:
        return max(0, min(9, int(raw)))
    except ValueError:
        return max(0, min(9, int(default)))


def resolve_skycua_max_edge(default: int = 1280) -> int:
    """Resolve max long-edge pixels sent to SkyCUA (0 disables downscaling; normalized 0..1 coords stay invariant)."""
    raw = (os.environ.get("QWENDIVE_SKYCUA_MAX_EDGE") or "").strip()
    if not raw:
        return max(0, int(default))
    try:
        val = int(raw)
        if val <= 0:
            return 0
        return max(320, min(3840, val))
    except ValueError:
        return max(0, int(default))


def normalize_skycua_key(raw_key: str) -> str:
    """Normalize X11 / PyAutoGUI / SkyCUA key names to QwenDive `press_hotkey` names."""
    k = (raw_key or "").strip().lower().replace("-", "_")
    if not k:
        return ""
    if k in _KEY_ALIASES:
        return _KEY_ALIASES[k]
    if k.startswith("kp_") and len(k) == 4:
        return k[3]
    return k


def _clamp_1000(val: Any) -> int:
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return 500
    if 0.0 <= fv <= 1.0:
        fv *= 1000.0
    return max(0, min(1000, int(round(fv))))


def inspect_frame_b64(frame_b64: str, *, max_long_edge: int | None = None) -> dict[str, Any]:
    """Build a valid SkyCUA v1 `observation` dict from a base64 JPEG/PNG screenshot.

    Downscales oversized screenshots (> `max_long_edge`, default 1280 px) proportionally to
    keep multi-step GPU ViT patch memory bounded while preserving exact normalized [0, 1] coordinates.
    """
    raw = base64.b64decode(frame_b64)
    encoding = ""
    if raw.startswith(b"\xff\xd8"):
        encoding = "jpeg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        encoding = "png"

    eff_edge = resolve_skycua_max_edge() if max_long_edge is None else max(0, int(max_long_edge))
    with Image.open(io.BytesIO(raw)) as im:
        w, h = im.size
        needs_resize = eff_edge > 0 and max(w, h) > eff_edge
        if needs_resize:
            scale = eff_edge / float(max(w, h))
            nw = max(2, int(round(w * scale / 2.0)) * 2)
            nh = max(2, int(round(h * scale / 2.0)) * 2)
            resized = im.convert("RGB").resize((nw, nh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            resized.save(buf, format="JPEG", quality=85)
            raw = buf.getvalue()
            w, h = nw, nh
            encoding = "jpeg"
            frame_b64 = base64.b64encode(raw).decode("ascii")
        elif not encoding:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=88)
            raw = buf.getvalue()
            encoding = "jpeg"
            frame_b64 = base64.b64encode(raw).decode("ascii")
    return {
        "width": int(w),
        "height": int(h),
        "encoding": encoding,
        "data": frame_b64,
    }


def should_use_skycua_for_step(
    user_text: str,
    frame_b64: str,
    *,
    annotate_only: bool = False,
    qa_lane_mode: bool = False,
    step: int = 1,
    force_addressed: bool = True,
    voiceprint_zone: str = "owner",
    call_app: bool = False,
) -> bool:
    """Return True when the step should execute on SkyCUA-27B rather than the chat VLM."""
    if not frame_b64 or annotate_only or qa_lane_mode:
        return False
    txt = (user_text or "").strip()
    if not txt:
        return False
    if _EXPLAIN_RE.search(txt) or _ANNOTATE_RE.search(txt) or _CHAT_OR_SELF_CONTROL_RE.search(txt):
        return False
    if step == 1:
        if parse_request(txt).kind == "question":
            return False
        # Ambient open-mic or active voice call without explicit wake/text trigger:
        # let chat VLM run the addressee gate first so SkyCUA never acts on side-talk.
        if not force_addressed and (voiceprint_zone != "owner" or call_app):
            return False
    return True


class SkyCuaEpisodeState:
    """Tracks aligned SkyCUA v1 multi-turn history and up to 9 prior frames for one turn."""

    def __init__(self, *, max_history_frames: int = 9) -> None:
        self.episode_id: str = uuid4().hex
        self.max_history_frames: int = max(0, min(9, int(max_history_frames)))
        self.history: list[dict[str, Any]] = []
        self.history_frames: list[dict[str, Any]] = []
        self._pending: tuple[dict[str, Any], dict[str, Any]] | None = None
        self.disabled_for_turn: bool = False
        self.last_error: str = ""

    def mark_failed(self, reason: str = "") -> None:
        """Trip per-turn circuit breaker so subsequent steps skip a failing SkyCUA backend immediately."""
        self.disabled_for_turn = True
        self.last_error = (reason or "")[:200]
        self._pending = None

    def build_request(
        self,
        *,
        task: str,
        observation: dict[str, Any],
        domain: str = "desktop",
        mode: str = "skycua_dual",
        stall_detected: bool = False,
        max_new_tokens: int = 512,
    ) -> dict[str, Any]:
        # SkyCUA wire invariant: len(history_frames) <= 9 and len(history_frames) <= len(history)
        keep_frames = min(self.max_history_frames, len(self.history))
        frames = self.history_frames[-keep_frames:] if keep_frames > 0 else []
        return {
            "version": 1,
            "episode_id": self.episode_id,
            "request_id": uuid4().hex,
            "step": len(self.history),
            "task": task,
            "domain": domain,
            "mode": mode,
            "observation": observation,
            "history": list(self.history),
            "history_frames": list(frames),
            "routing": {
                "stall_detected": bool(stall_detected),
                "verify_before_finish": False,
            },
            "max_new_tokens": int(max_new_tokens),
        }

    def set_pending(self, observation: dict[str, Any], response_dict: dict[str, Any]) -> None:
        plan = response_dict.get("plan") or {}
        if plan.get("actions") and not plan.get("terminal"):
            self._pending = (observation, response_dict)
        else:
            self._pending = None

    def record_execution(self, feedback: str = "") -> None:
        if self._pending is None:
            return
        obs, resp = self._pending
        self._pending = None
        route = resp.get("route") or {}
        accepted = str(route.get("accepted") or "fast")
        if accepted not in ("fast", "native"):
            accepted = "fast"
        plan = resp.get("plan") or {}
        native_resp = resp.get("raw_model_output") if accepted == "native" else None
        self.history.append(
            {
                "step": len(self.history),
                "accepted_route": accepted,
                "plan": plan,
                "feedback": (feedback or "")[:240] if feedback else None,
                "native_response": native_resp,
            }
        )
        self.history_frames.append(obs)
        if len(self.history_frames) > self.max_history_frames:
            self.history_frames = self.history_frames[-self.max_history_frames:]


def _translate_single_action(
    act: dict[str, Any],
    *,
    is_android: bool = False,
) -> tuple[list[dict[str, Any]], bool, str]:
    """Translate one SkyCUA AtomicAction dict into `(qwendive_actions, is_terminal, terminal_kind)`."""
    kind = str(act.get("kind") or "").strip().lower()
    pt = act.get("point")
    end_pt = act.get("end_point")
    has_pt = isinstance(pt, (list, tuple)) and len(pt) >= 2
    x = _clamp_1000(pt[0]) if has_pt else 500
    y = _clamp_1000(pt[1]) if has_pt else 500

    if kind == "done":
        return [], True, "done"
    if kind == "fail":
        return [], True, "fail"

    if kind == "click":
        return [{"act": "click", "x": x, "y": y, "label": "SkyCUA点击"}], False, ""
    if kind == "double_click":
        return [{"act": "double_click", "x": x, "y": y, "label": "SkyCUA双击"}], False, ""
    if kind == "triple_click":
        return [
            {"act": "double_click", "x": x, "y": y, "label": "SkyCUA三击"},
            {"act": "click", "x": x, "y": y, "label": "SkyCUA三击"},
        ], False, ""
    if kind == "right_click":
        if is_android:
            return [{"act": "long_press", "x": x, "y": y, "duration_ms": 650, "label": "SkyCUA长按"}], False, ""
        return [{"act": "right_click", "x": x, "y": y, "label": "SkyCUA右键"}], False, ""
    if kind == "long_press":
        dur = max(400, min(3000, int(act.get("duration_ms") or 650)))
        if is_android:
            return [{"act": "long_press", "x": x, "y": y, "duration_ms": dur, "label": "SkyCUA长按"}], False, ""
        return [
            {"act": "hover", "x": x, "y": y, "label": "移动到长按位置"},
            {"act": "mouse_hold", "button": "left", "duration_ms": dur, "label": "SkyCUA长按"},
        ], False, ""
    if kind in ("hover", "move"):
        if is_android:
            return [], False, ""
        return [{"act": "hover", "x": x, "y": y, "label": "SkyCUA悬停"}], False, ""
    if kind == "drag":
        has_end = isinstance(end_pt, (list, tuple)) and len(end_pt) >= 2
        x2 = _clamp_1000(end_pt[0]) if has_end else x
        y2 = _clamp_1000(end_pt[1]) if has_end else y
        dur = max(180, min(2000, int(act.get("duration_ms") or 380)))
        return [
            {"act": "drag", "x": x, "y": y, "x2": x2, "y2": y2, "duration_ms": dur, "label": "SkyCUA拖拽"}
        ], False, ""
    if kind == "scroll":
        direction = str(act.get("direction") or "down").strip().lower()
        amt = act.get("amount")
        try:
            mag = max(180, min(960, int(round(float(amt) * 120)))) if amt is not None else 450
        except (TypeError, ValueError):
            mag = 450
        if direction in ("left", "right"):
            span = 260 if is_android else 200
            x2 = max(40, min(960, x + (span if direction == "left" else -span)))
            return [
                {"act": "drag", "x": x, "y": y, "x2": x2, "y2": y, "duration_ms": 320, "label": f"横向滚动({direction})"}
            ], False, ""
        dy = mag if direction == "up" else -mag
        return [{"act": "scroll", "x": x, "y": y, "dy": dy, "label": f"滚动({direction})"}], False, ""
    if kind == "type":
        text = str(act.get("text") or "")
        clear = bool(act.get("clear", False))
        enter = bool(act.get("enter", False))
        a_out: dict[str, Any] = {
            "act": "type",
            "text": text,
            "clear": clear,
            "press_enter": enter,
            "click_first": has_pt,
            "label": f"输入:{text[:16]}",
        }
        if has_pt:
            a_out["x"] = x
            a_out["y"] = y
        return [a_out], False, ""
    if kind == "key":
        raw_k = str(act.get("key") or "").strip()
        if "+" in raw_k:
            keys = [normalize_skycua_key(p) for p in raw_k.split("+")]
            keys = [k for k in keys if k]
        else:
            nk = normalize_skycua_key(raw_k)
            keys = [nk] if nk else []
        if not keys:
            return [], False, ""
        if is_android:
            if keys == ["enter"]:
                return [{"act": "type", "text": "", "click_first": False, "press_enter": True, "label": "回车"}], False, ""
            if keys in (["esc"], ["back"]):
                return [{"act": "phone_op", "op": "back", "label": "返回"}], False, ""
            return [], False, ""
        return [{"act": "hotkey", "keys": keys, "label": f"按键:{'+'.join(keys)}"}], False, ""
    if kind == "hotkey":
        raw_keys = act.get("keys") or []
        if isinstance(raw_keys, str):
            raw_keys = raw_keys.split("+")
        keys = [normalize_skycua_key(str(k)) for k in raw_keys]
        keys = [k for k in keys if k]
        if not keys:
            return [], False, ""
        if is_android:
            return [], False, ""
        return [{"act": "hotkey", "keys": keys, "label": f"快捷键:{'+'.join(keys)}"}], False, ""
    if kind == "open_app":
        app_name = str(act.get("app") or act.get("text") or "").strip()
        if not app_name:
            return [], False, ""
        return [{"act": "open_app", "app": app_name, "label": f"打开 {app_name}"}], False, ""
    if kind == "navigate_back":
        if is_android:
            return [{"act": "phone_op", "op": "back", "label": "返回上一页"}], False, ""
        return [{"act": "browser_op", "op": "back", "label": "后退"}], False, ""
    if kind == "navigate_home":
        if is_android:
            return [{"act": "phone_op", "op": "home", "label": "返回桌面"}], False, ""
        return [{"act": "window_op", "op": "show_desktop", "label": "显示桌面"}], False, ""
    if kind == "wait":
        ms = max(250, min(3000, int(act.get("duration_ms") or 700)))
        return [{"act": "wait", "ms": ms, "label": "等待"}], False, ""
    return [], False, ""


def translate_skycua_response_to_plan(
    resp: dict[str, Any],
    *,
    is_android: bool = False,
    reply_lang: str = "zh",
) -> tuple[dict[str, Any], str]:
    """Convert a SkyCUA `/v1/cua/act` JSON response into a QwenDive step `plan` dict + route tag."""
    is_en = (reply_lang or "").strip().lower().startswith("en")
    route_info = resp.get("route") or {}
    accepted = str(route_info.get("accepted") or "fast")
    plan_obj = resp.get("plan") or {}
    terminal = str(plan_obj.get("terminal") or "").strip().lower()
    raw_actions = plan_obj.get("actions") or []

    out_actions: list[dict[str, Any]] = []
    done = False
    fail = False
    for a in raw_actions:
        if not isinstance(a, dict):
            continue
        mapped, is_term, term_kind = _translate_single_action(a, is_android=is_android)
        out_actions.extend(mapped)
        if is_term:
            if term_kind == "fail":
                fail = True
            else:
                done = True

    if terminal == "done":
        done = True
    elif terminal == "fail":
        fail = True

    speak = ""
    if fail:
        done = True
        speak = "I could not complete that action on the current screen." if is_en else "当前画面暂时无法完成该操作。"
    elif done and not out_actions:
        speak = "Done." if is_en else "已完成。"

    return {
        "addressed": True,
        "done": bool(done),
        "sensitive": False,
        "speak": speak,
        "actions": out_actions,
        "skycua_route": accepted,
        "skycua_entropy": route_info.get("entropy"),
    }, accepted


async def check_skycua_health(http_client: httpx.AsyncClient, base_url: str, *, timeout: float = 3.0) -> bool:
    """Probe SkyCUA `/readyz` endpoint."""
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]
    try:
        r = await http_client.get(f"{url}/readyz", timeout=timeout)
        if r.status_code != 200:
            return False
        data = r.json()
        return bool(data.get("ready") is True)
    except Exception:
        return False


async def call_skycua_act(
    http_client: httpx.AsyncClient,
    base_url: str,
    *,
    frame_b64: str,
    task: str,
    is_android: bool = False,
    reply_lang: str = "zh",
    episode: SkyCuaEpisodeState | None = None,
    stall_detected: bool = False,
    mode: str | None = None,
    timeout: float = 60.0,
) -> tuple[dict[str, Any] | None, float, str]:
    """Call SkyCUA `POST /v1/cua/act` and return `(qwendive_plan, latency_ms, track)`."""
    t0 = time.perf_counter()
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]
    ep = episode if episode is not None else SkyCuaEpisodeState()
    obs = inspect_frame_b64(frame_b64)
    eff_mode = mode or resolve_skycua_mode("skycua_dual")
    domain = "mobile" if is_android else "desktop"
    payload = ep.build_request(
        task=task,
        observation=obs,
        domain=domain,
        mode=eff_mode,
        stall_detected=stall_detected,
    )
    resp = await http_client.post(f"{url}/v1/cua/act", json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    if data.get("status") != "ok":
        return None, elapsed_ms, f"skycua_err:{data.get('failure_kind') or 'unknown'}"
    ep.set_pending(obs, data)
    plan, accepted = translate_skycua_response_to_plan(data, is_android=is_android, reply_lang=reply_lang)
    return plan, elapsed_ms, f"skycua_{accepted}"
