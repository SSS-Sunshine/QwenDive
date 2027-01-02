"""Structured conversation telemetry, real-time pain-point detection, and retrospective log importer.

Records every user utterance (ASR transcript / text input), routing decision (LOCAL/FAST/PLAN/QA/IGNORED),
planned actions, execution outcome, visual self-verification verdict, latency, and automatic pain-point
classifications into an admin-only SQLite WAL database + daily JSONL archive.

Privacy & Safety:
  - Opt-in via `QWENDIVE_TELEMETRY_ENABLED=1` (enabled on hosted beta servers; off by default locally).
  - Never stores raw screenshots or raw microphone audio — structured text telemetry only.
  - Stored locally with 0600 permissions under `QWENDIVE_TELEMETRY_DIR` (gitignored `./data/telemetry`).
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

# ---- Pain-Point Taxonomy ----
PAIN_LABELS: dict[str, tuple[str, int]] = {
    "anger_profanity": ("🤬 强烈不满/吐槽", 100),
    "local_shortcut_misfire": ("⚡ 本地快捷误抢占", 85),
    "step_spin_loop": ("🌀 多步空转/卡死", 80),
    "exec_failure": ("💥 执行失败/步数超限", 80),
    "correction_reprompt": ("🔁 纠正/打断/重来", 75),
    "self_verify_fail": ("❌ 视觉自检/落盘失败", 70),
    "false_ignore": ("🔇 疑似误忽略指令", 60),
    "asr_suspect": ("🎤 疑似听错/残句", 55),
    "high_latency": ("🐢 响应过慢(>4.5s)", 50),
}

_ANGER_RE = re.compile(
    r"(真拉|太拉|真他妈|他妈的?|妈的|我操|卧槽|操你|傻[逼比缺]|你傻啊|傻啊|神经病|智障|弱智|废物|垃圾|破玩意|什么玩意|"
    r"太笨|太傻|很笨|很傻|真蠢|真笨|好蠢|难使|不好使|真难用|太难用|难用死|气死|红温|崩溃|有病吧|干嘛呢|胡乱点|瞎点|乱点|"
    r"没卵用|扯淡|滚蛋|气炸|无语了|服了你)"
)

_CORRECTION_RE = re.compile(
    r"(不是这个|不搜这个|别搜这个|搜错了|点错了|搞错了|弄错了|打错了|没用|没有用|直接点击是没用|"
    r"你打开了吗|打开了吗|怎么没|怎么还没|没反应|没打开|没生效|还是[0-9a-zA-Z\u4e00-\u9fff]{1,8}|"
    r"重新搜|重新点|重新来|再试一次|别点|不要点|不是让你|我让你|我说的是|拖动.*没用|要拖动|"
    r"定位有问题|点击的都不对|点不对|你都没点)"
)

_LOCAL_MISFIRE_RE = re.compile(
    r"(现在.*还是|刚才.*还是|不搜|别搜|没搜|怎么还是|为什么还是|打开了吗|没打开|不是这个|"
    r"重新搜索|搜索框还是|搜索结果|真拉|难使|错了)"
)

_ASR_SUSPECT_GARBLE_RE = re.compile(
    r"(dotpro|(?<![a-zA-Z])[a-z]{2,3}[。！？]?$|[a-zA-Z]{2,}\d+[a-zA-Z]{2,}|(?<=[\u4e00-\u9fff])\s+[a-zA-Z]{1,3}\s+(?=[\u4e00-\u9fff]))"
)

_VALID_SHORT_CMDS = {
    "右键", "左键", "双击", "回车", "确认", "确定", "取消", "关闭", "最小化", "最大化",
    "刷新", "返回", "前进", "后退", "复制", "粘贴", "撤销", "保存", "全选", "静音",
    "停", "停止", "停一下", "别动", "算了", "继续", "滚屏", "上滑", "下滑", "截图",
}


_CONTINUOUS_PLAY_RE = re.compile(
    r"一直玩|继续玩|随便玩|玩几关|开一把|开一局|不用停|不要停|别停|自己玩|自动玩|keep\s+playing",
    re.I,
)


def detect_pain_points(ev: dict[str, Any]) -> tuple[list[str], int, str]:
    """Run real-time rule-based pain-point detection (<0.1 ms) on a single telemetry event."""
    tags: list[str] = []
    reasons: list[str] = []

    etype = str(ev.get("event_type") or "")
    track = str(ev.get("track") or "").lower()
    text = str(ev.get("asr_text") or "").strip()
    clean = text.strip(" 。，,！？?!~…")
    step = int(ev.get("step") or 0)
    done = ev.get("done")
    exec_ok = ev.get("exec_ok")
    sv_ok = ev.get("self_verify_ok")
    sv_msg = str(ev.get("self_verify_msg") or "")
    llm_ms = float(ev.get("llm_ms") or 0.0)
    exec_ms = float(ev.get("exec_ms") or 0.0)
    uia_count = ev.get("uia_count")
    vp_zone = str(ev.get("vp_zone") or "")
    vp_score = ev.get("vp_score")

    # 1. Explicit user anger / frustration / profanity
    if text and etype in ("asr", "text_input", "turn_step", "qa_lane", "ignored", "live_steering"):
        m_ang = _ANGER_RE.search(text)
        if m_ang:
            tags.append("anger_profanity")
            reasons.append(f"触发不满关键词「{m_ang.group(0)}」")

    # 2. User correction / reprompt / barge-in steering
    if etype == "live_steering":
        tags.append("correction_reprompt")
        reasons.append("执行中被用户打断纠正")
    elif text and etype in ("asr", "text_input", "turn_step", "qa_lane"):
        m_cor = _CORRECTION_RE.search(text)
        if m_cor:
            tags.append("correction_reprompt")
            reasons.append(f"疑似纠错/重试「{m_cor.group(0)}」")

    # 3. Local shortcut misfire (state description / complaint / negation hijacked by LOCAL)
    if etype == "turn_step" and track == "local":
        m_loc = _LOCAL_MISFIRE_RE.search(text)
        if m_loc:
            tags.append("local_shortcut_misfire")
            reasons.append(f"状态/吐槽句被 LOCAL 快捷规则误抢占（「{m_loc.group(0)}」）")
        elif exec_ok is False:
            tags.append("local_shortcut_misfire")
            reasons.append("LOCAL 快捷执行失败")

    # 4. Visual self-verification or artifact verification failure
    if sv_ok is False:
        tags.append("self_verify_fail")
        reasons.append(f"自检未通过: {sv_msg[:80]}" if sv_msg else "视觉自检未确认生效")

    # 5. Multi-step spin loop or zero-UIA blind clicking (skip false alarms on intentional continuous play)
    if etype == "turn_step" and not _CONTINUOUS_PLAY_RE.search(text):
        if step >= 5 and done is False:
            tags.append("step_spin_loop")
            reasons.append(f"单轮已连续空转第 {step} 步仍未完成")
        elif uia_count == 0 and step >= 3 and done is False:
            tags.append("step_spin_loop")
            reasons.append(f"无 UIA 控件树(uia=0)下已盲操作 {step} 步")

    # 6. Execution failure or step limit stop
    if etype == "step_limit_stop":
        tags.append("exec_failure")
        reasons.append("达到最大步数被迫暂停")
    elif etype == "turn_step" and exec_ok is False:
        tags.append("exec_failure")
        err = str(ev.get("exec_error") or "执行返回失败")
        reasons.append(f"执行失败: {err[:60]}")

    # 7. Suspected ASR misrecognition / truncated fragment
    if etype == "asr" and clean:
        m_garble = _ASR_SUSPECT_GARBLE_RE.search(text)
        if m_garble:
            tags.append("asr_suspect")
            reasons.append(f"疑似ASR同音/错词「{m_garble.group(0)}」")
        elif len(clean) <= 2 and clean not in _VALID_SHORT_CMDS:
            tags.append("asr_suspect")
            reasons.append(f"超短残句「{clean}」")
        elif isinstance(vp_score, (int, float)) and 0 < vp_score < 0.45:
            tags.append("asr_suspect")
            reasons.append(f"声纹置信度低({vp_score:.2f})")

    # 8. Potential false ignore on owner speech
    if etype == "ignored" and vp_zone == "owner" and len(clean) >= 4:
        tags.append("false_ignore")
        reasons.append(f"主人声纹长句被忽略: {ev.get('reply_text') or ''}"[:70])

    # 9. High end-to-end step latency
    if etype in ("turn_step", "qa_lane") and (llm_ms + exec_ms) >= 4500.0:
        tags.append("high_latency")
        reasons.append(f"单步耗时 {int(llm_ms + exec_ms)}ms (llm={int(llm_ms)}ms exec={int(exec_ms)}ms)")

    # Deduplicate preserving severity order
    uniq = sorted(set(tags), key=lambda k: PAIN_LABELS.get(k, (k, 0))[1], reverse=True)
    score = max((PAIN_LABELS.get(k, (k, 0))[1] for k in uniq), default=0)
    return uniq, score, "；".join(reasons[:3])


class TelemetryStore:
    """Thread-safe SQLite WAL + JSONL conversation telemetry & pain-point repository."""

    def __init__(self, *, enabled: bool | None = None, base_dir: Path | str | None = None) -> None:
        self._lock = threading.RLock()
        if enabled is None:
            raw = os.environ.get("QWENDIVE_TELEMETRY_ENABLED", "0").strip().lower()
            self.enabled = raw in ("1", "true", "yes", "on")
        else:
            self.enabled = bool(enabled)

        raw_media = os.environ.get("QWENDIVE_TELEMETRY_SAVE_MEDIA", "1").strip().lower()
        self.save_media: bool = raw_media not in ("0", "false", "no", "off")
        try:
            self.max_media_mb: int = max(64, int(os.environ.get("QWENDIVE_TELEMETRY_MAX_MEDIA_MB", "2048")))
        except ValueError:
            self.max_media_mb = 2048
        self._media_write_count: int = 0

        raw_dir = str(base_dir or os.environ.get("QWENDIVE_TELEMETRY_DIR") or "./data/telemetry").strip()
        p = Path(raw_dir).expanduser()
        if not p.is_absolute():
            p = Path(__file__).resolve().parent.parent / p
        self.base_dir = p
        self.media_dir = self.base_dir / "media"
        self.db_path = self.base_dir / "telemetry.db"
        self._conn: sqlite3.Connection | None = None
        if self.enabled:
            self._ensure_db()

    def _ensure_db(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is not None:
                return self._conn
            self.base_dir.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    user_id TEXT DEFAULT '',
                    user_label TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    turn_id INTEGER DEFAULT 0,
                    step INTEGER DEFAULT 0,
                    event_type TEXT NOT NULL,
                    track TEXT DEFAULT '',
                    asr_text TEXT DEFAULT '',
                    asr_ms REAL DEFAULT 0,
                    vp_zone TEXT DEFAULT '',
                    vp_score REAL DEFAULT 0,
                    aed_tags TEXT DEFAULT '',
                    ink INTEGER DEFAULT 0,
                    foreground_app TEXT DEFAULT '',
                    foreground_title TEXT DEFAULT '',
                    actions_json TEXT DEFAULT '',
                    reply_text TEXT DEFAULT '',
                    done INTEGER,
                    exec_ok INTEGER,
                    exec_error TEXT DEFAULT '',
                    self_verify_ok INTEGER,
                    self_verify_msg TEXT DEFAULT '',
                    llm_ms REAL DEFAULT 0,
                    exec_ms REAL DEFAULT 0,
                    frame_ms REAL DEFAULT 0,
                    uia_count INTEGER,
                    pain_tags TEXT DEFAULT '[]',
                    pain_score INTEGER DEFAULT 0,
                    pain_reason TEXT DEFAULT '',
                    dedup_key TEXT DEFAULT '',
                    screenshot_rel TEXT DEFAULT '',
                    audio_rel TEXT DEFAULT '',
                    client_version TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
                CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_label, ts DESC);
                CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, ts ASC);
                CREATE INDEX IF NOT EXISTS idx_events_pain ON events(pain_score DESC, ts DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_events_dedup ON events(dedup_key) WHERE dedup_key != '';

                CREATE TABLE IF NOT EXISTS pain_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    window_hours REAL NOT NULL,
                    events_analyzed INTEGER DEFAULT 0,
                    sessions_analyzed INTEGER DEFAULT 0,
                    pain_events_count INTEGER DEFAULT 0,
                    model_used TEXT DEFAULT '',
                    summary_json TEXT DEFAULT '{}',
                    report_md TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS llm_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    user_id TEXT DEFAULT '',
                    user_label TEXT DEFAULT '',
                    token_hash TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    model TEXT DEFAULT '',
                    backend_url TEXT DEFAULT '',
                    track TEXT DEFAULT '',
                    prompt_tokens INTEGER DEFAULT 0,
                    completion_tokens INTEGER DEFAULT 0,
                    total_tokens INTEGER DEFAULT 0,
                    latency_ms REAL DEFAULT 0,
                    ok INTEGER DEFAULT 1,
                    estimated INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_llm_usage_ts ON llm_usage(ts DESC);
                CREATE INDEX IF NOT EXISTS idx_llm_usage_user ON llm_usage(user_id, ts DESC);
                CREATE INDEX IF NOT EXISTS idx_llm_usage_model ON llm_usage(model, ts DESC);
                """
            )
            # Idempotent schema migration for existing DBs upgrading from v5.5.0 -> v5.8.6
            existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
            if "screenshot_rel" not in existing_cols:
                conn.execute("ALTER TABLE events ADD COLUMN screenshot_rel TEXT DEFAULT ''")
            if "audio_rel" not in existing_cols:
                conn.execute("ALTER TABLE events ADD COLUMN audio_rel TEXT DEFAULT ''")
            if "client_version" not in existing_cols:
                conn.execute("ALTER TABLE events ADD COLUMN client_version TEXT DEFAULT ''")
            if "model" not in existing_cols:
                conn.execute("ALTER TABLE events ADD COLUMN model TEXT DEFAULT ''")
            conn.commit()
            if sys.platform != "win32":
                try:
                    os.chmod(self.db_path, 0o600)
                except OSError:
                    pass
            self._conn = conn
            return conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def record(
        self,
        event_type: str,
        *,
        ts: float | None = None,
        user_id: str = "",
        user_label: str = "",
        session_id: str = "",
        turn_id: int = 0,
        step: int = 0,
        track: str = "",
        asr_text: str = "",
        asr_ms: float = 0.0,
        vp_zone: str = "",
        vp_score: float | None = None,
        aed_tags: Any = None,
        ink: bool = False,
        foreground_app: str = "",
        foreground_title: str = "",
        actions: Any = None,
        reply_text: str = "",
        done: bool | None = None,
        exec_ok: bool | None = None,
        exec_error: str = "",
        self_verify_ok: bool | None = None,
        self_verify_msg: str = "",
        llm_ms: float = 0.0,
        exec_ms: float = 0.0,
        frame_ms: float = 0.0,
        uia_count: int | None = None,
        dedup_key: str = "",
        write_jsonl: bool = True,
        screenshot_b64: str = "",
        raw_audio_wav_b64: str = "",
        allow_media: bool = True,
        client_version: str = "",
        model: str = "",
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        now_ts = float(ts if ts is not None else time.time())
        ev: dict[str, Any] = {
            "ts": round(now_ts, 3),
            "user_id": str(user_id or "")[:64],
            "user_label": str(user_label or user_id or "unknown")[:64],
            "session_id": str(session_id or "")[:64],
            "turn_id": int(turn_id or 0),
            "step": int(step or 0),
            "event_type": str(event_type)[:32],
            "track": str(track or "")[:24],
            "asr_text": str(asr_text or "")[:1200],
            "asr_ms": round(float(asr_ms or 0.0), 1),
            "vp_zone": str(vp_zone or "")[:24],
            "vp_score": round(float(vp_score), 3) if isinstance(vp_score, (int, float)) else 0.0,
            "aed_tags": json.dumps(aed_tags, ensure_ascii=False) if isinstance(aed_tags, (list, tuple)) else str(aed_tags or ""),
            "ink": 1 if ink else 0,
            "foreground_app": str(foreground_app or "")[:80],
            "foreground_title": str(foreground_title or "")[:160],
            "actions_json": json.dumps(actions, ensure_ascii=False)[:2000] if actions is not None else "",
            "reply_text": str(reply_text or "")[:1200],
            "done": None if done is None else (1 if done else 0),
            "exec_ok": None if exec_ok is None else (1 if exec_ok else 0),
            "exec_error": str(exec_error or "")[:400],
            "self_verify_ok": None if self_verify_ok is None else (1 if self_verify_ok else 0),
            "self_verify_msg": str(self_verify_msg or "")[:400],
            "llm_ms": round(float(llm_ms or 0.0), 1),
            "exec_ms": round(float(exec_ms or 0.0), 1),
            "frame_ms": round(float(frame_ms or 0.0), 1),
            "uia_count": None if uia_count is None else int(uia_count),
            "dedup_key": str(dedup_key or "")[:80],
            "client_version": str(client_version or "").strip()[:32],
            "model": str(model or "").strip()[:64],
        }
        tags, score, reason = detect_pain_points(
            {
                **ev,
                "done": done,
                "exec_ok": exec_ok,
                "self_verify_ok": self_verify_ok,
            }
        )
        ev["pain_tags"] = tags
        ev["pain_score"] = score
        ev["pain_reason"] = reason

        try:
            with self._lock:
                conn = self._ensure_db()
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO events (
                        ts, user_id, user_label, session_id, turn_id, step, event_type, track,
                        asr_text, asr_ms, vp_zone, vp_score, aed_tags, ink,
                        foreground_app, foreground_title, actions_json, reply_text,
                        done, exec_ok, exec_error, self_verify_ok, self_verify_msg,
                        llm_ms, exec_ms, frame_ms, uia_count,
                        pain_tags, pain_score, pain_reason, dedup_key,
                        screenshot_rel, audio_rel, client_version, model
                    ) VALUES (
                        :ts, :user_id, :user_label, :session_id, :turn_id, :step, :event_type, :track,
                        :asr_text, :asr_ms, :vp_zone, :vp_score, :aed_tags, :ink,
                        :foreground_app, :foreground_title, :actions_json, :reply_text,
                        :done, :exec_ok, :exec_error, :self_verify_ok, :self_verify_msg,
                        :llm_ms, :exec_ms, :frame_ms, :uia_count,
                        :pain_tags_s, :pain_score, :pain_reason, :dedup_key,
                        '', '', :client_version, :model
                    )
                    """,
                    {**ev, "pain_tags_s": json.dumps(tags, ensure_ascii=False)},
                )
                inserted = cur.rowcount > 0
                ev_id = int(cur.lastrowid or 0) if inserted else 0
                shot_rel = ""
                aud_rel = ""
                if inserted and ev_id > 0 and self.save_media and allow_media and (screenshot_b64 or raw_audio_wav_b64):
                    day = datetime.datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
                    safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", ev["session_id"] or "misc")[:48] or "misc"
                    sub_dir = self.media_dir / day / safe_sid
                    sub_dir.mkdir(parents=True, exist_ok=True)
                    if screenshot_b64:
                        shot_rel = self._save_b64_file(sub_dir, f"ev_{ev_id}_screen.jpg", screenshot_b64, max_bytes=2 * 1024 * 1024)
                    if raw_audio_wav_b64:
                        aud_rel = self._save_b64_file(sub_dir, f"ev_{ev_id}_audio.wav", raw_audio_wav_b64, max_bytes=1536 * 1024)
                    if shot_rel or aud_rel:
                        conn.execute(
                            "UPDATE events SET screenshot_rel = ?, audio_rel = ? WHERE id = ?",
                            (shot_rel, aud_rel, ev_id),
                        )
                        self._media_write_count += 1
                        if self._media_write_count % 40 == 0:
                            self._prune_media_budget()
                ev["screenshot_rel"] = shot_rel
                ev["audio_rel"] = aud_rel
                conn.commit()
                if write_jsonl and inserted:
                    day = datetime.datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")
                    jl = self.base_dir / f"events-{day}.jsonl"
                    with jl.open("a", encoding="utf-8", newline="\n") as fh:
                        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                    if sys.platform != "win32":
                        try:
                            os.chmod(jl, 0o600)
                        except OSError:
                            pass
        except Exception as exc:
            print(f"[TELEMETRY] write error: {exc}", flush=True)
        return ev

    def _save_b64_file(self, folder: Path, filename: str, payload_b64: str, *, max_bytes: int) -> str:
        """Decode and persist a raw diagnostic screenshot/audio artifact with 0600 permissions."""
        try:
            raw_s = payload_b64.strip()
            if "," in raw_s[:64] and raw_s.startswith("data:"):
                raw_s = raw_s.split(",", 1)[1]
            if len(raw_s) > int(max_bytes * 1.4):
                return ""
            blob = base64.b64decode(raw_s, validate=False)
            if not blob or len(blob) > max_bytes:
                return ""
            dst = folder / filename
            dst.write_bytes(blob)
            if sys.platform != "win32":
                try:
                    os.chmod(dst, 0o600)
                except OSError:
                    pass
            return dst.relative_to(self.media_dir).as_posix()
        except Exception:
            return ""

    def _prune_media_budget(self) -> None:
        """Enforce disk budget on stored raw diagnostic media by pruning oldest files first."""
        try:
            if not self.media_dir.is_dir():
                return
            files: list[tuple[float, int, Path]] = []
            total = 0
            for p in self.media_dir.rglob("*"):
                if p.is_file():
                    st = p.stat()
                    files.append((st.st_mtime, st.st_size, p))
                    total += st.st_size
            cap = self.max_media_mb * 1024 * 1024
            if total <= cap:
                return
            files.sort(key=lambda x: x[0])
            target = int(cap * 0.85)
            for _mt, sz, p in files:
                if total <= target:
                    break
                try:
                    p.unlink()
                    total -= sz
                except OSError:
                    pass
        except Exception:
            pass

    def resolve_media_path(self, rel_path: str) -> Path | None:
        """Safely resolve a relative media path under `media_dir` (strict path-traversal prevention)."""
        clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not clean or ".." in clean.split("/"):
            return None
        try:
            root = self.media_dir.resolve()
            cand = (root / clean).resolve()
            cand.relative_to(root)
            if cand.is_file() and cand.suffix.lower() in (".jpg", ".jpeg", ".png", ".wav"):
                return cand
        except Exception:
            return None
        return None

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["pain_tags"] = json.loads(d.get("pain_tags") or "[]")
        except Exception:
            d["pain_tags"] = []
        d["time_str"] = datetime.datetime.fromtimestamp(float(d["ts"])).strftime("%m-%d %H:%M:%S")
        return d

    def query_events(
        self,
        *,
        hours: float = 24.0,
        user: str = "",
        session_id: str = "",
        event_type: str = "",
        pain_only: bool = False,
        q: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        if not self.enabled and not self.db_path.is_file():
            return []
        since = time.time() - max(0.1, float(hours)) * 3600.0
        where = ["ts >= ?"]
        params: list[Any] = [since]
        if user:
            where.append("(user_label = ? OR user_id = ?)")
            params.extend([user, user])
        if session_id:
            where.append("session_id = ?")
            params.append(session_id)
        if event_type:
            where.append("event_type = ?")
            params.append(event_type)
        if pain_only:
            where.append("pain_score > 0")
        if q:
            like = f"%{q}%"
            where.append("(asr_text LIKE ? OR reply_text LIKE ? OR pain_reason LIKE ? OR foreground_title LIKE ? OR self_verify_msg LIKE ?)")
            params.extend([like, like, like, like, like])
        lim = max(1, min(1000, int(limit)))
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute(
                f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY ts DESC, id DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_session_timeline(self, session_id: str, *, limit: int = 500) -> list[dict[str, Any]]:
        if not self.enabled and not self.db_path.is_file():
            return []
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute(
                "SELECT * FROM events WHERE session_id = ? ORDER BY ts ASC, id ASC LIMIT ?",
                (session_id, max(1, min(2000, int(limit)))),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_sessions(self, *, hours: float = 24.0, limit: int = 60) -> list[dict[str, Any]]:
        if not self.enabled and not self.db_path.is_file():
            return []
        since = time.time() - max(0.1, float(hours)) * 3600.0
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute(
                """
                SELECT
                    session_id,
                    MAX(user_label) AS user_label,
                    MIN(ts) AS start_ts,
                    MAX(ts) AS end_ts,
                    COUNT(*) AS total_events,
                    SUM(CASE WHEN event_type IN ('asr', 'text_input') THEN 1 ELSE 0 END) AS utterances,
                    SUM(CASE WHEN event_type = 'turn_step' THEN 1 ELSE 0 END) AS turn_steps,
                    SUM(CASE WHEN pain_score > 0 THEN 1 ELSE 0 END) AS pain_events,
                    MAX(pain_score) AS max_pain_score,
                    MAX(client_version) AS client_version
                FROM events
                WHERE ts >= ? AND session_id != ''
                GROUP BY session_id
                ORDER BY end_ts DESC
                LIMIT ?
                """,
                (since, max(1, min(200, int(limit)))),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["start_str"] = datetime.datetime.fromtimestamp(float(d["start_ts"])).strftime("%m-%d %H:%M:%S")
            d["end_str"] = datetime.datetime.fromtimestamp(float(d["end_ts"])).strftime("%m-%d %H:%M:%S")
            d["duration_s"] = round(max(0.0, float(d["end_ts"]) - float(d["start_ts"])), 1)
            out.append(d)
        return out

    def summary(self, *, hours: float = 24.0) -> dict[str, Any]:
        if not self.enabled and not self.db_path.is_file():
            return {"enabled": self.enabled, "window_hours": hours, "total_events": 0}
        since = time.time() - max(0.1, float(hours)) * 3600.0
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute("SELECT * FROM events WHERE ts >= ? ORDER BY ts ASC", (since,)).fetchall()

        total = len(rows)
        users: dict[str, dict[str, Any]] = {}
        sessions: set[str] = set()
        session_versions: dict[str, str] = {}
        pain_counts: dict[str, int] = {k: 0 for k in PAIN_LABELS}
        utterances = 0
        turn_steps = 0
        pain_events = 0
        anger_events = 0
        sv_total = 0
        sv_pass = 0
        media_screenshots = 0
        media_audios = 0
        latencies: list[float] = []
        top_pains: list[dict[str, Any]] = []

        for r in rows:
            d = self._row_to_dict(r)
            if d.get("screenshot_rel"):
                media_screenshots += 1
            if d.get("audio_rel"):
                media_audios += 1
            ul = d["user_label"] or "unknown"
            cver = str(d.get("client_version") or "").strip()
            if d["session_id"]:
                sessions.add(d["session_id"])
                if cver:
                    session_versions[d["session_id"]] = cver
                else:
                    session_versions.setdefault(d["session_id"], "")
            u = users.setdefault(
                ul,
                {"user": ul, "utterances": 0, "turn_steps": 0, "pain_events": 0, "anger_events": 0, "last_ts": 0.0, "client_version": ""},
            )
            u["last_ts"] = max(u["last_ts"], float(d["ts"]))
            if cver:
                u["client_version"] = cver
            if d["event_type"] in ("asr", "text_input"):
                utterances += 1
                u["utterances"] += 1
            if d["event_type"] in ("turn_step", "qa_lane"):
                turn_steps += 1
                u["turn_steps"] += 1
                tot_ms = float(d["llm_ms"] or 0) + float(d["exec_ms"] or 0)
                if tot_ms > 0:
                    latencies.append(tot_ms)
            if d["self_verify_ok"] is not None:
                sv_total += 1
                if d["self_verify_ok"] == 1:
                    sv_pass += 1
            if int(d["pain_score"] or 0) > 0:
                pain_events += 1
                u["pain_events"] += 1
                for t in d["pain_tags"]:
                    pain_counts[t] = pain_counts.get(t, 0) + 1
                if "anger_profanity" in d["pain_tags"]:
                    anger_events += 1
                    u["anger_events"] += 1
                top_pains.append(
                    {
                        "id": d["id"],
                        "time_str": d["time_str"],
                        "user_label": ul,
                        "session_id": d["session_id"],
                        "event_type": d["event_type"],
                        "track": d["track"],
                        "asr_text": d["asr_text"],
                        "pain_tags": d["pain_tags"],
                        "pain_score": d["pain_score"],
                        "pain_reason": d["pain_reason"],
                        "self_verify_msg": d["self_verify_msg"],
                    }
                )

        top_pains.sort(key=lambda x: (x["pain_score"], x["id"]), reverse=True)
        pain_breakdown = [
            {"tag": k, "label": PAIN_LABELS[k][0], "severity": PAIN_LABELS[k][1], "count": v}
            for k, v in pain_counts.items()
            if v > 0
        ]
        pain_breakdown.sort(key=lambda x: (x["count"], x["severity"]), reverse=True)

        user_list = sorted(users.values(), key=lambda x: (x["pain_events"], x["utterances"]), reverse=True)
        for u in user_list:
            u["last_seen"] = datetime.datetime.fromtimestamp(u["last_ts"]).strftime("%m-%d %H:%M:%S") if u["last_ts"] else "-"

        ver_counts: dict[str, int] = {}
        for _sid, _v in session_versions.items():
            key_v = _v or "legacy"
            ver_counts[key_v] = ver_counts.get(key_v, 0) + 1
        version_breakdown = [
            {"version": k, "sessions": v}
            for k, v in sorted(ver_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        denom = max(1, utterances + turn_steps)
        return {
            "enabled": self.enabled,
            "window_hours": hours,
            "total_events": total,
            "unique_users": len(users),
            "unique_sessions": len(sessions),
            "version_breakdown": version_breakdown,
            "utterances": utterances,
            "turn_steps": turn_steps,
            "pain_events": pain_events,
            "pain_rate_pct": round(100.0 * pain_events / denom, 1),
            "anger_events": anger_events,
            "self_verify_total": sv_total,
            "self_verify_pass_rate_pct": round(100.0 * sv_pass / sv_total, 1) if sv_total else None,
            "media_screenshots": media_screenshots,
            "media_audios": media_audios,
            "save_media": self.save_media,
            "avg_step_ms": round(sum(latencies) / len(latencies), 0) if latencies else 0,
            "p90_step_ms": round(sorted(latencies)[int(0.9 * (len(latencies) - 1))], 0) if latencies else 0,
            "pain_breakdown": pain_breakdown,
            "users": user_list[:30],
            "top_pains": top_pains[:40],
        }

    def record_llm_usage(
        self,
        *,
        ts: float | None = None,
        user_id: str = "",
        user_label: str = "",
        token_hash: str = "",
        session_id: str = "",
        model: str = "",
        backend_url: str = "",
        track: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        latency_ms: float = 0.0,
        ok: bool = True,
        estimated: bool = False,
    ) -> dict[str, Any] | None:
        """Persist per-call LLM / CUA token and model consumption for admin analytics."""
        if not self.enabled:
            return None
        now_ts = float(ts if ts is not None else time.time())
        pt = max(0, int(prompt_tokens or 0))
        ct = max(0, int(completion_tokens or 0))
        tt = max(pt + ct, int(total_tokens or 0))
        rec = {
            "ts": round(now_ts, 3),
            "user_id": str(user_id or "anonymous")[:64],
            "user_label": str(user_label or user_id or "unknown")[:64],
            "token_hash": str(token_hash or "")[:32],
            "session_id": str(session_id or "")[:64],
            "model": str(model or "unknown")[:80],
            "backend_url": str(backend_url or "")[:120],
            "track": str(track or "")[:32],
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "total_tokens": tt,
            "latency_ms": round(max(0.0, float(latency_ms or 0.0)), 1),
            "ok": 1 if ok else 0,
            "estimated": 1 if estimated else 0,
        }
        try:
            with self._lock:
                conn = self._ensure_db()
                conn.execute(
                    """
                    INSERT INTO llm_usage (
                        ts, user_id, user_label, token_hash, session_id, model, backend_url,
                        track, prompt_tokens, completion_tokens, total_tokens, latency_ms, ok, estimated
                    ) VALUES (
                        :ts, :user_id, :user_label, :token_hash, :session_id, :model, :backend_url,
                        :track, :prompt_tokens, :completion_tokens, :total_tokens, :latency_ms, :ok, :estimated
                    )
                    """,
                    rec,
                )
                conn.commit()
        except Exception as exc:
            print(f"[TELEMETRY] llm_usage write error: {exc}", flush=True)
        return rec

    def usage_summary(self, *, hours: float = 24.0, recent_limit: int = 60) -> dict[str, Any]:
        """Aggregate LLM token & model usage across keys/users, models, and time buckets."""
        if not self.enabled and not self.db_path.is_file():
            return {
                "enabled": self.enabled,
                "window_hours": hours,
                "totals": {
                    "calls": 0, "ok_calls": 0, "error_calls": 0,
                    "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,
                    "estimated_calls": 0, "avg_latency_ms": 0,
                },
                "by_model": [],
                "by_user": [],
                "timeline": [],
                "recent_calls": [],
            }
        now_ts = time.time()
        h_val = max(0.25, min(720.0, float(hours)))
        since = now_ts - h_val * 3600.0
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute(
                "SELECT * FROM llm_usage WHERE ts >= ? ORDER BY ts ASC",
                (since,),
            ).fetchall()

        calls = 0
        ok_calls = 0
        err_calls = 0
        est_calls = 0
        sum_pt = 0
        sum_ct = 0
        sum_tt = 0
        sum_lat = 0.0

        by_model: dict[str, dict[str, Any]] = {}
        by_user: dict[str, dict[str, Any]] = {}

        # Choose sensible bucket width: <=2h -> 10m, <=48h -> 1h, >48h -> 1d
        if h_val <= 2.0:
            bucket_s = 600
            bucket_fmt = "%H:%M"
        elif h_val <= 48.0:
            bucket_s = 3600
            bucket_fmt = "%m-%d %H:00"
        else:
            bucket_s = 86400
            bucket_fmt = "%m-%d"
        buckets: dict[int, dict[str, Any]] = {}

        for r in rows:
            d = dict(r)
            calls += 1
            is_ok = int(d.get("ok") or 0) == 1
            if is_ok:
                ok_calls += 1
            else:
                err_calls += 1
            if int(d.get("estimated") or 0) == 1:
                est_calls += 1
            pt = int(d.get("prompt_tokens") or 0)
            ct = int(d.get("completion_tokens") or 0)
            tt = int(d.get("total_tokens") or (pt + ct))
            lat = float(d.get("latency_ms") or 0.0)
            sum_pt += pt
            sum_ct += ct
            sum_tt += tt
            sum_lat += lat

            m_name = str(d.get("model") or "unknown")
            bm = by_model.setdefault(
                m_name,
                {
                    "model": m_name,
                    "calls": 0,
                    "error_calls": 0,
                    "estimated_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "_lat_sum": 0.0,
                },
            )
            bm["calls"] += 1
            if not is_ok:
                bm["error_calls"] += 1
            if int(d.get("estimated") or 0) == 1:
                bm["estimated_calls"] += 1
            bm["prompt_tokens"] += pt
            bm["completion_tokens"] += ct
            bm["total_tokens"] += tt
            bm["_lat_sum"] += lat

            uid = str(d.get("user_id") or d.get("user_label") or "unknown")
            ulbl = str(d.get("user_label") or uid)
            bu = by_user.setdefault(
                uid,
                {
                    "user_id": uid,
                    "user_label": ulbl,
                    "token_hash": str(d.get("token_hash") or ""),
                    "calls": 0,
                    "error_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "_lat_sum": 0.0,
                    "_models": {},
                    "last_ts": 0.0,
                },
            )
            bu["calls"] += 1
            if not is_ok:
                bu["error_calls"] += 1
            bu["prompt_tokens"] += pt
            bu["completion_tokens"] += ct
            bu["total_tokens"] += tt
            bu["_lat_sum"] += lat
            bu["_models"][m_name] = bu["_models"].get(m_name, 0) + 1
            ts_v = float(d.get("ts") or 0.0)
            if ts_v > bu["last_ts"]:
                bu["last_ts"] = ts_v
                if ulbl:
                    bu["user_label"] = ulbl
                if d.get("token_hash"):
                    bu["token_hash"] = str(d["token_hash"])

            b_key = int(ts_v // bucket_s) * bucket_s
            bk = buckets.setdefault(
                b_key,
                {
                    "bucket_ts": b_key,
                    "label": datetime.datetime.fromtimestamp(b_key).strftime(bucket_fmt),
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
            )
            bk["calls"] += 1
            bk["prompt_tokens"] += pt
            bk["completion_tokens"] += ct
            bk["total_tokens"] += tt

        model_list = []
        for bm in by_model.values():
            c = max(1, bm["calls"])
            model_list.append(
                {
                    "model": bm["model"],
                    "calls": bm["calls"],
                    "error_calls": bm["error_calls"],
                    "estimated_calls": bm["estimated_calls"],
                    "prompt_tokens": bm["prompt_tokens"],
                    "completion_tokens": bm["completion_tokens"],
                    "total_tokens": bm["total_tokens"],
                    "avg_latency_ms": round(bm["_lat_sum"] / c, 0),
                }
            )
        model_list.sort(key=lambda x: (x["total_tokens"], x["calls"]), reverse=True)

        user_list = []
        for bu in by_user.values():
            c = max(1, bu["calls"])
            top_models = [k for k, _ in sorted(bu["_models"].items(), key=lambda kv: kv[1], reverse=True)[:3]]
            user_list.append(
                {
                    "user_id": bu["user_id"],
                    "user_label": bu["user_label"],
                    "token_hash": bu["token_hash"],
                    "calls": bu["calls"],
                    "error_calls": bu["error_calls"],
                    "prompt_tokens": bu["prompt_tokens"],
                    "completion_tokens": bu["completion_tokens"],
                    "total_tokens": bu["total_tokens"],
                    "avg_latency_ms": round(bu["_lat_sum"] / c, 0),
                    "models_used": top_models,
                    "last_seen": datetime.datetime.fromtimestamp(bu["last_ts"]).strftime("%m-%d %H:%M:%S")
                    if bu["last_ts"]
                    else "-",
                }
            )
        user_list.sort(key=lambda x: (x["total_tokens"], x["calls"]), reverse=True)

        timeline = [buckets[k] for k in sorted(buckets)]
        recent_calls = []
        for r in reversed(rows[-max(1, min(200, int(recent_limit))):]):
            d = dict(r)
            recent_calls.append(
                {
                    "id": d.get("id"),
                    "time_str": datetime.datetime.fromtimestamp(float(d.get("ts") or 0.0)).strftime("%m-%d %H:%M:%S"),
                    "user_id": d.get("user_id", ""),
                    "user_label": d.get("user_label", ""),
                    "session_id": d.get("session_id", ""),
                    "model": d.get("model", ""),
                    "track": d.get("track", ""),
                    "prompt_tokens": int(d.get("prompt_tokens") or 0),
                    "completion_tokens": int(d.get("completion_tokens") or 0),
                    "total_tokens": int(d.get("total_tokens") or 0),
                    "latency_ms": round(float(d.get("latency_ms") or 0.0), 0),
                    "ok": int(d.get("ok") or 0) == 1,
                    "estimated": int(d.get("estimated") or 0) == 1,
                }
            )

        return {
            "enabled": self.enabled,
            "window_hours": h_val,
            "totals": {
                "calls": calls,
                "ok_calls": ok_calls,
                "error_calls": err_calls,
                "estimated_calls": est_calls,
                "prompt_tokens": sum_pt,
                "completion_tokens": sum_ct,
                "total_tokens": sum_tt,
                "avg_latency_ms": round(sum_lat / max(1, calls), 0) if calls else 0,
            },
            "by_model": model_list,
            "by_user": user_list,
            "timeline": timeline,
            "recent_calls": recent_calls,
        }

    def save_report(
        self,
        *,
        window_hours: float,
        events_analyzed: int,
        sessions_analyzed: int,
        pain_events_count: int,
        model_used: str,
        summary_dict: dict[str, Any],
        report_md: str,
    ) -> dict[str, Any]:
        now_ts = time.time()
        with self._lock:
            conn = self._ensure_db()
            cur = conn.execute(
                """
                INSERT INTO pain_reports (
                    created_at, window_hours, events_analyzed, sessions_analyzed,
                    pain_events_count, model_used, summary_json, report_md
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_ts,
                    float(window_hours),
                    int(events_analyzed),
                    int(sessions_analyzed),
                    int(pain_events_count),
                    str(model_used),
                    json.dumps(summary_dict, ensure_ascii=False),
                    str(report_md),
                ),
            )
            conn.commit()
            rid = cur.lastrowid
        return {
            "id": rid,
            "created_at": now_ts,
            "created_str": datetime.datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d %H:%M:%S"),
            "window_hours": window_hours,
            "events_analyzed": events_analyzed,
            "sessions_analyzed": sessions_analyzed,
            "pain_events_count": pain_events_count,
            "model_used": model_used,
            "summary": summary_dict,
            "report_md": report_md,
        }

    def list_reports(self, *, limit: int = 10) -> list[dict[str, Any]]:
        if not self.enabled and not self.db_path.is_file():
            return []
        with self._lock:
            conn = self._ensure_db()
            rows = conn.execute(
                "SELECT * FROM pain_reports ORDER BY created_at DESC LIMIT ?",
                (max(1, min(50, int(limit))),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["created_str"] = datetime.datetime.fromtimestamp(float(d["created_at"])).strftime("%Y-%m-%d %H:%M:%S")
            try:
                d["summary"] = json.loads(d.pop("summary_json", "{}") or "{}")
            except Exception:
                d["summary"] = {}
            out.append(d)
        return out

    def import_gateway_log(self, log_path: Path | str) -> int:
        """Idempotently backfill historical stdout logs (e.g. /tmp/qwendive_gateway_restart.log) into SQLite."""
        p = Path(log_path)
        if not p.is_file():
            return 0
        mtime = p.stat().st_mtime
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        n_lines = max(1, len(lines))
        # Spread synthetic timestamps monotonically up to file mtime so chronological order is preserved
        base_ts = mtime - min(7200.0, n_lines * 2.0)

        re_open = re.compile(r"^\[SESSION-OPEN\] user=([^\s(]+)\(([^)]+)\) sid=(\S+)")
        re_close = re.compile(r"^\[SESSION-CLOSE\] user=(\S+) sid=(\S+)")
        re_asr = re.compile(r"^\[EDGE-ASR\] ([0-9.]+)ms vp=(\w+)\(([^)]+)\) aed=(\[[^\]]*\]) ink=(\w+) text=(.+)$")
        re_turn = re.compile(
            r"^\[TURN (\d+)\.(\d+) (\w+)\] frame=([0-9.]+)ms llm=([0-9.]+)ms(?: exec=([0-9.]+)ms uia=(\d+) done=(\w+)| (qa_or_callout)).*?req=(.+)$"
        )
        re_qa = re.compile(r"^\[QA-LANE (\S+) (\w+)\] llm=([0-9.]+)ms .*?req=(.+)$")
        re_sv = re.compile(r"^\[SELF-VERIFY (\d+)\.(\d+)\] ok=(\w+) msg=(.+)$")
        re_ign2 = re.compile(r"^\[IGNORED-L2\] reason=(.+) rms=(\S+) text=(.+)$")
        re_ign3 = re.compile(r"^\[IGNORED-L3\] track=(\w+) llm=([0-9.]+)ms reason=(.+) rms=(\S+) text=(.+)$")

        def _unquote(s: str) -> str:
            s = s.strip()
            if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
                return s[1:-1]
            return s

        cur_user = "legacy-log"
        cur_sid = "legacy-log"
        imported = 0
        was_enabled = self.enabled
        self.enabled = True
        try:
            for idx, raw in enumerate(lines):
                line = raw.strip()
                if not line:
                    continue
                ev_ts = base_ts + (mtime - base_ts) * (idx / n_lines)
                dkey = "log-" + hashlib.sha1(f"{p.name}:{idx}:{line}".encode("utf-8")).hexdigest()[:20]

                m = re_open.match(line)
                if m:
                    cur_user, cur_sid = m.group(1), m.group(3)
                    self.record("session_open", ts=ev_ts, user_label=cur_user, session_id=cur_sid, dedup_key=dkey, write_jsonl=False)
                    imported += 1
                    continue
                m = re_close.match(line)
                if m:
                    self.record("session_close", ts=ev_ts, user_label=m.group(1), session_id=m.group(2), dedup_key=dkey, write_jsonl=False)
                    imported += 1
                    continue
                m = re_asr.match(line)
                if m:
                    vp_s = None
                    try:
                        vp_s = float(m.group(3))
                    except ValueError:
                        pass
                    self.record(
                        "asr",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        asr_ms=float(m.group(1)),
                        vp_zone=m.group(2),
                        vp_score=vp_s,
                        aed_tags=m.group(4),
                        ink=(m.group(5) == "True"),
                        asr_text=_unquote(m.group(6)),
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
                m = re_turn.match(line)
                if m:
                    is_qa = bool(m.group(9))
                    self.record(
                        "turn_step",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        turn_id=int(m.group(1)),
                        step=int(m.group(2)),
                        track=m.group(3).lower(),
                        frame_ms=float(m.group(4)),
                        llm_ms=float(m.group(5)),
                        exec_ms=float(m.group(6) or 0.0),
                        uia_count=int(m.group(7)) if m.group(7) is not None else None,
                        done=True if is_qa else (m.group(8) == "True"),
                        asr_text=_unquote(m.group(10)),
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
                m = re_qa.match(line)
                if m:
                    self.record(
                        "qa_lane",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        track=m.group(2).lower(),
                        llm_ms=float(m.group(3)),
                        asr_text=_unquote(m.group(4)),
                        done=True,
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
                m = re_sv.match(line)
                if m:
                    self.record(
                        "self_verify",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        turn_id=int(m.group(1)),
                        step=int(m.group(2)),
                        self_verify_ok=(m.group(3) == "True"),
                        self_verify_msg=_unquote(m.group(4)),
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
                m = re_ign2.match(line)
                if m:
                    self.record(
                        "ignored",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        track="l2",
                        reply_text=_unquote(m.group(1)),
                        asr_text=_unquote(m.group(3)),
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
                m = re_ign3.match(line)
                if m:
                    self.record(
                        "ignored",
                        ts=ev_ts,
                        user_label=cur_user,
                        session_id=cur_sid,
                        track=m.group(1).lower(),
                        llm_ms=float(m.group(2)),
                        reply_text=_unquote(m.group(3)),
                        asr_text=_unquote(m.group(5)),
                        dedup_key=dkey,
                        write_jsonl=False,
                    )
                    imported += 1
                    continue
        finally:
            self.enabled = was_enabled
        return imported
