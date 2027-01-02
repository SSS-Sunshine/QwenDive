"""Multi-user invite code authentication, per-user rate/quota limiting, and session admission control.

Designed for hosting a single QwenDive gateway (e.g., on a dual-4090 server) safely for
10-32+ concurrent beta testers while remaining 100% backward compatible with single-token
self-hosted deployments:

- Master token (`QWENDIVE_TOKEN`): full owner/admin access (`role="admin"`), never rate-limited.
- Per-user invite codes (`QWENDIVE_INVITE_FILE`, JSON): hot-reloaded automatically on file
  mtime change so admins can issue or revoke tester codes without restarting the gateway.
- Constant-time token comparison (`hmac.compare_digest`), hashed token binding for session
  ownership isolation, sliding-window RPM limiting, daily quota tracking, and global +
  per-user concurrent session limits.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import math
import os
import secrets
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _parse_int_env(name: str, default: int, *, lo: int, hi: int) -> int:
    try:
        v = int(os.environ.get(name, str(default)))
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return default


def _parse_bool(value: Any, default: bool = True) -> bool:
    """Parse an invite ``enabled`` flag without ``bool("false")`` being True.

    Hand-edited JSON often carries strings; an unrecognised value fails
    closed (disabled) instead of silently re-enabling a revoked invite.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value) and math.isfinite(float(value))
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
    return False if value is not None else default


def _parse_float(value: Any, default: float) -> float | None:
    """Finite float or None; bool/NaN/Infinity must never become 0 (unlimited / never expires)."""
    if isinstance(value, bool):
        return None
    if value is None or value == "":
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _parse_int(value: Any, default: int, lo: int, hi: int) -> int:
    parsed = _parse_float(value, float(default))
    if parsed is None:
        parsed = float(default)
    return max(lo, min(hi, int(parsed)))


def token_fingerprint(token: str) -> str:
    """Short stable non-reversible hash for session ownership checks and safe logging."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:16]


def generate_invite_code(prefix: str = "qd-beta") -> str:
    clean_p = "".join(ch for ch in (prefix or "qd-beta").lower() if ch.isalnum() or ch in ("-", "_"))[:18] or "qd-beta"
    return f"{clean_p}-{secrets.token_urlsafe(12)}"


def _current_day_key(now_ts: float | None = None) -> str:
    # Use UTC+8 day boundary when local tz unavailable, or host local date cleanly.
    dt = datetime.datetime.fromtimestamp(now_ts if now_ts is not None else time.time())
    return dt.strftime("%Y-%m-%d")


@dataclass(frozen=True)
class AuthPrincipal:
    user_id: str
    label: str
    role: str  # "admin" | "beta"
    token_hash: str
    max_sessions: int
    max_lanes: int
    rpm_limit: int  # 0 = unlimited
    daily_quota: int  # 0 = unlimited
    expires_at: float = 0.0  # 0 = never


@dataclass
class AuthResult:
    ok: bool
    principal: AuthPrincipal | None = None
    reason_code: str = "ok"  # ok | invalid | revoked | expired
    message: str = ""
    ws_close_code: int = 1000


@dataclass
class _InviteRecord:
    code: str
    user_id: str
    label: str
    enabled: bool = True
    created_at: float = 0.0
    expires_at: float = 0.0
    max_sessions: int = 8
    max_lanes: int = 8
    rpm_limit: int = 30
    daily_quota: int = 300
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "user_id": self.user_id,
            "label": self.label,
            "enabled": bool(self.enabled),
            "created_at": round(float(self.created_at), 2),
            "expires_at": round(float(self.expires_at), 2),
            "max_sessions": int(self.max_sessions),
            "max_lanes": int(self.max_lanes),
            "rpm_limit": int(self.rpm_limit),
            "daily_quota": int(self.daily_quota),
            "note": str(self.note or ""),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "_InviteRecord | None":
        if not isinstance(d, dict):
            return None
        raw_code = d.get("code")
        code = raw_code.strip() if isinstance(raw_code, str) else ""
        if not code:
            return None
        # A damaged or negative expiry must deny this invite, not crash the whole file
        # load and not fall back to 0 ("never expires").
        expires_at = _parse_float(d.get("expires_at"), 0.0)
        if expires_at is None or expires_at < 0.0:
            return None
        created_at = _parse_float(d.get("created_at"), 0.0)
        uid_raw = d.get("user_id") or d.get("label")
        uid = (uid_raw.strip() if isinstance(uid_raw, str) else "")[:48] or token_fingerprint(code)
        lbl_raw = d.get("label")
        lbl = (lbl_raw.strip() if isinstance(lbl_raw, str) else "")[:48] or uid
        return cls(
            code=code,
            user_id=uid,
            label=lbl,
            enabled=_parse_bool(d["enabled"], default=False) if "enabled" in d else True,
            created_at=created_at or 0.0,
            expires_at=expires_at,
            max_sessions=_parse_int(d.get("max_sessions", 8), 8, 1, 16),
            max_lanes=_parse_int(d.get("max_lanes", 8), 8, 1, 8),
            rpm_limit=_parse_int(d.get("rpm_limit", 30), 30, 0, 600),
            daily_quota=_parse_int(d.get("daily_quota", 300), 300, 0, 100000),
            note=str(d.get("note") or "")[:120],
        )


@dataclass
class _UserRuntimeStats:
    active_sessions: set[str] = field(default_factory=set)
    rpm_window: deque[float] = field(default_factory=deque)
    day_key: str = ""
    daily_used: int = 0
    total_requests: int = 0
    last_seen_ts: float = 0.0


class AuthRateLimiter:
    """Thread-safe per-IP sliding-window brute-force limiter with bounded memory."""

    def __init__(
        self,
        *,
        max_failures: int = 12,
        window_s: float = 60.0,
        block_s: float = 120.0,
        max_tracked_ips: int = 4096,
    ) -> None:
        self._lock = threading.Lock()
        self.max_failures = max(1, int(max_failures))
        self.window_s = max(1.0, float(window_s))
        self.block_s = max(1.0, float(block_s))
        self.max_tracked_ips = max(64, int(max_tracked_ips))
        self._failures: dict[str, deque[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def _prune(self, now_ts: float) -> None:
        if len(self._failures) <= self.max_tracked_ips and len(self._blocked_until) <= self.max_tracked_ips:
            return
        for ip in list(self._blocked_until):
            if self._blocked_until[ip] <= now_ts:
                self._blocked_until.pop(ip, None)
        cutoff = now_ts - self.window_s
        for ip in list(self._failures):
            dq = self._failures[ip]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if not dq:
                self._failures.pop(ip, None)
        # Hard cap fallback if under distributed flood
        while len(self._failures) > self.max_tracked_ips:
            self._failures.pop(next(iter(self._failures)), None)
        while len(self._blocked_until) > self.max_tracked_ips:
            self._blocked_until.pop(next(iter(self._blocked_until)), None)

    def check(self, client_ip: str, *, now: float | None = None) -> tuple[bool, int]:
        """Return `(allowed, retry_after_s)`."""
        ip = (client_ip or "").strip()
        if not ip:
            return True, 0
        now_ts = time.time() if now is None else now
        with self._lock:
            until = self._blocked_until.get(ip, 0.0)
            if until > now_ts:
                return False, max(1, int(math.ceil(until - now_ts)))
            if until:
                self._blocked_until.pop(ip, None)
            return True, 0

    def record_failure(self, client_ip: str, *, now: float | None = None) -> int:
        """Record a failed auth attempt; returns block seconds if threshold tripped, else 0."""
        ip = (client_ip or "").strip()
        if not ip:
            return 0
        now_ts = time.time() if now is None else now
        with self._lock:
            self._prune(now_ts)
            dq = self._failures.setdefault(ip, deque())
            cutoff = now_ts - self.window_s
            while dq and dq[0] < cutoff:
                dq.popleft()
            dq.append(now_ts)
            if len(dq) >= self.max_failures:
                self._blocked_until[ip] = now_ts + self.block_s
                dq.clear()
                return int(math.ceil(self.block_s))
            return 0

    def record_success(self, client_ip: str) -> None:
        ip = (client_ip or "").strip()
        if not ip:
            return
        with self._lock:
            self._failures.pop(ip, None)
            self._blocked_until.pop(ip, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._blocked_until.clear()


class AccessController:
    """Thread-safe multi-user invite store, admission gate, and rate/quota manager."""

    def __init__(
        self,
        *,
        master_token: str = "",
        admin_token: str = "",
        invite_file: Path | str | None = None,
        max_concurrent_sessions: int | None = None,
        default_user_max_lanes: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.master_token = (master_token or "").strip()
        dedicated_admin = (admin_token or "").strip()
        self._dedicated_admin = bool(dedicated_admin and dedicated_admin != self.master_token)
        self.admin_token = dedicated_admin or self.master_token
        self.invite_file = Path(invite_file) if invite_file else None
        self.max_concurrent_sessions = (
            max(1, int(max_concurrent_sessions))
            if max_concurrent_sessions is not None
            else _parse_int_env("QWENDIVE_MAX_CONCURRENT_SESSIONS", 32, lo=1, hi=512)
        )
        self.default_user_max_lanes = (
            max(1, min(8, int(default_user_max_lanes)))
            if default_user_max_lanes is not None
            else _parse_int_env("QWENDIVE_USER_MAX_LANES", 8, lo=1, hi=8)
        )
        self._invites: list[_InviteRecord] = []
        self._invite_mtime: float = -1.0
        self._invite_file_seen: bool = False
        self._stats: dict[str, _UserRuntimeStats] = {}
        self._session_owner: dict[str, str] = {}  # sid -> user_id
        self._reload_if_needed(force=True)

    @property
    def multi_user_enabled(self) -> bool:
        with self._lock:
            self._reload_if_needed()
            return bool(self._invites) or (self.invite_file is not None and self.invite_file.is_file())

    def _reload_if_needed(self, *, force: bool = False) -> None:
        if self.invite_file is None:
            return
        try:
            st = self.invite_file.stat()
            mtime = st.st_mtime
        except OSError:
            if force:
                self._invites = []
                self._invite_mtime = -1.0
            return
        # An existing invite file means multi-user mode was configured, even
        # if it is empty or damaged; authenticate() must fail closed then.
        self._invite_file_seen = True
        if not force and mtime == self._invite_mtime:
            return
        try:
            raw = json.loads(self.invite_file.read_text(encoding="utf-8-sig"))
            items = raw.get("invites") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            loaded: list[_InviteRecord] = []
            for item in items:
                if isinstance(item, dict):
                    try:
                        rec = _InviteRecord.from_dict(item)
                    except Exception:
                        rec = None  # one damaged entry must not drop the rest
                    if rec is not None:
                        loaded.append(rec)
            self._invites = loaded
            self._invite_mtime = mtime
        except Exception as exc:
            print(f"[ACCESS] Failed to reload invite file {self.invite_file}: {exc}", flush=True)

    def _persist_invites(self) -> None:
        if self.invite_file is None:
            raise RuntimeError("未配置 QWENDIVE_INVITE_FILE，无法持久化体验码。")
        self.invite_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": round(time.time(), 2),
            "invites": [r.to_dict() for r in self._invites],
        }
        data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".invites.tmp.", dir=str(self.invite_file.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(data)
            if sys.platform != "win32":
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:
                    pass
            os.replace(tmp_name, self.invite_file)
            try:
                self._invite_mtime = self.invite_file.stat().st_mtime
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def verify_admin(self, token: str) -> bool:
        t = (token or "").strip()
        if not t or not self.admin_token:
            return False
        if hmac.compare_digest(t, self.admin_token):
            return True
        if not self._dedicated_admin and self.master_token and hmac.compare_digest(t, self.master_token):
            return True
        return False

    def authenticate(self, token: str, *, now: float | None = None) -> AuthResult:
        now_ts = time.time() if now is None else now
        t = (token or "").strip()
        with self._lock:
            self._reload_if_needed()
            # Backward compatibility: if neither master_token nor invites exist, allow local dev access.
            # But an invite file that exists (even empty or damaged) means
            # multi-user mode was configured: fail closed instead of
            # handing every caller a local-dev admin principal.
            if not self.master_token and not self._invites and not self._invite_file_seen:
                p = AuthPrincipal(
                    user_id="local-dev",
                    label="本机调试",
                    role="admin",
                    token_hash=token_fingerprint("local-dev"),
                    max_sessions=self.max_concurrent_sessions,
                    max_lanes=8,
                    rpm_limit=0,
                    daily_quota=0,
                )
                return AuthResult(ok=True, principal=p)

            if not t:
                return AuthResult(False, None, "invalid", "缺少访问密钥或体验码，请先在配置中心填写。", 4401)

            if self.master_token and hmac.compare_digest(t, self.master_token):
                p = AuthPrincipal(
                    user_id="owner",
                    label="管理员",
                    role="admin",
                    token_hash=token_fingerprint(t),
                    max_sessions=self.max_concurrent_sessions,
                    max_lanes=8,
                    rpm_limit=0,
                    daily_quota=0,
                )
                return AuthResult(ok=True, principal=p)

            matched: _InviteRecord | None = None
            for rec in self._invites:
                if hmac.compare_digest(t, rec.code):
                    matched = rec
                    break

            if matched is None:
                return AuthResult(False, None, "invalid", "体验码无效或输入有误，请核对后重试。", 4401)
            if not matched.enabled:
                return AuthResult(False, None, "revoked", f"体验码（{matched.label}）已被停用或回收。", 4403)
            if matched.expires_at > 0 and now_ts >= matched.expires_at:
                return AuthResult(False, None, "expired", f"体验码（{matched.label}）已过期，请联系管理员续期。", 4403)

            p = AuthPrincipal(
                user_id=matched.user_id,
                label=matched.label,
                role="beta",
                token_hash=token_fingerprint(t),
                max_sessions=matched.max_sessions,
                max_lanes=matched.max_lanes,
                rpm_limit=matched.rpm_limit,
                daily_quota=matched.daily_quota,
                expires_at=matched.expires_at,
            )
            return AuthResult(ok=True, principal=p)

    def _stats_for(self, user_id: str, now_ts: float) -> _UserRuntimeStats:
        st = self._stats.get(user_id)
        if st is None:
            st = _UserRuntimeStats(day_key=_current_day_key(now_ts))
            self._stats[user_id] = st
        today = _current_day_key(now_ts)
        if st.day_key != today:
            st.day_key = today
            st.daily_used = 0
        return st

    def try_open_session(self, principal: AuthPrincipal, sid: str) -> tuple[bool, str]:
        now_ts = time.time()
        with self._lock:
            total_active = len(self._session_owner)
            if principal.role != "admin" and total_active >= self.max_concurrent_sessions:
                return False, f"当前体验服席位已满（{total_active}/{self.max_concurrent_sessions}），请稍后再试。"
            st = self._stats_for(principal.user_id, now_ts)
            if principal.role != "admin" and len(st.active_sessions) >= principal.max_sessions:
                return False, f"账号「{principal.label}」同时连接数已达上限（{principal.max_sessions}），请先关闭其他设备的客户端。"
            st.active_sessions.add(sid)
            st.last_seen_ts = now_ts
            self._session_owner[sid] = principal.user_id
            return True, "ok"

    def close_session(self, sid: str) -> None:
        with self._lock:
            uid = self._session_owner.pop(sid, None)
            if uid and uid in self._stats:
                self._stats[uid].active_sessions.discard(sid)

    def check_and_consume_vlm_quota(self, principal: AuthPrincipal, *, now: float | None = None) -> tuple[bool, str]:
        now_ts = time.time() if now is None else now
        with self._lock:
            st = self._stats_for(principal.user_id, now_ts)
            st.last_seen_ts = now_ts
            if principal.role == "admin":
                st.daily_used += 1
                st.total_requests += 1
                return True, "ok"

            # Sliding 60-second RPM check
            cutoff = now_ts - 60.0
            while st.rpm_window and st.rpm_window[0] < cutoff:
                st.rpm_window.popleft()
            if principal.rpm_limit > 0 and len(st.rpm_window) >= principal.rpm_limit:
                return False, f"请求频率稍快（上限 {principal.rpm_limit} 次/分钟），请稍等几秒再试。"

            if principal.daily_quota > 0 and st.daily_used >= principal.daily_quota:
                return False, f"账号「{principal.label}」今日体验额度（{principal.daily_quota} 次）已用完，明日自动恢复。"

            st.rpm_window.append(now_ts)
            st.daily_used += 1
            st.total_requests += 1
            return True, "ok"

    def quota_info(self, principal: AuthPrincipal, *, now: float | None = None) -> dict[str, Any]:
        now_ts = time.time() if now is None else now
        with self._lock:
            st = self._stats_for(principal.user_id, now_ts)
            rem = max(0, principal.daily_quota - st.daily_used) if principal.daily_quota > 0 else -1
            return {
                "user_id": principal.user_id,
                "label": principal.label,
                "role": principal.role,
                "active_sessions": len(st.active_sessions),
                "max_sessions": principal.max_sessions,
                "max_lanes": principal.max_lanes,
                "rpm_limit": principal.rpm_limit,
                "daily_quota": principal.daily_quota,
                "daily_used": st.daily_used,
                "daily_remaining": rem,
                "expires_at": principal.expires_at,
                "server_active_sessions": len(self._session_owner),
                "server_max_sessions": self.max_concurrent_sessions,
            }

    def active_session_count(self) -> int:
        with self._lock:
            return len(self._session_owner)

    # ---- Admin CRUD ----
    def create_invite(
        self,
        *,
        label: str,
        user_id: str = "",
        days: float = 7.0,
        max_sessions: int = 8,
        max_lanes: int | None = None,
        rpm_limit: int = 30,
        daily_quota: int = 300,
        note: str = "",
        code: str = "",
        prefix: str = "qd-beta",
    ) -> dict[str, Any]:
        now_ts = time.time()
        lbl = (label or user_id or "tester").strip()[:48]
        uid = (user_id or re_slug(lbl) or f"u-{secrets.token_hex(3)}").strip()[:48]
        exp = (now_ts + days * 86400.0) if days and days > 0 else 0.0
        lanes = self.default_user_max_lanes if max_lanes is None else max(1, min(8, int(max_lanes)))
        rec = _InviteRecord(
            code=(code or generate_invite_code(prefix)).strip(),
            user_id=uid,
            label=lbl,
            enabled=True,
            created_at=now_ts,
            expires_at=exp,
            max_sessions=max(1, min(16, int(max_sessions))),
            max_lanes=lanes,
            rpm_limit=max(0, min(600, int(rpm_limit))),
            daily_quota=max(0, min(100000, int(daily_quota))),
            note=str(note or "")[:120],
        )
        with self._lock:
            self._reload_if_needed()
            if any(hmac.compare_digest(r.code, rec.code) for r in self._invites):
                raise ValueError("体验码已存在，请换一个或自动生成。")
            self._invites.append(rec)
            self._persist_invites()
            return rec.to_dict()

    def revoke_invite(self, target: str) -> int:
        """Disable invite(s) matching exact code or user_id/label. Returns number revoked."""
        t = (target or "").strip()
        if not t:
            return 0
        with self._lock:
            self._reload_if_needed()
            count = 0
            for rec in self._invites:
                if hmac.compare_digest(t, rec.code) or rec.user_id == t or rec.label == t:
                    if rec.enabled:
                        rec.enabled = False
                        count += 1
            if count:
                self._persist_invites()
            return count

    def update_invite(
        self,
        target: str,
        *,
        enabled: bool | None = None,
        daily_quota: int | None = None,
        rpm_limit: int | None = None,
        max_sessions: int | None = None,
        max_lanes: int | None = None,
        days: float | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        """Update an existing invite's status, quotas, rate limits, or expiry and persist with 0600 perms."""
        t = (target or "").strip()
        if not t:
            return None
        now_ts = time.time()
        with self._lock:
            self._reload_if_needed()
            matched: _InviteRecord | None = None
            for rec in self._invites:
                if hmac.compare_digest(t, rec.code) or rec.user_id == t or rec.label == t:
                    matched = rec
                    break
            if matched is None:
                return None
            if enabled is not None:
                matched.enabled = bool(enabled)
            if daily_quota is not None:
                matched.daily_quota = max(0, min(100000, int(daily_quota)))
            if rpm_limit is not None:
                matched.rpm_limit = max(0, min(600, int(rpm_limit)))
            if max_sessions is not None:
                matched.max_sessions = max(1, min(16, int(max_sessions)))
            if max_lanes is not None:
                matched.max_lanes = max(1, min(8, int(max_lanes)))
            if days is not None:
                d_val = float(days)
                matched.expires_at = (now_ts + d_val * 86400.0) if d_val > 0 else 0.0
            if note is not None:
                matched.note = str(note)[:120]
            self._persist_invites()
            row = matched.to_dict()
            row["token_hash"] = token_fingerprint(matched.code)
            return row

    def list_invites(self, *, mask_codes: bool = False) -> list[dict[str, Any]]:
        now_ts = time.time()
        cutoff_rpm = now_ts - 60.0
        with self._lock:
            self._reload_if_needed()
            out: list[dict[str, Any]] = []
            for rec in self._invites:
                st = self._stats.get(rec.user_id)
                row = rec.to_dict()
                row["token_hash"] = token_fingerprint(rec.code)
                if mask_codes and len(rec.code) > 10:
                    row["code"] = rec.code[:8] + "..." + rec.code[-4:]
                row["expired"] = bool(rec.expires_at > 0 and now_ts >= rec.expires_at)
                row["active_sessions"] = len(st.active_sessions) if st else 0
                row["daily_used"] = st.daily_used if (st and st.day_key == _current_day_key(now_ts)) else 0
                if st:
                    while st.rpm_window and st.rpm_window[0] < cutoff_rpm:
                        st.rpm_window.popleft()
                    row["rpm_used"] = len(st.rpm_window)
                else:
                    row["rpm_used"] = 0
                row["total_requests"] = st.total_requests if st else 0
                row["last_seen_ts"] = st.last_seen_ts if st else 0.0
                out.append(row)
            return out

    def status_snapshot(self) -> dict[str, Any]:
        now_ts = time.time()
        with self._lock:
            self._reload_if_needed()
            active_invites = sum(
                1 for r in self._invites if r.enabled and (r.expires_at <= 0 or now_ts < r.expires_at)
            )
            users_online = [
                {
                    "user_id": uid,
                    "active_sessions": len(st.active_sessions),
                    "daily_used": st.daily_used if st.day_key == _current_day_key(now_ts) else 0,
                    "total_requests": st.total_requests,
                    "last_seen_ts": round(st.last_seen_ts, 1),
                }
                for uid, st in self._stats.items()
                if st.active_sessions or st.total_requests > 0
            ]
            return {
                "active_sessions": len(self._session_owner),
                "max_concurrent_sessions": self.max_concurrent_sessions,
                "active_invites": active_invites,
                "total_invites": len(self._invites),
                "multi_user_enabled": self.multi_user_enabled,
                "users": users_online,
            }


def re_slug(text: str) -> str:
    out = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "-" for ch in (text or "").strip().lower())
    return out.strip("-")[:32]
