"""Approval rules shared by fast and multi-step gateway plans."""
import json
import re

from client.stop_intent import is_stop_intent
from client.feedback import feedback_signal


DANGEROUS_PATTERNS = (
    r"\bremove-item\b", r"\brm\b", r"\bdel\b", r"\berase\b", r"\brmdir\b", r"\bformat-volume\b", r"\bformat\s+[a-z]:",
    r"\bshutdown\b", r"\brestart-computer\b", r"\bstop-process\b", r"\btaskkill\b",
    r"\breg\s+delete\b", r"\bnet\s+user\b", r"\bset-executionpolicy\b", r"\bcurl\b",
    r"\biwr\b", r"\binvoke-webrequest\b", r"\binvoke-restmethod\b", r"\birm\b", r"\bwget\b",
    r"\binvoke-expression\b", r"\biex\b", r"-enc(?:odedcommand)?\b", r"\bfrombase64string\b",
    r"\bstart-process\b", r"\bsaps\b", r"\bstart-bitstransfer\b", r"\bdownload(?:string|file)\b",
    r"\b(?:ri|rd|rp|sp|spps|kill|sal|sbp)\b", r"\b(?:cmd|powershell|pwsh|wscript|cscript|mshta|rundll32|regsvr32|certutil|bitsadmin)\b",
    r"\b(?:schtasks|netsh|icacls|takeown|set-content|add-content|out-file|new-item|set-item|copy-item|move-item|rename-item)\b",
    r"\b(?:python\d*(?:\.\d+)?|node|perl|ruby|bash|sh)\s+-[ce]\b",
    r"\bsudo\b", r"\bpkill\b", r"\bkillall\b", r"\bmkfs\b", r"\bdd\s+if=",
    r"\breboot\b", r"\bpoweroff\b", r"\bsystemctl\s+(?:stop|disable|kill|poweroff|reboot)\b",
)

# Strict read-only diagnostic command allowlist: any bg_subtask outside this set requires user confirmation,
# eliminating blacklist-bypass risks via PowerShell aliases or indirect prompt injection.
_SHELL_META_RE = re.compile(r"[|;`<>]|[$][(]|\r|\n")
_SAFE_READONLY_VERBS = frozenset({
    "get-date", "get-location", "pwd", "dir", "ls", "whoami", "hostname",
    "uname", "sw_vers", "df", "uptime", "free", "ps", "get-process",
    "get-childitem", "ipconfig", "ifconfig", "date",
})
_SAFE_GIT_SUBCMDS = frozenset({"status", "log", "diff", "branch", "show"})


_BRANCH_LIST_FLAGS = frozenset({
    "-a", "-r", "-v", "-vv", "--all", "--remotes", "--list", "--verbose",
    "--show-current", "--no-color", "--color=never",
})


def _git_args_readonly(sub: str, args: list[str]) -> bool:
    """The subcommand alone is not read-only: branch creates and deletes, log/show/diff write with --output."""
    low = [a.lower() for a in args]
    if sub == "branch":
        # Listing only. A bare name creates a branch, and -d/-D/-m/-c/-u/--delete and friends mutate.
        return all(
            a in _BRANCH_LIST_FLAGS
            or a.startswith(("--list=", "--format="))
            or (a.startswith("-") and not a.startswith("--") and set(a[1:]) <= set("avrl"))
            for a in low
        )
    return not any(
        a == "--output" or a.startswith("--output=") or a in ("--ext-diff", "--textconv")
        for a in low
    )


def _verb_args_readonly(head: str, args: list[str]) -> bool:
    """Allowlisted verbs that mutate when given arguments stay diagnostics only in their display forms."""
    low = [a.lower() for a in args]
    if head == "date":
        # Bare date and format/zone display flags read the clock; a date argument sets it.
        return all(
            a.startswith("+") or a in ("-u", "-r", "--utc", "--rfc-email", "--iso-8601")
            or a.startswith(("--iso-8601=", "-i"))
            for a in low
        )
    if head == "hostname":
        # Bare hostname and the display flags read the name; a name argument renames the machine.
        return all(a in ("-f", "-s", "-i", "-a", "-d", "-y", "--fqdn", "--short",
                         "--all-ip-addresses", "--alias", "--domain", "--yp", "--nis") for a in low)
    if head == "ipconfig":
        # Display forms only; /release, /renew and /flushdns mutate network state.
        return all(a in ("/all", "/displaydns") for a in low)
    if head == "ifconfig":
        # Bare, -a/-s, or one interface name displays; a second argument configures the interface.
        return len(low) <= 1 and all(not a.startswith("-") or a in ("-a", "-s") for a in low)
    return True


def _is_readonly_diagnostic_command(cmd: str) -> bool:
    raw = (cmd or "").strip()
    if not raw or len(raw) > 200 or _SHELL_META_RE.search(raw):
        return False
    segments = [seg.strip() for seg in raw.split("&&")]
    if not segments or any(not seg for seg in segments):
        return False
    for seg in segments:
        parts = seg.split()
        if not parts:
            return False
        head = parts[0].lower()
        if head in _SAFE_READONLY_VERBS:
            if _verb_args_readonly(head, parts[1:]):
                continue
            return False
        if head == "git" and len(parts) >= 2 and parts[1].lower() in _SAFE_GIT_SUBCMDS:
            if _git_args_readonly(parts[1].lower(), parts[2:]):
                continue
            return False
        return False
    return True


def is_command_destructive(cmd: str) -> bool:
    """Return True whenever a shell subtask is destructive OR outside the read-only diagnostic allowlist."""
    low = (cmd or "").lower()
    if any(re.search(pat, low) for pat in DANGEROUS_PATTERNS):
        return True
    return not _is_readonly_diagnostic_command(cmd)


_POWER_ACTION_RE = re.compile(r"关机|重启电脑|注销|休眠|睡眠|shut\s*down|power\s*off|reboot", re.I)

# General class-level financial / wallet / money / payment / purchase / transfer semantics (zero app hardcoding).
_FINANCIAL_ACTION_RE = re.compile(
    r"支付|付款|去付款|立即付款|确认付款|确认支付|扫码支付|刷卡|转账|汇款|充值|立即充值|提现|打赏|发红包|"
    r"买单|下单|立即下单|提交订单|确认订单|结算|去结算|立即购买|确认购买|开通会员|续费|自动续费|扣款|"
    r"钱包|银行卡|信用卡|借记卡|收款码|付款码|余额支付|零钱|"
    r"\b(?:pay(?:\s+now)?|payment|checkout|check\s+out|place\s+order|confirm\s+(?:order|pay(?:ment)?|purchase|transfer)|"
    r"transfer(?:\s+money)?|send\s+money|wire\s+transfer|purchase|buy\s+now|withdraw(?:al)?|deposit|"
    r"recharge|top[\s-]*up|wallet|billing|credit\s*card|debit\s*card|bank\s+transfer|subscribe|renew|donate|tip\s+now)\b",
    re.I,
)
_FINANCIAL_BENIGN_DISMISS_RE = re.compile(
    r"关闭|关掉|取消|叉掉|返回|退出|最小化|忽略|跳过|不买|不付|不充|不要充|不续|"
    r"\b(?:close|dismiss|cancel|back|exit|minimize|skip|ignore|decline|no\s+thanks)\b",
    re.I,
)
_FINANCIAL_READONLY_ACTS = frozenset({"wait", "scroll", "hover", "annotate", "draw", "callout", "recall_memory"})
_FINANCIAL_SUBMIT_HOTKEYS: set[frozenset[str]] = {
    frozenset({"enter"}),
    frozenset({"ctrl", "enter"}),
    frozenset({"cmd", "enter"}),
}
_EXPLICIT_CLOSE_ALL_RE = re.compile(
    r"(?:关闭|关掉|全关|清空).{0,6}(?:所有|全部|全部的|所有的)(?:窗口|应用|程序|软件|东西)|"
    r"(?:所有|全部)(?:窗口|应用|程序|软件).{0,4}(?:关闭|关掉|全关)|"
    r"\bclose\s+all\s+(?:windows?|apps?)\b",
    re.I,
)
_MODAL_CLOSE_RE = re.compile(
    r"(?:关闭|关掉|点掉|叉掉|关了).{0,10}(?:登录框|登陆框|弹窗|弹框|对话框|广告框|提示框|二维码|扫码框|遮罩|浮窗|框框)|"
    r"(?:登录框|登陆框|弹窗|弹框|广告框).{0,6}(?:关闭|关掉|点掉|叉掉|关了)|"
    r"\bclose\s+(?:the\s+)?(?:login|sign[\s-]?in|popup|modal|dialog)\b",
    re.I,
)
_WHOLE_WINDOW_CLOSE_RE = re.compile(r"整个浏览器|关闭浏览器|关掉浏览器|关闭窗口|退出浏览器|close\s+(?:the\s+)?browser", re.I)


def sanitize_close_actions(actions: list[dict], user_text: str) -> tuple[list[dict], str]:
    """Enforce two real-user close safety invariants without breaking valid window actions:

    1. `window_op(op="close_all")` is ONLY allowed when the user explicitly requests closing ALL windows.
       Otherwise downgrade to single-window `op="close"` so "关闭WPS" never nukes other apps.
    2. When the user asks to close an in-page modal/login box (`关闭登录框` / `关闭弹窗`) without asking
       to close the browser itself, block browser-killing actions (`Alt+F4`, `window_op(close)`, or clicking
       the top-right OS window close `X` at x>=955, y<=38) and return a re-observe correction hint.
    """
    txt = (user_text or "").strip()
    allow_close_all = bool(_EXPLICIT_CLOSE_ALL_RE.search(txt))
    wants_modal_close = bool(_MODAL_CLOSE_RE.search(txt)) and not bool(_WHOLE_WINDOW_CLOSE_RE.search(txt))
    out: list[dict] = []
    notes: list[str] = []

    for raw_a in actions:
        a = dict(raw_a)
        act = str(a.get("act", "")).strip().lower()
        if act == "window_op":
            op = str(a.get("op", "")).strip().lower()
            if op == "close_all" and not allow_close_all:
                a["op"] = "close"
                if "所有" in str(a.get("label", "")) or "全部" in str(a.get("label", "")):
                    a["label"] = "关闭当前窗口"
                op = "close"
                notes.append("CLOSE_ALL_GUARD: 用户未要求关闭全部窗口，已自动降级为仅关闭当前目标窗口。")
            if wants_modal_close and op in ("close", "close_all"):
                notes.append(
                    "MODAL_CLOSE_GUARD: 用户要关闭的是网页内部登录框/弹窗而非整个浏览器，已拦截窗口级关闭；请点击弹窗自身的内部×按钮或按 Esc！"
                )
                continue
        elif wants_modal_close and act == "hotkey":
            ks = frozenset(str(k).strip().lower() for k in (a.get("keys") or []) if str(k).strip())
            if {"alt", "f4"} <= ks or {"ctrl", "w"} <= ks:
                notes.append(
                    "MODAL_CLOSE_GUARD: 用户要关闭的是网页内部登录框/弹窗，已拦截 Alt+F4 / Ctrl+W；请点击弹窗自身内部×按钮或按 Esc！"
                )
                continue
        elif wants_modal_close and act in ("click", "double_click"):
            xv = a.get("x")
            yv = a.get("y")
            if isinstance(xv, (int, float)) and isinstance(yv, (int, float)) and xv >= 955 and yv <= 38:
                notes.append(
                    f"MODAL_CLOSE_GUARD: 坐标({int(xv)},{int(yv)})位于浏览器顶栏右上角窗口关闭键，已拦截以防误关整个浏览器！请定位网页中间弹窗自身的×按钮或按 Esc！"
                )
                continue
        out.append(a)

    return out, " ".join(notes)


_CLICK_TEXT_PREFIX_RE = re.compile(r"^(?:点击|点一下|单击|双击|按一下|选择)")
_CLICK_TEXT_SUFFIX_RE = re.compile(r"(?:按钮|按键|图标|链接|选项卡|菜单项)$")


def sanitize_click_text_actions(actions: list[dict]) -> list[dict]:
    """Normalize malformed VLM `click_text` actions so OCR hits real visible UI labels:
    1. Convert `click_text` on a single digit (`"1"`..`"9"`) for game skills into `hotkey`.
    2. Strip redundant action phrasing (`点击开始游戏按钮` -> `开始游戏`).
    """
    out: list[dict] = []
    for raw_a in actions:
        a = dict(raw_a)
        if str(a.get("act", "")).strip().lower() == "click_text":
            txt = str(a.get("text") or "").strip()
            lbl = str(a.get("label") or "").strip()
            if len(txt) == 1 and txt.isdigit() and any(k in lbl for k in ("技能", "快捷", "按", "键")):
                out.append({"act": "hotkey", "keys": [txt], "label": lbl or f"按{txt}键"})
                continue
            if len(txt) >= 5:
                cleaned = _CLICK_TEXT_PREFIX_RE.sub("", txt).strip()
                cleaned = _CLICK_TEXT_SUFFIX_RE.sub("", cleaned).strip()
                if len(cleaned) >= 2 and cleaned != txt:
                    a["text"] = cleaned
        out.append(a)
    return out


def contains_financial_action(
    actions: list[dict],
    user_text: str = "",
    win_ctx: dict | None = None,
) -> tuple[bool, str]:
    """Detect any money/wallet/payment/transfer/purchase action requiring explicit secondary user confirmation.

    Returns `(True, reason_tag)` when the batch would execute a financial/wallet action (opening a wallet/payment
    flow, clicking a pay/transfer/checkout/buy/recharge/withdraw button, typing into a payment/amount field,
    or submitting a payment form). Benign dismissals (e.g. closing an unsolicited recharge popup) and pure
    read-only/navigation steps (`scroll`/`hover`/`wait`) are NEVER falsely blocked.
    """
    if not actions:
        return False, ""
    fg_title = str((win_ctx or {}).get("foreground_title") or "")
    fg_app = str((win_ctx or {}).get("foreground_app") or "")
    fg_is_financial = bool(_FINANCIAL_ACTION_RE.search(f"{fg_title} {fg_app}"))
    user_is_financial = bool(_FINANCIAL_ACTION_RE.search(user_text or "")) and not bool(
        _FINANCIAL_BENIGN_DISMISS_RE.search(user_text or "")
    )

    for action in actions:
        act = str(action.get("act", "")).strip().lower()
        if act in _FINANCIAL_READONLY_ACTS:
            continue
        lbl = str(action.get("label") or "")
        txt = str(action.get("text") or "")
        app = str(action.get("app") or "")
        url = str(action.get("url") or "")
        combined = f"{lbl} {txt} {app} {url}".strip()

        # Closing / dismissing / backing out of a recharge/payment modal is ALWAYS safe — never gate!
        if _FINANCIAL_BENIGN_DISMISS_RE.search(lbl) or (
            act == "window_op" and str(action.get("op", "")).strip().lower() in ("close", "minimize", "quit")
        ) or (
            act == "browser_op" and str(action.get("op", "")).strip().lower() in ("back", "close_tab")
        ) or (
            act == "phone_op" and str(action.get("op", "")).strip().lower() in ("back", "home")
        ):
            continue

        # 1. Explicit financial/wallet label, target text, app, or payment URL
        if _FINANCIAL_ACTION_RE.search(combined):
            return True, "financial"

        # 2. Mutating submit/click/type inside an already-open financial/wallet screen when user goal involves money
        if fg_is_financial and user_is_financial:
            if act in ("click", "double_click", "click_text", "type", "open_app"):
                return True, "financial"
            if act == "hotkey":
                ks = frozenset(str(k).strip().lower() for k in (action.get("keys") or []) if str(k).strip())
                if ks in _FINANCIAL_SUBMIT_HOTKEYS:
                    return True, "financial"
    return False, ""


def _quoted(value: object, limit: int = 400) -> str:
    text = str(value)
    if len(text) > limit:  # Keep the tail too: the dangerous part of a long command is often at the end.
        text = f"{text[:limit - 100]} …[{len(text) - limit} more chars]… {text[-100:]}"
    return json.dumps(text, ensure_ascii=False)  # Newlines and control characters stay visible.


def describe_action(action: dict, win_ctx: dict | None = None) -> str:
    """One action as the user should see it before approving: verb, target or payload, then the model's label."""
    act = str(action.get("act", "")).strip().lower()
    op = str(action.get("op") or "").strip()
    parts = [f"[{act} {op}]" if op else f"[{act}]"]
    keys = action.get("keys") or ([action["key"]] if action.get("key") else [])
    if keys:
        parts.append("+".join(map(str, keys)))
    for field in ("app", "title", "value", "cmd", "url", "query", "text"):
        if action.get(field) not in (None, ""):
            parts.append(_quoted(action[field]))
    if action.get("target_id") is not None:  # The observed control name, independent of the model's label.
        name = next((c.get("n") for c in (win_ctx or {}).get("uia") or []
                     if str(c.get("id")) == str(action["target_id"])), "")
        if name:
            parts.append(f"control {_quoted(name, 120)}")
    if action.get("x") is not None and action.get("y") is not None:
        parts.append(f"@({action['x']},{action['y']})")
    if act == "type" and action.get("press_enter"):
        parts.append("+Enter")
    if action.get("label"):
        parts.append(f"— {_quoted(action['label'], 120)}")
    return " ".join(parts)


def contains_sensitive_command(actions: list[dict], user_text: str = "", win_ctx: dict | None = None) -> bool:
    # Check every destructive shell action, OS power/shutdown action, and financial/wallet action.
    for action in actions:
        act = str(action.get("act", "")).lower()
        if act == "bg_subtask" and is_command_destructive(str(action.get("cmd", ""))):
            return True
        if act in ("click", "click_text", "hotkey", "window_op"):
            lbl = f"{action.get('label', '')} {action.get('text', '')}"
            if _POWER_ACTION_RE.search(lbl):
                return True
    fin_hit, _ = contains_financial_action(actions, user_text=user_text, win_ctx=win_ctx)
    return fin_hit


def voice_decision(text: str) -> bool | None:
    """Only an explicit, standalone affirmative can authorize a pending batch."""
    reply = text.casefold().strip(" \t\r\n。！.!，,")
    if reply in {
        "确认", "确认执行", "确认继续", "确认支付", "确认付款", "批准", "同意", "执行", "继续", "继续执行",
        "可以", "行", "好", "好的", "ok", "okay", "yes", "yeah", "confirm", "confirmed", "approve",
        "allow", "proceed", "continue", "go ahead", "do it",
    }:
        return True
    # A separate rejection can follow criticism. Never strip a prefix to grant approval.
    if feedback_signal(reply) == "mixed":
        reply = re.split(r"[，,。；;！!]", reply)[-1].strip()
    if is_stop_intent(reply) or reply in {
        "no", "nope", "cancel", "deny", "reject", "abort", "stop", "don't", "do not",
        "拒绝", "不要", "不行", "不同意", "不可以", "别执行", "不执行", "不要执行", "不用了", "取消", "算了",
    }:
        return False
    return None


def voice_takeover_decision(text: str) -> bool | None:
    """Voice resume/cancel detector during a GLM-Phone manual `take_over` checkpoint."""
    reply = text.casefold().strip(" \t\r\n。！.!，,")
    if reply in {
        "好了", "弄好了", "完成了", "完成", "继续", "继续吧", "继续执行", "可以了", "搞定了", "行了",
        "登录好了", "输好了", "验证好了", "付好了",
        "done", "resume", "continue", "ready", "ok", "finished",
    }:
        return True
    if is_stop_intent(reply) or reply in {"取消", "算了", "不用了", "cancel", "abort", "no"}:
        return False
    return None
