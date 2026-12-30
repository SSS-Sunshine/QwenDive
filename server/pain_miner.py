"""AI-powered User Pain-Point Mining Pipeline for QwenDive Server Telemetry.

Reads structured user transcripts, routing decisions, self-verification failures, and
high-frustration episodes from `TelemetryStore`, extracts surrounding conversation windows,
and asks the local/configured VLM/LLM to synthesize a prioritized P0/P1/P2 product pain-point
& engineering action report — stored back into SQLite for the Admin Monitor dashboard.

CLI usage:
    python -m server.pain_miner --hours 24
    python -m server.pain_miner --import-log /tmp/qwendive_gateway_restart.log --hours 24
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

if __package__:
    from .telemetry import PAIN_LABELS, TelemetryStore
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server.telemetry import PAIN_LABELS, TelemetryStore

_MINER_SYSTEM_PROMPT = """你是 QwenDive（全双工语音操控 Windows/macOS/Ubuntu 桌面 AI 助手）的首席产品架构师与体验诊断专家。
你会收到真实用户的语音转文字（ASR）对话日志、系统路由轨迹（LOCAL 本地快捷 / FAST / PLAN / QA / IGNORED）、自检结果与自动标记的痛点片段。

请你严格基于真实日志证据（严禁编造日志里没有的场景），输出一份高密度、可直接指导代码修改的《真实用户痛点挖掘与产品优化报告》（中文 Markdown）：

### 必须包含 4 个部分：
1. **核心体验诊断总览**（3 句话内总结当前用户最卡壳的地方与真实体验短板）。
2. **用户觉得“很傻/很笨”的痛点聚类（按 P0 致命 / P1 严重 / P2 体验打磨 排序）**：
   每条痛点必须包含：
   - **痛点标题与严重级别（P0/P1/P2）**
   - **真实用户原话与现象**（直接引用日志里的用户原话、路由类型如 `LOCAL`、`uia=0`、自检报错）
   - **根因定位**（为什么系统显得笨？例如：本地正则快捷误抢占状态吐槽句、Canvas/游戏无 UIA 树持续点按不知拖拽、ASR 同音错词、自检未确认仍报错等）
   - **具体可落地的工程修复方案**（指出对应模块与改动思路）
3. **Top 3 立即动手的修复清单**（按「收益最大 / 改动最小」排优先级）。
4. **正面表现与值得保留的能力**（简短 2-3 条，避免优化时改坏原本好用的部分）。

写作约束：请保持高密度精炼（总字数控制在 2200 字以内，不要写冗长代码块，直接用条目说清模块与改法），务必完整输出上述全部 4 个部分。
"""


def _build_evidence_context(store: TelemetryStore, hours: float, max_chars: int = 14000) -> tuple[dict[str, Any], str]:
    summary = store.summary(hours=hours)
    events = store.query_events(hours=hours, limit=600)
    # Chronological order for readable narrative
    events.reverse()

    now_str = time.strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = [
        f"## 统计窗口：最近 {hours:g} 小时（生成时间：{now_str}）",
        f"- 独立用户：{summary.get('unique_users', 0)} | 会话数：{summary.get('unique_sessions', 0)} | 语音/文本条数：{summary.get('utterances', 0)} | 执行步数：{summary.get('turn_steps', 0)}",
        f"- 痛点事件数：{summary.get('pain_events', 0)}（触发率 {summary.get('pain_rate_pct', 0)}%） | 强烈不满/骂人告警：{summary.get('anger_events', 0)}",
        f"- 视觉自检通过率：{summary.get('self_verify_pass_rate_pct', 'N/A')}% | 平均单步耗时：{summary.get('avg_step_ms', 0)} ms（P90: {summary.get('p90_step_ms', 0)} ms）",
        "- 痛点分布：" + ", ".join(f"{b['label']}={b['count']}" for b in summary.get("pain_breakdown", [])) if summary.get("pain_breakdown") else "- 痛点分布：暂无",
        "",
        "## 按时间顺序的关键对话与痛点轨迹",
    ]

    # Include all pain events plus +/- 2 neighbor events for context, plus any ASR/text_input utterances
    keep_idx: set[int] = set()
    for i, ev in enumerate(events):
        if int(ev.get("pain_score") or 0) > 0 or ev.get("event_type") in ("asr", "text_input", "self_verify", "ignored", "live_steering"):
            keep_idx.add(i)
            if int(ev.get("pain_score") or 0) >= 60:
                for nb in range(max(0, i - 2), min(len(events), i + 3)):
                    keep_idx.add(nb)

    cur_len = sum(len(x) + 1 for x in lines)
    for i in sorted(keep_idx):
        ev = events[i]
        t_str = ev.get("time_str", "")
        u = ev.get("user_label", "?")
        et = ev.get("event_type", "")
        tr = (ev.get("track") or "").upper()
        txt = (ev.get("asr_text") or "").replace("\n", " ")[:140]
        rep = (ev.get("reply_text") or "").replace("\n", " ")[:100]
        fg = (ev.get("foreground_title") or "")[:40]
        pain = ""
        if ev.get("pain_tags"):
            lbls = [PAIN_LABELS.get(k, (k, 0))[0] for k in ev["pain_tags"]]
            pain = f" | 痛点:{','.join(lbls)} ({ev.get('pain_reason', '')})"
        extra = ""
        if et == "turn_step":
            extra = f" step={ev.get('turn_id')}.{ev.get('step')} track={tr} llm={int(ev.get('llm_ms') or 0)}ms exec={int(ev.get('exec_ms') or 0)}ms uia={ev.get('uia_count')} done={ev.get('done')}"
        elif et == "self_verify":
            extra = f" ok={ev.get('self_verify_ok')} msg={ev.get('self_verify_msg')!r}"
        elif et == "ignored":
            extra = f" track={tr} reason={rep!r}"
        elif rep:
            extra = f" reply={rep!r}"
        if fg:
            extra += f" fg={fg!r}"
        row = f"[{t_str}][{u}][{et}]{extra} text={txt!r}{pain}"
        if cur_len + len(row) + 1 > max_chars:
            lines.append("...(其余日志因长度截断)")
            break
        lines.append(row)
        cur_len += len(row) + 1

    return summary, "\n".join(lines)


def _fallback_rule_report(summary: dict[str, Any]) -> str:
    lines = [
        f"## 自动化规则痛点摘要（最近 {summary.get('window_hours', 24):g} 小时 · 离线规则模式）",
        "",
        f"- 共记录 **{summary.get('utterances', 0)}** 条用户语音/文本指令、**{summary.get('turn_steps', 0)}** 步执行，命中痛点 **{summary.get('pain_events', 0)}** 次（触发率 **{summary.get('pain_rate_pct', 0)}%**），强烈不满告警 **{summary.get('anger_events', 0)}** 次。",
        "",
        "### 痛点类型分布",
    ]
    for b in summary.get("pain_breakdown", []):
        lines.append(f"- **{b['label']}**：{b['count']} 次")
    if summary.get("top_pains"):
        lines.append("")
        lines.append("### 高优先级原始痛点证据（Top 10）")
        for p in summary["top_pains"][:10]:
            lbls = " / ".join(PAIN_LABELS.get(k, (k, 0))[0] for k in p.get("pain_tags", []))
            lines.append(f"- `[{p['time_str']}][{p['user_label']}]` **{lbls}** — 原话：`{p['asr_text']}`（{p['pain_reason']}）")
    return "\n".join(lines)


def mine_pain_points(
    store: TelemetryStore,
    *,
    hours: float = 24.0,
    vlm_url: str = "",
    model_name: str = "",
    api_key: str = "",
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    """Run AI pain-point mining over recent telemetry and persist report to SQLite."""
    summary, context_md = _build_evidence_context(store, hours=hours)
    if summary.get("total_events", 0) == 0:
        md = f"最近 {hours:g} 小时内暂无用户对话遥测数据。"
        return store.save_report(
            window_hours=hours,
            events_analyzed=0,
            sessions_analyzed=0,
            pain_events_count=0,
            model_used="none",
            summary_dict=summary,
            report_md=md,
        )

    base_url = (vlm_url or os.environ.get("QWENDIVE_VLLM_URL") or "http://127.0.0.1:8145/v1").rstrip("/")
    mdl = model_name or os.environ.get("QWENDIVE_VLLM_MODEL") or "Qwen4-35B-A3B-FP8"
    key = api_key or os.environ.get("QWENDIVE_API_KEY") or os.environ.get("DASHSCOPE_API_KEY") or ""

    report_md = ""
    used_model = f"rule-only"
    try:
        headers = {"Content-Type": "application/json", "User-Agent": "QwenDive-PainMiner/1.0"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        payload = {
            "model": mdl,
            "messages": [
                {"role": "system", "content": _MINER_SYSTEM_PROMPT},
                {"role": "user", "content": f"以下是真实用户运行日志，请进行深度痛点挖掘：\n\n{context_md}"},
            ],
            "temperature": 0.2,
            "max_tokens": 4096,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if content:
            report_md = content
            used_model = mdl
    except Exception as exc:
        report_md = _fallback_rule_report(summary) + f"\n\n> *(注：本次未连上模型进行深度归因：{type(exc).__name__}: {str(exc)[:120]})*"

    if not report_md:
        report_md = _fallback_rule_report(summary)

    return store.save_report(
        window_hours=hours,
        events_analyzed=int(summary.get("total_events", 0)),
        sessions_analyzed=int(summary.get("unique_sessions", 0)),
        pain_events_count=int(summary.get("pain_events", 0)),
        model_used=used_model,
        summary_dict=summary,
        report_md=report_md,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="QwenDive Telemetry Pain-Point Miner")
    ap.add_argument("--telemetry-dir", default=os.environ.get("QWENDIVE_TELEMETRY_DIR", "./data/telemetry"))
    ap.add_argument("--import-log", default="", help="Optional gateway stdout log path to backfill first")
    ap.add_argument("--hours", type=float, default=24.0, help="Lookback window in hours (default 24)")
    ap.add_argument("--vlm-url", default="", help="OpenAI-compatible LLM endpoint")
    ap.add_argument("--model", default="", help="LLM model name")
    ap.add_argument("--no-llm", action="store_true", help="Skip LLM call and output rule-based report only")
    args = ap.parse_args(argv)

    store = TelemetryStore(enabled=True, base_dir=args.telemetry_dir)
    if args.import_log:
        n = store.import_gateway_log(args.import_log)
        print(f"[IMPORT] Imported/checked {n} lines from {args.import_log}", flush=True)

    if args.no_llm:
        s = store.summary(hours=args.hours)
        print(_fallback_rule_report(s))
        return 0

    rep = mine_pain_points(store, hours=args.hours, vlm_url=args.vlm_url, model_name=args.model)
    print(f"=== Report #{rep['id']} ({rep['created_str']} | model={rep['model_used']}) ===\n")
    print(rep["report_md"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
