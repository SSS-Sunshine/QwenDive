"""Approval rules shared by fast and multi-step gateway plans."""
import re

from client.stop_intent import is_stop_intent
from client.feedback import feedback_signal


DANGEROUS_PATTERNS = (
    r"\bremove-item\b", r"\brm\b", r"\bdel\b", r"\berase\b", r"\brmdir\b", r"\bformat-volume\b", r"\bformat\s+[a-z]:",
    r"\bshutdown\b", r"\brestart-computer\b", r"\bstop-process\b", r"\btaskkill\b",
    r"\breg\s+delete\b", r"\bnet\s+user\b", r"\bset-executionpolicy\b", r"\bcurl\b.*\|",
    r"\biwr\b.*\|", r"\binvoke-expression\b", r"\biex\b",
    r"\bsudo\b", r"\bpkill\b", r"\bkillall\b", r"\bmkfs\b", r"\bdd\s+if=",
    r"\breboot\b", r"\bpoweroff\b", r"\bsystemctl\s+(?:stop|disable|kill|poweroff|reboot)\b",
)


def is_command_destructive(cmd: str) -> bool:
    low = cmd.lower()
    return any(re.search(pat, low) for pat in DANGEROUS_PATTERNS)


def contains_sensitive_command(actions: list[dict]) -> bool:
    # Check every shell action, including those mixed with clicks or keystrokes.
    return any(
        str(action.get("act", "")).lower() == "bg_subtask"
        and is_command_destructive(str(action.get("cmd", "")))
        for action in actions
    )


def voice_decision(text: str) -> bool | None:
    """Only an explicit, standalone affirmative can authorize a pending batch."""
    reply = text.casefold().strip(" \t\r\n。！.!，,")
    if reply in {"确认", "确认执行", "批准", "同意", "执行", "可以", "行", "好", "好的", "ok", "yes"}:
        return True
    # A separate rejection can follow criticism. Never strip a prefix to grant approval.
    if feedback_signal(reply) == "mixed":
        reply = re.split(r"[，,。；;！!]", reply)[-1].strip()
    if is_stop_intent(reply) or reply in {
        "no", "拒绝", "不要", "不行", "不同意", "不可以", "别执行", "不执行", "不要执行", "不用了",
    }:
        return False
    return None
