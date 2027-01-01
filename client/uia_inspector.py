"""UI Automation targets for the foreground window on the primary Windows display.

Only the worker touches COM. Its queries are read-only, so a provider that returns
after the caller's deadline can never generate desktop input.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import queue
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

if sys.platform == "win32" and hasattr(ctypes, "WinDLL"):
    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = wt.HWND
    user32.WindowFromPoint.argtypes = [wt.POINT]
    user32.WindowFromPoint.restype = wt.HWND
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
else:
    user32 = None

CTYPE_SHORT = {
    50000: "Btn", 50002: "Chk", 50003: "Combo", 50004: "Input", 50005: "Link",
    50007: "Item", 50011: "Menu", 50013: "Radio", 50019: "Tab",
    50024: "TreeItem", 50031: "SplitBtn",
}
_DIALOG_PRIORITY_BTN_RE = re.compile(
    r"保存|save|确定|ok|打开|open|取消|cancel|新建|新标签|new\s*tab|关闭|close|提交|submit|confirm|是|yes|否|no",
    re.I,
)
_SIDEBAR_PRIORITY_TREE_RE = re.compile(
    r"桌面|desktop|文档|documents|下载|downloads|此电脑|this\s*pc|图片|pictures",
    re.I,
)
_ACCEL_RE = re.compile(r"\s*\(&?[a-z0-9]\)\s*", re.I)
_STALE = "控件缓存已过期，将回退到坐标点击"
_MAX_AGE_S = 30.0


def normalize_control_text(text: str) -> str:
    """Strip Win32 accelerator mnemonics like '(S)', '(&S)', '&', and trailing colons for reliable UIA text matching."""
    s = _ACCEL_RE.sub("", text or "")
    s = s.replace("&", "").rstrip(":：").strip().lower()
    return " ".join(s.split())


def match_uia_by_text(
    uia_controls: list[dict[str, Any]],
    query: str,
    *,
    hint_xy: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Match foreground UIA controls against visible button/dialog text.

    Prioritizes exact accelerator-stripped hits; when multiple controls share the same text
    (e.g. a foreground modal '登录' vs a dimmed page-header '登录'), ranks closest to the
    model's normalized `hint_xy` (0..1000) first so clicks never jump to the wrong layer.
    """
    q_raw = " ".join((query or "").strip().lower().split())
    q_norm = normalize_control_text(query)
    if not q_norm and not q_raw:
        return []

    interactive_rank = {
        "Btn": 0, "SplitBtn": 0, "TreeItem": 1, "Tab": 1, "Menu": 1,
        "Link": 2, "Input": 2, "Combo": 2, "Chk": 3, "Radio": 3, "Item": 4,
    }

    exact_raw: list[dict[str, Any]] = []
    exact_norm: list[dict[str, Any]] = []
    prefix_norm: list[dict[str, Any]] = []
    substr_norm: list[dict[str, Any]] = []

    for c in uia_controls or []:
        name = str(c.get("n") or "")
        if not name:
            continue
        n_raw = " ".join(name.strip().lower().split())
        n_norm = normalize_control_text(name)
        if q_raw and n_raw == q_raw:
            exact_raw.append(c)
        elif q_norm and n_norm == q_norm:
            exact_norm.append(c)
        elif q_norm and (n_norm.startswith(q_norm) or (len(n_norm) >= 2 and q_norm.startswith(n_norm))):
            prefix_norm.append(c)
        elif (q_norm and q_norm in n_norm) or (q_raw and q_raw in n_raw):
            substr_norm.append(c)

    def _dist_to_hint(c: dict[str, Any]) -> int:
        if hint_xy is None:
            return 0
        try:
            cx, cy = int(c.get("x", 500)), int(c.get("y", 500))
            return abs(cx - int(hint_xy[0])) + abs(cy - int(hint_xy[1]))
        except (TypeError, ValueError):
            return 2000

    def _sort_bucket(bucket: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if hint_xy is not None and len(bucket) > 1:
            return sorted(
                bucket,
                key=lambda c: (_dist_to_hint(c), interactive_rank.get(str(c.get("t") or ""), 9), len(str(c.get("n") or ""))),
            )
        return sorted(bucket, key=lambda c: (interactive_rank.get(str(c.get("t") or ""), 9), len(str(c.get("n") or ""))))

    for bucket in (exact_raw, exact_norm, prefix_norm, substr_norm):
        if bucket:
            return _sort_bucket(bucket)
    return []


def _scan_priority(c: "_Target") -> tuple[int, int]:
    """Keep dialog inputs, primary buttons (e.g. 保存(S)), and sidebar locations (桌面) ahead of long file lists."""
    if c.kind in ("Input", "Combo"):
        return (0, 0)
    if c.kind in ("Btn", "SplitBtn", "Tab") and _DIALOG_PRIORITY_BTN_RE.search(c.name):
        return (1, 0)
    if c.kind == "TreeItem" and _SIDEBAR_PRIORITY_TREE_RE.search(c.name):
        return (1, 1)
    if c.kind in ("Btn", "SplitBtn", "Tab", "Menu", "Link"):
        return (2, 0)
    return (3, 0)


@dataclass(frozen=True)
class _Target:
    uid: str
    hwnd: int
    kind: str
    name: str
    point: tuple[int, int]
    rect: tuple[int, int, int, int]
    automation_id: str
    document: bool | None

    def public(self, sw: int, sh: int) -> dict[str, Any]:
        x, y = self.point
        l, t, r, b = self.rect
        x1 = max(0, min(1000, round(l * 1000 / sw)))
        y1 = max(0, min(1000, round(t * 1000 / sh)))
        x2 = max(x1 + 1, min(1000, round(r * 1000 / sw)))
        y2 = max(y1 + 1, min(1000, round(b * 1000 / sh)))
        row = {"id": self.uid, "t": self.kind, "n": self.name,
               "aid": self.automation_id,
               "x": round(x * 1000 / sw), "y": round(y * 1000 / sh),
               "bbox": [x1, y1, x2, y2]}
        if self.document is not None:
            row["doc"] = self.document
        return row


def _target(el: Any, hwnd: int, sw: int, sh: int, documents: Any) -> _Target | None:
    if el.CachedIsOffscreen or not el.CachedIsEnabled or el.CachedIsPassword:
        return None
    cid = int(el.CachedControlType)
    name = " ".join((el.CachedName or "").split())
    if cid not in CTYPE_SHORT or (not name and cid != 50004):
        return None
    rc = el.CachedBoundingRectangle
    rect = left, top, right, bottom = (rc.left, rc.top, rc.right, rc.bottom)
    if right - left < 8 or bottom - top < 8:
        return None
    point = ((left + right) // 2, (top + bottom) // 2)
    if not (0 <= point[0] < sw and 0 <= point[1] < sh):
        return None
    runtime_id = tuple(el.GetRuntimeId())
    if not runtime_id:
        return None
    doc = None
    if cid in (50003, 50004):
        try:
            doc = bool(documents.GetParentElement(el))
        except Exception:
            pass  # Unknown ancestry must not be reported as a page input.
    aid = el.CachedAutomationId or ""
    safe_aid = aid if re.fullmatch(r"[\w.:-]{1,48}", aid) else ""
    # A row number can silently change meaning after reordering. Bind the ID to
    # identity, semantics and geometry so a recycled or moved row fails closed.
    key = (hwnd, el.CachedProcessId, runtime_id, cid, aid, name, rect, doc)
    uid = "u" + hashlib.blake2s(repr(key).encode("utf-8"), digest_size=6).hexdigest()
    return _Target(uid, hwnd, CTYPE_SHORT[cid], (name or "Input")[:40], point, rect, safe_aid, doc)


class _Inspector:
    """Cache one visible set, then hit-test a single point just before input."""

    def __init__(self) -> None:
        from comtypes import client

        core = client.GetModule("UIAutomationCore.dll")
        self.uia = client.CreateObject(core.CUIAutomation, interface=core.IUIAutomation)
        self.cache = self.uia.CreateCacheRequest()
        self.documents = self.uia.CreateTreeWalker(self.uia.CreatePropertyCondition(
            core.UIA_ControlTypePropertyId, core.UIA_DocumentControlTypeId,
        ))
        for prop in ("BoundingRectangle", "ProcessId", "ControlType", "Name",
                     "IsEnabled", "IsPassword", "IsOffscreen", "AutomationId"):
            self.cache.AddProperty(getattr(core, f"UIA_{prop}PropertyId"))
        conds = [self.uia.CreatePropertyCondition(core.UIA_ControlTypePropertyId, cid)
                 for cid in CTYPE_SHORT]
        self.condition = conds[0]
        for cond in conds[1:]:
            self.condition = self.uia.CreateOrCondition(self.condition, cond)
        self.visible: dict[str, _Target] = {}
        self.scanned_at = 0.0

    def scan(self, hwnd: int, limit: int, budget_ms: float) -> list[dict[str, Any]]:
        self.visible.clear()
        if not hwnd or user32.GetForegroundWindow() != hwnd:
            return []
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self.scanned_at = time.monotonic()
        root = self.uia.ElementFromHandle(hwnd)
        # TreeScope_Descendants. Fetch properties in one provider round trip.
        arr = root.FindAllBuildCache(4, self.condition, self.cache)
        deadline = time.monotonic() + budget_ms / 1000.0
        ambiguous: set[str] = set()
        for i in range(min(450, arr.Length)):
            if time.monotonic() >= deadline:
                break
            try:
                el = arr.GetElement(i)
                # Long folder lists or tab strips can crowd bottom dialog buttons (e.g. 保存(S)),
                # filename inputs, and sidebar TreeItems (e.g. 桌面) out of the prompt. Keep scanning them.
                if len(self.visible) >= limit and el.CachedControlType not in (50000, 50003, 50004, 50024, 50031):
                    continue
                control = _target(el, hwnd, sw, sh, self.documents)
            except Exception:  # A provider may remove a row mid-scan.
                continue
            if control:
                if control.uid in self.visible:
                    ambiguous.add(control.uid)
                self.visible[control.uid] = control
        for uid in ambiguous:
            del self.visible[uid]
        if len(self.visible) > limit:
            ordered = sorted(self.visible.values(), key=_scan_priority)
            self.visible = {c.uid: c for c in ordered[:limit]}
        if user32.GetForegroundWindow() != hwnd:
            self.visible.clear()
        return [c.public(sw, sh) for c in self.visible.values()]

    def resolve(self, uid: str, *, focused: bool = False) -> _Target | None:
        target = self.visible.get(uid)
        if not target or time.monotonic() - self.scanned_at > _MAX_AGE_S:
            return None
        if focused:
            if user32.GetForegroundWindow() != target.hwnd:
                return None
            if target.kind not in ("Input", "Combo"):
                return None
            el = self.uia.GetFocusedElementBuildCache(self.cache)
            if el and _target(el, target.hwnd, user32.GetSystemMetrics(0),
                              user32.GetSystemMetrics(1), self.documents) == target:
                return target
            return None
        # Do not reject dynamic web controls (rolling placeholders, CSS hover shifts,
        # nested DOM children, or transparent overlays) when clicking a cached UIA center.
        return target


class _PersistentUIAWorker:
    def __init__(self) -> None:
        self._requests: queue.Queue = queue.Queue(maxsize=4)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _run(self) -> None:
        try:
            import comtypes

            comtypes.CoInitialize()
            inspector = _Inspector()
        except Exception:
            inspector = None
        while True:
            op, reply = self._requests.get()
            try:
                result = op(inspector) if inspector else None
            except Exception:
                result = None
            reply.put(result)

    def query(self, op: Callable[[_Inspector], Any], timeout: float = 0.6) -> Any:
        if user32 is None:
            return None
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
        reply: queue.Queue = queue.Queue(maxsize=1)
        try:
            self._requests.put_nowait((op, reply))
            return reply.get(timeout=timeout)
        except (queue.Full, queue.Empty):
            return None


_UIA_WORKER = _PersistentUIAWorker() if sys.platform == "win32" else None


_ATSPI_SKIP_APPS = {
    "gnome-shell", "gsd-keyboard", "gsd-wacom", "gsd-media-keys", "gsd-color",
    "gsd-power", "gsd-xsettings", "ibus-x11", "ibus-extension-gtk3",
    "evolution-alarm-notify", "xdg-desktop-portal-gtk", "mutter-x11-frames",
    "rustdesk", "qwendive_app.py", "python3", "python",
}


def _extract_linux_atspi(max_elements: int = 28, max_depth: int = 18, time_budget_ms: float = 220.0) -> list[dict[str, Any]]:
    """Extract visible interactive controls of the active Linux X11 window via AT-SPI2.

    Skips slow desktop-shell/remote-desktop daemons (`gnome-shell`, `gsd-*`, `rustdesk`)
    whose DBus queries can otherwise exhaust the time budget before reaching the active app.
    """
    if os.environ.get("QWENDIVE_DISABLE_ATSPI", "0") == "1" or os.environ.get("QWENDIVE_XEPHYR_MODE", "0") == "1":
        return []
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        if __package__:
            from .linux_x11 import get_screen_size
        else:
            from linux_x11 import get_screen_size
    except Exception:
        return []

    sw, sh = get_screen_size()
    sw, sh = max(1, sw), max(1, sh)
    role_map = {
        Atspi.Role.PUSH_BUTTON: "Btn",
        Atspi.Role.TOGGLE_BUTTON: "Btn",
        Atspi.Role.CHECK_BOX: "Chk",
        Atspi.Role.COMBO_BOX: "Combo",
        Atspi.Role.TEXT: "Input",
        Atspi.Role.ENTRY: "Input",
        Atspi.Role.LINK: "Link",
        Atspi.Role.LIST_ITEM: "Item",
        Atspi.Role.MENU_ITEM: "Menu",
        Atspi.Role.RADIO_BUTTON: "Radio",
        Atspi.Role.PAGE_TAB: "Tab",
    }
    tree_item_role = getattr(Atspi.Role, "TREE_ITEM", None)
    if tree_item_role is not None:
        role_map[tree_item_role] = "TreeItem"

    deadline = time.perf_counter() + time_budget_ms / 1000.0
    results: list[dict[str, Any]] = []
    seen_xy: set[tuple[int, int]] = set()
    try:
        desktop = Atspi.get_desktop(0)
        if desktop is None:
            return []
        active_win = None
        fallback_win = None
        n_apps = desktop.get_child_count()
        for ai in range(min(n_apps, 50)):
            if time.perf_counter() > deadline:
                break
            app = desktop.get_child_at_index(ai)
            if app is None:
                continue
            aname = (app.get_name() or "").strip()
            if not aname or aname in _ATSPI_SKIP_APPS or "qwendive" in aname.lower():
                continue
            for wi in range(min(app.get_child_count(), 12)):
                win = app.get_child_at_index(wi)
                if win is None:
                    continue
                wname = (win.get_name() or "").strip()
                if "QwenDive" in wname:
                    continue
                st = win.get_state_set()
                if st is not None and st.contains(Atspi.StateType.ACTIVE):
                    active_win = win
                    break
                if fallback_win is None and st is not None and st.contains(Atspi.StateType.SHOWING):
                    fallback_win = win
            if active_win is not None:
                break
        target_win = active_win or fallback_win
        if target_win is None:
            return []

        stack: list[tuple[Any, int]] = [(target_win, 0)]
        visited = 0
        while stack and len(results) < max_elements and visited < 1200 and time.perf_counter() <= deadline:
            node, depth = stack.pop()
            visited += 1
            try:
                role = node.get_role()
                st = node.get_state_set()
                visible = st is not None and st.contains(Atspi.StateType.VISIBLE) and st.contains(Atspi.StateType.SHOWING)
                if visible and role in role_map:
                    comp = node.get_component_iface()
                    if comp is not None:
                        ext = comp.get_extents(Atspi.CoordType.SCREEN)
                        if 8 <= ext.width <= sw and 8 <= ext.height <= 260 and -20 <= ext.x <= sw + 20 and -20 <= ext.y <= sh + 20:
                            name = (node.get_name() or "").strip()
                            short_t = role_map[role]
                            if name or short_t == "Input":
                                cx = max(0, min(1000, int((ext.x + ext.width / 2.0) / sw * 1000.0)))
                                cy = max(0, min(1000, int((ext.y + ext.height / 2.0) / sh * 1000.0)))
                                x1 = max(0, min(1000, int(ext.x / sw * 1000.0)))
                                y1 = max(0, min(1000, int(ext.y / sh * 1000.0)))
                                x2 = max(x1 + 1, min(1000, int((ext.x + ext.width) / sw * 1000.0)))
                                y2 = max(y1 + 1, min(1000, int((ext.y + ext.height) / sh * 1000.0)))
                                key = (cx // 10, cy // 10)
                                if key not in seen_xy:
                                    seen_xy.add(key)
                                    results.append(
                                        {
                                            "id": len(results) + 1,
                                            "t": short_t,
                                            "n": (name or "Input")[:28],
                                            "x": cx,
                                            "y": cy,
                                            "bbox": [x1, y1, x2, y2],
                                        }
                                    )
                if depth < max_depth:
                    cnt = min(node.get_child_count(), 64)
                    for ci in range(cnt - 1, -1, -1):
                        ch = node.get_child_at_index(ci)
                        if ch is not None:
                            stack.append((ch, depth + 1))
            except Exception:
                continue
    except Exception:
        return results
    return results


def extract_foreground_uia(
    max_elements: int = 60,
    max_depth: int = 16,
    time_budget_ms: float = 150.0,
    *,
    expected_hwnd: int | None = None,
) -> list[dict[str, Any]]:
    """Return labeled controls with stable IDs and normalized preview coordinates."""
    if user32 is not None and _UIA_WORKER is not None:
        hwnd = expected_hwnd if expected_hwnd is not None else user32.GetForegroundWindow()
        return _UIA_WORKER.query(
            lambda ui: ui.scan(hwnd, max_elements, time_budget_ms),
            timeout=time_budget_ms / 1000.0 + 0.6,
        ) or []
    if sys.platform.startswith("linux"):
        return _extract_linux_atspi(max_elements=min(max_elements, 28), max_depth=max(max_depth, 18), time_budget_ms=max(160.0, time_budget_ms))
    return []


def _check_window(control: _Target) -> None:
    hit = user32.WindowFromPoint(wt.POINT(*control.point))
    if (not hit or user32.GetAncestor(hit, 2) != control.hwnd  # GA_ROOT
            or user32.GetForegroundWindow() != control.hwnd):
        raise RuntimeError(_STALE)


def _validate_id(target_id: str) -> None:
    if not isinstance(target_id, str) or not re.fullmatch(r"u[0-9a-f]{12}", target_id):
        raise ValueError("无效的控件 ID，请重新获取前台控件")


def verify_uia_focus(target_id: str) -> None:
    """Require keyboard focus on the requested, still-visible input before typing."""
    _validate_id(target_id)
    target = _UIA_WORKER.query(lambda ui: ui.resolve(target_id, focused=True))
    if not target or user32.GetForegroundWindow() != target.hwnd:
        raise RuntimeError("无法确认输入焦点，已停止输入，请重新定位输入框")


def click_uia_target(
    target_id: str,
    move: Callable[[int, int], None],
    button: Callable[[bool], None],
    check: Callable[[], None],
) -> tuple[int, int]:
    """Click a cached UIA control center cleanly, honoring only explicit abort checks."""
    _validate_id(target_id)
    check()
    target = _UIA_WORKER.query(lambda ui: ui.resolve(target_id))
    if not target:
        raise RuntimeError(_STALE)
    check()
    move(*target.point)
    time.sleep(0.025)
    check()
    button(False)
    try:
        time.sleep(0.042)
    finally:
        button(True)
    return target.point
