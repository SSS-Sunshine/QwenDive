"""Shared desktop evidence checks. Safe to import without Windows or COM."""
from __future__ import annotations

import re
import unicodedata

_DIGITS = {
    alias: str(index)
    for index, names in enumerate(zip(
        "0123456789", "零一二三四五六七八九",
        "zero one two three four five six seven eight nine".split(),
    ))
    for alias in names
}
_KEYS = {
    key: symbol
    for symbol, aliases in (
        ("+", ("+", "加", "加号", "加法", "plus", "add", "addition")),
        ("=", ("=", "等于", "等号", "等于号", "equal", "equals")),
        ("C", ("c", "ce", "ac", "清除", "清空", "清除输入", "清除所有",
               "clear", "clearentry", "allclear", "clearall")),
    )
    for key in aliases
}


def _key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    name = unicodedata.normalize("NFKC", value).casefold()
    name = re.sub(r"[\s_]", "", name)
    name = re.sub(r"(?:按钮|按键|button|key)$", "", name)
    if name in _KEYS:
        return _KEYS[name]
    return _DIGITS.get(re.sub(r"^(?:数字|num(?:ber)?|digit)", "", name))


def has_keypad(ctx: dict) -> bool:
    """Require a foreground window and separate digit, plus, equals and clear buttons.

    Match complete labels or accessibility identifiers, never numbers embedded
    in arbitrary captions or the name of a specific application.
    """
    if not ctx.get("foreground_id") or ctx["foreground_id"] == "0":
        return False
    keys = set()
    for control in ctx.get("uia") or ():
        if not isinstance(control, dict) or control.get("t") != "Btn":
            continue
        label = _key(control.get("n"))
        identifier = _key(control.get("aid"))
        if label and identifier and label != identifier:
            continue
        if key := label or identifier:
            keys.add(key)
    return set("0123456789+=C") <= keys
