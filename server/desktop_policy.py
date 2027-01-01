"""Session-scoped desktop intent, distinct from parallel chat and episodic recall."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal

from client.launch_intent import parse_launch_goal, resolve_web_search, resolve_web_site
from client.grounding import has_keypad

if __package__:
    from .utterance import parse_request
else:
    from utterance import parse_request

_ADDRESS = re.compile(r"地址|网址|搜索引擎|address|omnibox|urlbar|locationbar|editandsearch|search or", re.I)
_BROWSER = re.compile(r"^(?:(?:msedge|chrome|firefox|brave|opera|vivaldi|iexplore|browser)\.exe\b"
                      r"|(?:safari|google chrome|microsoft edge|firefox|brave browser|arc) \| )", re.I)
_READ = {"wait", "annotate", "draw", "callout", "recall_memory"}
_POINTER = {"click", "double_click", "right_click", "hover"}
_ARITHMETIC = re.compile(
    r"(?:请|帮我|给我|算一下|计算一下|计算|算算|算|输入|求|[\s，,])*"
    r"([0-9]{1,12})\s*(加上?|减去?|乘以?|除以|[+*/×÷-])\s*([0-9]{1,12})"
    r"(?:等于多少|是多少|等于几|[=？?。！!\s])*"
)


class Reobserve(ValueError):
    """The proposed desktop action is unsupported by the current evidence."""


def simple_expression(text: str) -> tuple[str, str]:
    m = _ARITHMETIC.fullmatch(text.strip())
    if not m:
        return "", ""
    a, op, b = m.groups()
    op = {"加": "+", "减": "-", "乘": "*", "×": "*", "除": "/", "÷": "/"}.get(op[0], op)
    if op == "/" and not int(b):
        return "", ""
    x, y = Decimal(a), Decimal(b)
    value = {"+": x.__add__, "-": x.__sub__, "*": x.__mul__, "/": x.__truediv__}[op](y)
    return a + op + b, format(value, "f")


def search_fields(ctx: dict) -> list[dict]:
    """Prefer verified document inputs over browser chrome, independent of site."""
    out = []
    for c in ctx.get("uia") or []:
        if c.get("t") not in {"Input", "Combo"} or not c.get("id"):
            continue
        label = str(c.get("n", "")) + " " + str(c.get("aid", ""))
        if _BROWSER.match(ctx.get("foreground_title", "")) and c.get("doc") is not True:
            continue
        if not _ADDRESS.search(label) and re.search(r"搜索|搜一搜|查找|search|find", label, re.I):
            out.append(c)
    return out


def search_term(text: str) -> str:
    return parse_request(text).query


@dataclass
class DesktopScope:
    goal: str = ""
    window: str = ""
    hwnd: str = ""
    updated: float = 0.0
    blocked: bool = False

    def invalidate(self) -> None:
        self.goal = self.window = self.hwnd = ""
        self.updated = time.monotonic()
        self.blocked = False

    def pending_failure(self) -> bool:
        return False

    def remember(self, goal: str, ctx: dict) -> None:
        self.goal = goal[:120]
        self.window = str(ctx.get("foreground_title", ""))[:120]
        self.hwnd = str(ctx.get("foreground_id") or "")
        self.updated = time.monotonic()
        self.blocked = False

    def current(self) -> bool:
        return bool(self.goal and time.monotonic() - self.updated < 120)

    def changed(self, ctx: dict) -> bool:
        return False

    def hint(self, scoped: bool) -> str:
        last = {"previous_task": self.goal, "observed_window": self.window} if self.current() else {}
        return json.dumps({**last, "prefer_in_current_view": scoped}, ensure_ascii=False)


def plan_action(action: dict, *, done: bool = False, speak: str = "") -> dict:
    return {"addressed": True, "sensitive": False, "done": done, "speak": speak, "actions": [action]}


_LOCAL_COMPLAINT_OR_STATUS_RE = re.compile(
    r"(?:现在|刚才|怎么|为什么).{0,10}还是|搜索框(?:里|中)?(?:还是|是|没)|搜索结果(?:还是|不对|没)|"
    r"打开了吗|没打开|还没打开|不搜这个|别搜这个|不是这个|重新搜|没生效|真拉|难使|点错了|搜错了",
    re.I,
)


def local_step(text: str, ctx: dict, launched: bool, scoped: bool, *, lang: str = "zh") -> dict | None:
    is_en = (lang or "").strip().lower().startswith("en")
    # NEVER hijack complaints, status observations, or corrections with 0ms local shortcuts!
    if _LOCAL_COMPLAINT_OR_STATUS_RE.search(text or ""):
        return None
    if not launched:
        ws = resolve_web_search(text)
        if ws is not None:
            site_label, q, url, has_followup = ws
            spk = (f"Searching {q[:16]} on {site_label}." if is_en else f"已打开{site_label}搜索{q[:12]}。") if not has_followup else ""
            return plan_action(
                {"act": "open_app", "app": url, "label": f"{site_label}搜索:{q[:16]}"},
                done=not has_followup,
                speak=spk,
            )
    app, tail = parse_launch_goal(text)
    if app and not launched:
        if app.strip().lower() in ("桌面", "desktop"):
            fg_t = str((ctx or {}).get("foreground_title") or "")
            if "文件资源管理器" in fg_t or "file explorer" in fg_t.lower():
                return plan_action(
                    {"act": "system_op", "op": "explorer_path", "value": "desktop", "label": "Open Desktop folder" if is_en else "打开桌面文件夹"},
                    done=not tail,
                    speak=("Opened Desktop folder." if is_en else "已打开桌面文件夹。") if not tail else "",
                )
            return plan_action(
                {"act": "window_op", "op": "show_desktop", "label": "Show Desktop" if is_en else "显示桌面"},
                done=not tail,
                speak=("Switched to Desktop." if is_en else "已切换到桌面。") if not tail else "",
            )
        if re.search(r"(?:设置|settings)$", app, re.I):
            return plan_action(
                {"act": "system_op", "op": "settings", "value": app, "label": f"Open {app}" if is_en else f"打开{app}"},
                done=not tail,
                speak=(f"Opened {app}." if is_en else f"已打开{app}。") if not tail else "",
            )
        site_url = resolve_web_site(app)
        if site_url:
            return plan_action(
                {"act": "open_app", "app": site_url, "label": f"Open {app}" if is_en else f"打开{app}"},
                done=not tail,
                speak=(f"Opened {app}." if is_en else f"已打开{app}。") if not tail else "",
            )
        return plan_action(
            {"act": "open_app", "app": app, "label": f"Open {app}" if is_en else f"打开{app}"},
            done=not tail,
            speak=(f"Opening {app}." if is_en else f"已请求打开{app}。") if not tail else "",
        )
    task = tail if launched and tail else text
    expr, _ = simple_expression(task)
    if has_keypad(ctx):
        if expr:
            return plan_action(
                {"act": "keypad", "text": expr, "label": "Enter expression" if is_en else "输入算式"},
                done=True,
                speak=f"Entered {expr}." if is_en else f"已输入{expr}。",
            )
        # Unknown speech between two operands is not permission to guess a key.
        if re.fullmatch(r"(?:请|帮我|给我|算一下|计算一下|计算|算算|算|求|[\s，,])*"
                        r"\d{1,12}\s*[^0-9\s]{1,4}\s*\d{1,12}[？?。！!\s]*", task):
            return {"addressed": True, "sensitive": False, "done": True, "actions": [],
                    "speak": "I didn't catch that math expression. Please repeat the numbers and operator." if is_en else "这条算式没听清，请再说一遍数字和运算符。"}
    term = search_term(task)
    candidates = search_fields(ctx)
    if (scoped and term and len(candidates) == 1 and len(term) <= 160
            and not re.search(r"[\n\r，,；;]|然后|接着|并且|再点|再打开|并打开|并播放|and then", term, re.I)):
        c = candidates[0]
        return {"addressed": True, "done": True, "sensitive": False,
                "speak": (f"Searching for {term[:16]} on this page." if is_en else f"已在当前页面搜索{term[:12]}。"), "actions": [
            {"act": "click", "target_id": c["id"], "label": "Select search box" if is_en else "选择搜索框"},
            {"act": "type", "click_first": False, "text": term, "clear": True,
             "press_enter": True, "label": "Search on page" if is_en else "在当前页面搜索"},
        ]}
    return None


_ACCEL_SUFFIX_RE = re.compile(r"\s*\(&?[a-z0-9]\)\s*", re.I)

# High-risk / state-transition hotkeys that open modal dialogs, save/overwrite, close, or delete.
# Never allow speculative actions after them in the same batch without a fresh screen + UIA observation.
_HIGH_RISK_HOTKEYS: set[frozenset[str]] = {
    frozenset({"ctrl", "s"}),
    frozenset({"ctrl", "shift", "s"}),
    frozenset({"cmd", "s"}),
    frozenset({"cmd", "shift", "s"}),
    frozenset({"f12"}),
    frozenset({"ctrl", "o"}),
    frozenset({"cmd", "o"}),
    frozenset({"ctrl", "w"}),
    frozenset({"cmd", "w"}),
    frozenset({"alt", "f4"}),
    frozenset({"cmd", "q"}),
    frozenset({"delete"}),
    frozenset({"shift", "delete"}),
}

_SAVE_HOTKEYS: set[frozenset[str]] = {
    frozenset({"ctrl", "s"}),
    frozenset({"ctrl", "shift", "s"}),
    frozenset({"cmd", "s"}),
    frozenset({"cmd", "shift", "s"}),
    frozenset({"f12"}),
}


def normalize_uia_label(label: str) -> str:
    """Normalize a UIA control name by stripping Win32 accelerator hints like '(S)', '(&S)', '&', and trailing colons."""
    s = _ACCEL_SUFFIX_RE.sub("", (label or ""))
    s = s.replace("&", "").rstrip(":：").strip().lower()
    return " ".join(s.split())


def is_high_risk_transition_action(action: dict) -> bool:
    """True for save/open/close/delete actions that MUST force a post-action re-observe barrier."""
    act = str(action.get("act", "")).lower()
    if act == "hotkey":
        ks = frozenset(str(k).strip().lower() for k in (action.get("keys") or []) if str(k).strip())
        return ks in _HIGH_RISK_HOTKEYS
    if act == "window_op" and str(action.get("op", "")).strip().lower() == "close":
        return True
    return False


def is_save_trigger_action(action: dict) -> bool:
    """True when the action invokes a Save / Save As shortcut."""
    if str(action.get("act", "")).lower() != "hotkey":
        return False
    ks = frozenset(str(k).strip().lower() for k in (action.get("keys") or []) if str(k).strip())
    return ks in _SAVE_HOTKEYS


def _unique_uia_by_name(label: str, controls: list[dict]) -> dict | None:
    """Find a unique UIA control matching `label` (exact first, then accelerator-normalized e.g. 保存(S) <-> 保存)."""
    raw = " ".join((label or "").strip().lower().split())
    if not raw:
        return None
    exact = [c for c in controls if " ".join(str(c.get("n") or "").strip().lower().split()) == raw]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    norm = normalize_uia_label(label)
    if not norm:
        return None
    matches = [c for c in controls if normalize_uia_label(str(c.get("n") or "")) == norm]
    return matches[0] if len(matches) == 1 else None


_SELF_APP_RE = re.compile(r"^(?:qwendive|千跃|qwendive\s*\(千跃\)|qwendive\.exe)$", re.I)

_HOTKEY_CANON_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "escape": "esc",
    "return": "enter",
    "del": "delete",
    "bs": "backspace",
    "ins": "insert",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "prtsc": "printscreen",
    "snapshot": "printscreen",
    "spacebar": "space",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "lwin": "win",
    "rwin": "win",
    "super": "win",
    "meta": "win",
    "command": "cmd",
    "option": "alt",
    "menu": "alt",
    "plus": "plus",
    "equal": "equal",
    "minus": "minus",
}
_VALID_HOTKEY_KEYS: frozenset[str] = frozenset({
    "backspace", "tab", "enter", "shift", "ctrl", "alt", "esc", "space",
    "pageup", "pagedown", "end", "home", "left", "up", "right", "down",
    "insert", "delete", "win", "cmd", "printscreen", "capslock", "numlock", "scrolllock", "pause",
    "plus", "equal", "minus", "comma", "period", "slash", "backslash", "backtick",
    "bracketleft", "bracketright", "semicolon", "quote",
    "+", "=", "-", ",", ".", "/", "\\", "`", "[", "]", ";", "'",
    *(f"f{i}" for i in range(1, 13)),
    *list("abcdefghijklmnopqrstuvwxyz0123456789"),
})


def _clamp_coord_int(v: Any, dim: int = 0, use_pixels: bool = False) -> int | None:
    if type(v) is bool or v is None:
        return None
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None
    if use_pixels and dim > 1000:
        fv = (fv / float(dim)) * 1000.0
    return max(0, min(1000, int(round(fv))))


def _normalize_pointer_coords(action: dict, ctx: dict) -> None:
    """Normalize numeric coordinates into [0, 1000] ints.

    Distinguishes true native pixel space (e.g. x > 1000, y > 1000 on >1000px screens,
    or exact half-resolution pixel center like 960,540 on 1920x1080) from normalized 0..1000 coords.
    """
    sw = int((ctx or {}).get("screen_w") or 0)
    sh = int((ctx or {}).get("screen_h") or 0)
    x_keys = ("x", "x1", "x2")
    y_keys = ("y", "y1", "y2")
    x_nums = [float(action[k]) for k in x_keys if type(action.get(k)) is not bool and isinstance(action.get(k), (int, float))]
    y_nums = [float(action[k]) for k in y_keys if type(action.get(k)) is not bool and isinstance(action.get(k), (int, float))]
    if not x_nums and not y_nums:
        return
    # Detect exact half-screen pixel center leakage (e.g. 960,540 on 1920x1080 -> 500,500)
    half_px_center = (
        sw >= 1600
        and sh >= 900
        and len(x_nums) == 1
        and len(y_nums) == 1
        and abs(x_nums[0] - (sw / 2.0)) <= 2.0
        and abs(y_nums[0] - (sh / 2.0)) <= 2.0
    )
    use_px = (
        half_px_center
        or any(v > 1000.0 for v in x_nums)
        or (sh > 1080 and any(v > 1000.0 for v in y_nums))
        or (sh > 1000 and any(v > 1050.0 for v in y_nums))
    )
    eff_w = sw if sw > 1000 else (max(int(max(x_nums, default=1920)), 1920) if use_px else 0)
    eff_h = sh if sh > 1000 else (max(int(max(y_nums, default=1080)), 1080) if use_px else 0)
    for k in x_keys:
        if k in action and action[k] is not None:
            nv = _clamp_coord_int(action[k], eff_w, use_px)
            if nv is not None:
                action[k] = nv
    for k in y_keys:
        if k in action and action[k] is not None:
            nv = _clamp_coord_int(action[k], eff_h, use_px)
            if nv is not None:
                action[k] = nv


_INNER_MODAL_CLOSE_RE = re.compile(
    r"(?:关闭|关掉|取消|dismiss|close).{0,16}(?:弹窗|弹框|对话框|登录框|验证框|广告|浮窗|遮罩|popup|modal|dialog)"
    r"|(?:弹窗|弹框|对话框|登录框|验证框|popup|modal|dialog).{0,16}(?:关闭|关掉|右上角.{0,4}[xX×叉]|close)",
    re.I,
)
_EXPLICIT_HOST_WINDOW_CLOSE_RE = re.compile(
    r"整个窗口|关闭窗口|关闭浏览器|关闭应用|退出浏览器|close\s+window",
    re.I,
)


_OS_APP_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "notepad": ("notepad", "记事本"),
    "记事本": ("notepad", "记事本"),
    "calc": ("calc", "calculator", "计算器"),
    "calculator": ("calc", "calculator", "计算器"),
    "计算器": ("calc", "calculator", "计算器"),
    "mspaint": ("mspaint", "paint", "画图"),
    "画图": ("mspaint", "paint", "画图"),
    "msedge": ("msedge", "edge", "浏览器"),
    "edge": ("msedge", "edge", "浏览器"),
    "浏览器": ("msedge", "chrome", "firefox", "brave", "opera", "360chrome", "edge"),
    "explorer": ("explorer", "资源管理器", "文件资源管理器"),
    "资源管理器": ("explorer", "资源管理器", "文件资源管理器"),
    "wps": ("wps", "wpsoffice"),
    "wechat": ("wechat", "weixin", "微信"),
    "微信": ("wechat", "weixin", "微信"),
    "cloudmusic": ("cloudmusic", "网易云音乐"),
    "网易云音乐": ("cloudmusic", "网易云音乐"),
}
_TAB_CLOSE_LABEL_RE = re.compile(r"(?:关闭|关掉|close).{0,16}(?:标签|页签|tab)", re.I)


def app_matches_foreground(app_name: str, fg_title: str) -> bool:
    """True when `app_name` clearly refers to the window already active in `fg_title`."""
    raw_app = (app_name or "").strip()
    raw_fg = (fg_title or "").strip()
    if not raw_app or not raw_fg or raw_app.lower().startswith(("http://", "https://")):
        return False
    app_norm = re.sub(r"[\s\-_\.]+", "", raw_app.lower()).removesuffix("exe")
    fg_norm = re.sub(r"[\s\-_\.]+", "", raw_fg.lower())
    if not app_norm or len(app_norm) < 2:
        return False
    tokens = _OS_APP_EQUIVALENTS.get(app_norm, (app_norm,))
    for tok in tokens:
        if len(tok) >= 2 and tok in fg_norm:
            return True
    return False


def _prevent_batch_tab_close_drift(actions: list[dict]) -> list[dict]:
    """Stop batching 2+ fixed-coordinate clicks in the top tab strip (`y <= 68`) when closing tabs.

    Closing tab #1 immediately shifts and resizes every remaining tab in Edge/Chrome/Firefox/WPS,
    so subsequent pre-computed fixed-coordinate clicks in the same batch miss or close the wrong tab.
    Truncating after the 1st tab-close click lets the planner observe fresh post-shift coordinates.
    """
    out: list[dict] = []
    tab_closes = 0
    for a in actions:
        act = str(a.get("act", "")).lower()
        y_val = a.get("y")
        lbl = str(a.get("label") or "")
        is_tab_close_click = (
            act == "click"
            and isinstance(y_val, int)
            and y_val <= 68
            and bool(_TAB_CLOSE_LABEL_RE.search(lbl))
        )
        if is_tab_close_click:
            tab_closes += 1
            if tab_closes >= 2:
                break
        out.append(a)
    return out


def _sanitize_gesture_pairs(actions: list[dict]) -> list[dict]:
    """Ensure stateful hold/release primitives within a single batch are paired cleanly.

    Client `Gestures` starts each batch with an empty held set and releases all held
    inputs at batch end. Two VLM protocol mistakes cause deterministic batch crashes:
      1) Emitting `mouse_hold` (timed press+release) followed by `mouse_up` for the
         same button instead of `mouse_down` -> ... -> `mouse_up`.
      2) Emitting an orphan `mouse_up` / `key_up` with no matching preceding `*_down`
         in the same batch (`ValueError: Input not held`).
    """
    out: list[dict] = []
    held_mouse: set[str] = set()
    held_keys: set[str] = set()
    n = len(actions)
    for i, action in enumerate(actions):
        act = str(action.get("act", "")).lower()
        if act == "mouse_down":
            btn = str(action.get("button") or "left").strip().lower()
            if btn in held_mouse:
                continue
            held_mouse.add(btn)
            out.append(action)
        elif act == "mouse_hold":
            btn = str(action.get("button") or "left").strip().lower()
            has_later_up = any(
                str(actions[j].get("act", "")).lower() == "mouse_up"
                and str(actions[j].get("button") or "left").strip().lower() == btn
                for j in range(i + 1, n)
            )
            if has_later_up:
                converted = {k: v for k, v in action.items() if k not in ("duration_ms", "duration", "ms")}
                converted["act"] = "mouse_down"
                converted["button"] = btn
                if btn not in held_mouse:
                    held_mouse.add(btn)
                    out.append(converted)
            else:
                out.append(action)
        elif act == "mouse_up":
            btn = str(action.get("button") or "left").strip().lower()
            if btn not in held_mouse:
                continue
            held_mouse.discard(btn)
            out.append(action)
        elif act == "key_down":
            k = str(action.get("key") or "").strip().lower()
            if not k or k in held_keys:
                continue
            held_keys.add(k)
            out.append(action)
        elif act == "key_hold":
            k = str(action.get("key") or "").strip().lower()
            has_later_up = bool(k) and any(
                str(actions[j].get("act", "")).lower() == "key_up"
                and str(actions[j].get("key") or "").strip().lower() == k
                for j in range(i + 1, n)
            )
            if has_later_up:
                converted = {kk: vv for kk, vv in action.items() if kk not in ("duration_ms", "duration", "ms")}
                converted["act"] = "key_down"
                if k not in held_keys:
                    held_keys.add(k)
                    out.append(converted)
            else:
                out.append(action)
        elif act == "key_up":
            k = str(action.get("key") or "").strip().lower()
            if not k or k not in held_keys:
                continue
            held_keys.discard(k)
            out.append(action)
        elif act == "release_all":
            held_mouse.clear()
            held_keys.clear()
            out.append(action)
        else:
            out.append(action)
    return out


def bind_actions(actions: list[dict], ctx: dict, scoped: bool, *, keypad: str = "", user_text: str = "") -> list[dict]:
    """Bind compact model target_ids & unique UIA control names to exact observed coordinates."""
    controls = (ctx.get("uia") or [])[:60]
    by_id = {str(c["id"]): c for c in controls if c.get("id")}
    bound = []
    selected = None
    for raw in actions:
        action = {k: v for k, v in raw.items() if not k.startswith("_")}
        act = action["act"] = str(action.get("act", "")).lower()
        # Drop malformed bg_subtask without a real command so it never wastes a full turn
        if act == "bg_subtask" and not str(action.get("cmd") or "").strip():
            continue
        # Never steal focus to QwenDive's own console on casual greetings unless explicitly requested
        if act == "focus_window":
            target_app = str(action.get("app") or "").strip()
            if _SELF_APP_RE.match(target_app) and not re.search(r"qwendive|千跃|控制台|主窗口", user_text or "", re.I):
                continue
        # Sanitize & validate hotkey actions (normalize aliases; drop invalid non-key tokens like "click")
        if act == "hotkey":
            raw_keys = action.get("keys")
            if isinstance(raw_keys, list):
                clean_keys = [str(k).strip().lower() for k in raw_keys if str(k).strip()]
            elif isinstance(action.get("key"), str) and action["key"].strip():
                clean_keys = [k.strip().lower() for k in re.split(r"[+\s]+", action["key"].strip()) if k.strip()]
            else:
                clean_keys = []
            norm_keys = [_HOTKEY_CANON_ALIASES.get(k, k) for k in clean_keys]
            if not norm_keys or any(k not in _VALID_HOTKEY_KEYS for k in norm_keys):
                continue
            action["keys"] = norm_keys
        if act in _POINTER or act in ("type", "scroll", "drag", "swipe", "long_press", "click_text"):
            if act in ("drag", "swipe"):
                if "x" not in action and "x1" in action:
                    action["x"] = action["x1"]
                if "y" not in action and "y1" in action:
                    action["y"] = action["y1"]
            _normalize_pointer_coords(action, ctx)
        if "target_id" in action:
            ident = str(action["target_id"]).lstrip("#")
            if ident.isdigit() and 0 < int(ident) <= len(controls):
                ident = str(controls[int(ident) - 1].get("id", ""))
            c = by_id.get(ident)
            if c and act == "click" and ident.startswith("u"):
                action.update(target_id=ident, x=c["x"], y=c["y"])
                selected = c if c.get("t") in {"Input", "Combo"} else None
            elif c and act in ("annotate", "draw", "callout") and c.get("bbox"):
                action.setdefault("x", c["x"])
                action.setdefault("y", c["y"])
                action.setdefault("bbox", list(c["bbox"]))
                action.pop("target_id", None)
            else:
                # Gracefully fall back to visual (x, y) if provided instead of blocking execution
                action.pop("target_id", None)
                selected = None
        elif act in _POINTER and action.get("label"):
            # Unique-name UIA snapping: if model named an exact unique UIA control near its guessed (x, y),
            # snap to the exact observed control center so small pixel errors never miss the button.
            c = _unique_uia_by_name(str(action["label"]), controls)
            if c and isinstance(c.get("x"), int) and isinstance(c.get("y"), int):
                gx, gy = action.get("x"), action.get("y")
                close = (
                    type(gx) is not int or type(gy) is not int
                    or max(abs(gx - c["x"]), abs(gy - c["y"])) <= 140
                )
                if close:
                    action["x"], action["y"] = c["x"], c["y"]
                    if act == "click" and str(c.get("id", "")).startswith("u"):
                        action["target_id"] = str(c["id"])
                        selected = c if c.get("t") in {"Input", "Combo"} else None
        elif act in ("annotate", "draw", "callout") and not ({"x1", "y1", "x2", "y2"} <= action.keys() or action.get("bbox")):
            c = _unique_uia_by_name(str(action.get("label") or action.get("title") or ""), controls)
            if c and isinstance(c.get("bbox"), list) and len(c["bbox"]) == 4:
                gx, gy = action.get("x"), action.get("y")
                if type(gx) is not int or type(gy) is not int or max(abs(gx - c["x"]), abs(gy - c["y"])) <= 150:
                    action["x"], action["y"] = c["x"], c["y"]
                    action["bbox"] = list(c["bbox"])
        elif act == "type" and selected and not action.get("click_first", True):
            action["_focus_id"] = selected["id"]
        elif act not in _READ:
            selected = None
        if act == "keypad" and (not keypad or action.get("text") != keypad or not has_keypad(ctx)):
            raise Reobserve("当前窗口没有可确认的数字键盘。")
        if act in _POINTER or (act == "type" and action.get("click_first", True)):
            if any(type(action.get(k)) is not int or not 0 <= action[k] <= 1000 for k in ("x", "y")):
                continue
        if act in _POINTER and not action.get("target_id"):
            ax, ay = int(action["x"]), int(action["y"])
            lbl_s = str(action.get("label") or "")
            is_android_ctx = str((ctx or {}).get("client_os") or "").strip().lower() == "android"
            # Guard 1: Closing an INNER modal/popup must NEVER click the host OS window's top-right X (x>=960, y<=38)!
            if (
                not is_android_ctx
                and ax >= 960
                and ay <= 38
                and _INNER_MODAL_CLOSE_RE.search(lbl_s)
                and not _EXPLICIT_HOST_WINDOW_CLOSE_RE.search(lbl_s)
                and not _EXPLICIT_HOST_WINDOW_CLOSE_RE.search(user_text or "")
            ):
                raise Reobserve(
                    "MODAL_CLOSE_GUARD: 目标是关闭页内弹窗/对话框，但坐标落在宿主机窗口右上角关闭按钮(X)上，"
                    "已安全拦截以防误关整个应用窗口！请点击弹窗内部的关闭按钮或直接按 Esc。"
                )
            # Guard 2: Dead-on 1px extreme right screen edge mid-screen (x==1000, 40<y<960) is always pixel overflow/drift!
            if ax == 1000 and 40 < ay < 960:
                raise Reobserve(
                    "EDGE_COORD_GUARD: 坐标 x=1000 落在屏幕最右 1px 边缘外，疑似像素坐标溢出或定位漂移。"
                    "请重新核对目标的 0..1000 归一化中心坐标，或改用 click_text / UIA target_id！"
                )
            # Guard 3: Android system navigation bar safe-area clamp so bottom-tab taps never hit OS Home/Recents!
            if is_android_ctx:
                raw_safe = (ctx or {}).get("safe_bottom_y")
                if raw_safe is not None:
                    nav_top_y = max(860, min(995, int(raw_safe)))
                elif (ctx or {}).get("has_nav_bar") is False:
                    nav_top_y = 988
                else:
                    nav_top_y = 948
                if ay >= nav_top_y:
                    action["y"] = max(840, nav_top_y - 12)
        if act in ("drag", "swipe"):
            if any(type(action.get(k)) is not int or not 0 <= action[k] <= 1000 for k in ("x", "y", "x2", "y2")):
                continue
        if act in ("scroll", "long_press"):
            if ("x" in action or "y" in action) and any(
                type(action.get(k)) is not int or not 0 <= action[k] <= 1000 for k in ("x", "y")
            ):
                action.pop("x", None)
                action.pop("y", None)
        if ctx.get("platform") == "macOS":
            action["_foreground_id"] = ctx.get("foreground_id", "0")
        bound.append(action)
        if act in ("open_app", "focus_window", "hover") or is_high_risk_transition_action(action):
            break
    return _prevent_batch_tab_close_drift(_sanitize_gesture_pairs(bound))
