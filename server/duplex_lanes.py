"""QwenDive Multi-Lane Full-Duplex Runtime.

Enables true system-level full-duplex interaction with configurable N (2..8)
parallel inference lanes backed by one or more vLLM OpenAI-compatible servers:

  - `actuator` lane (exclusive mouse/keyboard ownership, receives live steering)
  - `qa` lanes (1..N-1 concurrent read-only visual QA / callout / explanation streams)
  - `speculative` lane (mid-sentence partial prefill & early reaction before EOS)

Also provides:
  - `VllmBackendPool`: least-inflight load balancing across 1..N Linux vLLM URLs
  - `extract_partial_json_string`: progressive token-by-token extraction from
    streaming structured JSON so replies appear live while other lanes accept input
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

MIN_LANES = 2
MAX_LANES = 8
DEFAULT_LANES = 4

ABORT_WORDS = (
    "停一下", "暂停", "立刻停", "别动", "别点", "停止", "取消",
    "我操", "算了", "停下", "停止修改", "stop", "cancel",
)

CHAIN_PREFIXES = (
    "然后", "等会", "接下来", "再打开", "再帮我", "再把", "再搜", "顺便打开", "顺便点",
)

# Physical desktop manipulation verbs -> require the exclusive actuator lane
ACTION_VERBS = (
    "打开", "关闭", "关掉", "点击", "点一下", "双击", "右键", "输入", "打字",
    "搜索", "搜一下", "拖动", "拖拽", "拉到", "滚屏", "往下滚", "往上滚",
    "按住", "长按", "松开", "快捷键", "复制", "粘贴", "新建", "删除", "卸载",
    "发送", "提交", "切换窗口", "最小化", "最大化", "运行", "执行", "重启",
    "open", "click", "drag", "scroll", "type", "press",
)

# Read-only visual QA / explanation / parallel query cues -> run on lock-free parallel QA lanes
QA_CUES = (
    "什么意思", "啥意思", "是什么", "是啥", "干嘛的", "干什么的", "有什么用",
    "报错", "错误原因", "为什么", "咋回事", "怎么回事", "怎么用", "怎么做",
    "讲解", "解释", "介绍一下", "总结", "概括", "归纳", "分析", "评估",
    "看一下", "看看", "帮我看", "读一下", "念一下", "翻译", "对比", "区别",
    "多少钱", "多少", "几个", "哪里", "在哪", "有没有", "能不能", "是不是",
    "explain", "summarize", "what is", "why", "how does", "describe",
)


def clamp_max_lanes(value: Any, default: int = DEFAULT_LANES) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(MIN_LANES, min(MAX_LANES, n))


def parse_vllm_urls(urls_csv: str | None, fallback_url: str) -> list[str]:
    raw = (urls_csv or "").strip()
    items = [u.strip().rstrip("/") for u in raw.split(",") if u.strip()] if raw else []
    if not items:
        fb = (fallback_url or "http://127.0.0.1:8145/v1").strip().rstrip("/")
        items = [fb]
    # Preserve order while deduplicating
    seen: set[str] = set()
    out: list[str] = []
    for u in items:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


class VllmBackendPool:
    """Least-inflight backend selector supporting 1..N vLLM servers on Linux."""

    def __init__(self, urls: list[str]):
        cleaned = [u.strip().rstrip("/") for u in urls if u and u.strip()]
        if not cleaned:
            cleaned = ["http://127.0.0.1:8145/v1"]
        self._urls: list[str] = cleaned
        self._inflight: dict[str, int] = {u: 0 for u in cleaned}
        self._rr: int = 0

    @property
    def urls(self) -> list[str]:
        return list(self._urls)

    def inflight_counts(self) -> dict[str, int]:
        return dict(self._inflight)

    def acquire(self) -> str:
        n = len(self._urls)
        best_url = self._urls[self._rr % n]
        best_load = self._inflight[best_url]
        for offset in range(1, n):
            cand = self._urls[(self._rr + offset) % n]
            load = self._inflight[cand]
            if load < best_load:
                best_url = cand
                best_load = load
        self._rr = (self._urls.index(best_url) + 1) % n
        self._inflight[best_url] += 1
        return best_url

    def release(self, url: str) -> None:
        if url in self._inflight and self._inflight[url] > 0:
            self._inflight[url] -= 1


def extract_partial_json_string(raw_buf: str, field_name: str) -> str:
    """Extract a possibly-incomplete JSON string value for `field_name` during streaming.

    Enables progressive UI/speech output from XGrammar JSON streams as soon as
    the first tokens arrive, rather than waiting for the closing `}`.
    """
    if not raw_buf:
        return ""
    pattern = rf'"{re.escape(field_name)}"\s*:\s*"'
    m = re.search(pattern, raw_buf)
    if not m:
        return ""
    i = m.end()
    n = len(raw_buf)
    chars: list[str] = []
    while i < n:
        ch = raw_buf[i]
        if ch == '"':
            break
        if ch == "\\":
            if i + 1 >= n:
                break
            nxt = raw_buf[i + 1]
            if nxt == "u":
                if i + 6 > n:
                    break
                hex_part = raw_buf[i + 2 : i + 6]
                try:
                    chars.append(chr(int(hex_part, 16)))
                except ValueError:
                    break
                i += 6
                continue
            esc_map = {
                '"': '"',
                "\\": "\\",
                "/": "/",
                "b": "\b",
                "f": "\f",
                "n": "\n",
                "r": "\r",
                "t": "\t",
            }
            chars.append(esc_map.get(nxt, nxt))
            i += 2
            continue
        chars.append(ch)
        i += 1
    return "".join(chars)


def is_abort_utterance(text: str, *, has_early_preempt_flag: bool = False) -> bool:
    clean = (text or "").strip().lower()
    if not clean:
        return False
    if has_early_preempt_flag and len(clean) <= 8:
        return True
    return any(aw in clean for aw in ABORT_WORDS)


def is_readonly_qa_request(text: str) -> bool:
    """Return True if the utterance is a read-only visual question/explanation (no mouse/keyboard needed)."""
    clean = (text or "").strip()
    if not clean:
        return False
    low = clean.lower()
    has_qa = any(c in low for c in QA_CUES) or clean.endswith("？") or clean.endswith("?")
    has_action = any(v in low for v in ACTION_VERBS)
    if has_qa and not has_action:
        return True
    # Explicit "顺便看/顺便问/顺便解释" while another task is running
    if clean.startswith(("顺便看", "顺便问", "顺便解释", "顺便总结", "顺便说")):
        return True
    return False


def classify_duplex_intent(
    text: str,
    *,
    actuator_busy: bool,
    qa_busy_count: int = 0,
    annotate_only: bool = False,
    has_early_preempt_flag: bool = False,
) -> str:
    """Classify an incoming utterance into a multi-lane routing decision.

    Returns one of:
      - "abort"         : immediately cancel active execution
      - "parallel_qa"   : run immediately on a lock-free concurrent QA lane
      - "queued_action" : queue behind the busy actuator lane (chained task)
      - "steering"      : inject mid-flight hint into the busy actuator lane
      - "actuator"      : launch on the exclusive desktop actuator lane
    """
    clean = (text or "").strip()
    if not clean:
        return "parallel_qa"

    if (actuator_busy or qa_busy_count > 0) and is_abort_utterance(
        clean, has_early_preempt_flag=has_early_preempt_flag
    ):
        return "abort"

    if annotate_only or is_readonly_qa_request(clean):
        return "parallel_qa"

    if actuator_busy:
        if any(clean.startswith(cp) for cp in CHAIN_PREFIXES):
            return "queued_action"
        return "steering"

    return "actuator"


@dataclass
class SpeculativeResult:
    partial_text: str
    frame_ts: float
    plan: dict[str, Any]
    plan_ms: float
    track: str
    created_at: float = field(default_factory=time.perf_counter)


@dataclass
class LaneSlot:
    lane_id: str
    role: str  # "actuator" | "qa" | "speculative"
    prompt: str
    status: str = "thinking"  # "speculating" | "thinking" | "streaming" | "acting" | "done"
    backend_url: str = ""
    started_at: float = field(default_factory=time.perf_counter)
    ttft_ms: float | None = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[Any] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "lane_id": self.lane_id,
            "role": self.role,
            "status": self.status,
            "prompt": self.prompt[:28],
            "backend": self.backend_url,
            "elapsed_ms": round((time.perf_counter() - self.started_at) * 1000.0, 1),
            "ttft_ms": round(self.ttft_ms, 1) if self.ttft_ms is not None else None,
        }


class LaneManager:
    """Manages N (2..8) concurrent inference/execution lanes for a single session."""

    def __init__(
        self,
        max_lanes: int = DEFAULT_LANES,
        on_change: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.max_lanes: int = clamp_max_lanes(max_lanes)
        self._on_change = on_change
        self._seq: int = 0
        self._lanes: dict[str, LaneSlot] = {}
        self.spec_cache: SpeculativeResult | None = None

    def set_max_lanes(self, max_lanes: int) -> int:
        self.max_lanes = clamp_max_lanes(max_lanes)
        return self.max_lanes

    def _prune_done(self) -> None:
        for lid in list(self._lanes):
            slot = self._lanes[lid]
            if slot.task is not None and slot.task.done():
                self._lanes.pop(lid, None)

    @property
    def active_count(self) -> int:
        self._prune_done()
        return len(self._lanes)

    def active_lanes(self, role: str | None = None) -> list[LaneSlot]:
        self._prune_done()
        if role is None:
            return list(self._lanes.values())
        return [s for s in self._lanes.values() if s.role == role]

    def has_active_role(self, role: str) -> bool:
        return bool(self.active_lanes(role))

    def snapshot(self) -> dict[str, Any]:
        self._prune_done()
        return {
            "type": "lane_status",
            "active_count": len(self._lanes),
            "max_lanes": self.max_lanes,
            "lanes": [s.to_public_dict() for s in self._lanes.values()],
        }

    async def notify(self) -> None:
        if self._on_change is not None:
            try:
                await self._on_change(self.snapshot())
            except Exception:
                pass

    def _next_lane_id(self, role: str) -> str:
        self._seq += 1
        prefix = {"actuator": "A", "qa": "Q", "speculative": "S"}.get(role, "L")
        return f"{prefix}{self._seq}-{uuid.uuid4().hex[:4]}"

    def spawn_lane(
        self,
        role: str,
        prompt: str,
        runner: Callable[[LaneSlot], Awaitable[None]],
        backend_url: str = "",
    ) -> LaneSlot | None:
        """Spawn a concurrent lane up to `max_lanes`, preempting speculative lanes if full."""
        self._prune_done()
        if role == "actuator" and self.has_active_role("actuator"):
            return None
        if role == "speculative":
            # Keep at most 1 speculative prefill lane at a time; cancel stale partial
            self.cancel_role("speculative")

        if len(self._lanes) >= self.max_lanes:
            if role != "speculative":
                # Reclaim any speculative slot for real user work
                spec_slots = self.active_lanes("speculative")
                if spec_slots:
                    self.cancel_lane(spec_slots[0].lane_id)
            if len(self._lanes) >= self.max_lanes:
                return None

        slot = LaneSlot(
            lane_id=self._next_lane_id(role),
            role=role,
            prompt=prompt,
            status="speculating" if role == "speculative" else "thinking",
            backend_url=backend_url,
        )
        self._lanes[slot.lane_id] = slot

        async def _wrapped() -> None:
            await self.notify()
            try:
                await runner(slot)
            except asyncio.CancelledError:
                slot.cancel_event.set()
            finally:
                slot.status = "done"
                self._lanes.pop(slot.lane_id, None)
                await self.notify()

        slot.task = asyncio.create_task(_wrapped())
        return slot

    def update_status(self, lane_id: str, status: str, *, ttft_ms: float | None = None, backend_url: str | None = None) -> None:
        slot = self._lanes.get(lane_id)
        if slot is None:
            return
        slot.status = status
        if ttft_ms is not None and slot.ttft_ms is None:
            slot.ttft_ms = ttft_ms
        if backend_url:
            slot.backend_url = backend_url

    def cancel_lane(self, lane_id: str) -> bool:
        slot = self._lanes.pop(lane_id, None)
        if slot is None:
            return False
        slot.cancel_event.set()
        if slot.task is not None and not slot.task.done():
            slot.task.cancel()
        return True

    def cancel_role(self, role: str) -> int:
        targets = [lid for lid, s in self._lanes.items() if s.role == role]
        for lid in targets:
            self.cancel_lane(lid)
        return len(targets)

    def cancel_all(self) -> int:
        targets = list(self._lanes.keys())
        for lid in targets:
            self.cancel_lane(lid)
        self.spec_cache = None
        return len(targets)

    def store_speculative(self, res: SpeculativeResult) -> None:
        self.spec_cache = res

    def consume_speculative(self, final_text: str, *, max_age_s: float = 3.5) -> SpeculativeResult | None:
        """Reuse a speculative mid-sentence plan if the final utterance matches closely and is fresh."""
        cached = self.spec_cache
        if cached is None:
            return None
        if (time.perf_counter() - cached.created_at) > max_age_s:
            self.spec_cache = None
            return None
        a = re.sub(r"[\s，。！？,.!?]+", "", cached.partial_text).lower()
        b = re.sub(r"[\s，。！？,.!?]+", "", final_text).lower()
        if not a or not b:
            return None
        # Match only when the partial already captured >= 80% of the final utterance as a clean prefix
        if b.startswith(a) and len(a) >= 4 and (len(a) / len(b)) >= 0.80:
            self.spec_cache = None
            return cached
        self.spec_cache = None
        return None
