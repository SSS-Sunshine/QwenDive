#!/usr/bin/env python3
"""CLI tool to issue, batch-create, list, and revoke QwenDive multi-user beta invite codes.

Examples:
    python -m server.beta_admin create --user alice --days 7 --daily-quota 300 --rpm 30
    python -m server.beta_admin batch --prefix beta --count 10 --days 7
    python -m server.beta_admin list
    python -m server.beta_admin revoke alice
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

if __package__:
    from .access_control import AccessController
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server.access_control import AccessController

ROOT = Path(__file__).resolve().parents[1]


def _default_invite_file() -> Path:
    raw = os.environ.get("QWENDIVE_INVITE_FILE", "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (ROOT / p)
    return ROOT / "invites.json"


def _fmt_exp(ts: float) -> str:
    if not ts or ts <= 0:
        return "永久"
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="QwenDive Multi-User Beta Invite Code Manager")
    ap.add_argument("--file", default=str(_default_invite_file()), help="Path to invites.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="Create a single tester invite code")
    p_create.add_argument("--user", required=True, help="Tester display label / username (e.g. alice)")
    p_create.add_argument("--user-id", default="", help="Optional stable user_id slug")
    p_create.add_argument("--days", type=float, default=7.0, help="Valid days (0 = never expires)")
    p_create.add_argument("--max-sessions", type=int, default=2, help="Max concurrent client sessions")
    p_create.add_argument("--max-lanes", type=int, default=4, help="Max parallel VLM lanes (1..8)")
    p_create.add_argument("--rpm", type=int, default=30, help="Max VLM requests per minute (0 = unlimited)")
    p_create.add_argument("--daily-quota", type=int, default=300, help="Max VLM requests per day (0 = unlimited)")
    p_create.add_argument("--note", default="", help="Optional note")
    p_create.add_argument("--prefix", default="qd-beta", help="Invite code prefix")
    p_create.add_argument("--json", action="store_true", help="Output JSON")

    p_batch = sub.add_parser("batch", help="Batch-create N invite codes for a beta wave")
    p_batch.add_argument("--prefix", default="beta", help="Tester label prefix (e.g. beta -> beta-01..beta-10)")
    p_batch.add_argument("--count", type=int, default=5, help="Number of invite codes to create")
    p_batch.add_argument("--start", type=int, default=1, help="Starting index")
    p_batch.add_argument("--days", type=float, default=7.0, help="Valid days (0 = never expires)")
    p_batch.add_argument("--max-sessions", type=int, default=2)
    p_batch.add_argument("--max-lanes", type=int, default=4)
    p_batch.add_argument("--rpm", type=int, default=30)
    p_batch.add_argument("--daily-quota", type=int, default=300)
    p_batch.add_argument("--note", default="内测尝鲜", help="Optional note")
    p_batch.add_argument("--json", action="store_true", help="Output JSON")

    p_list = sub.add_parser("list", help="List all invite codes")
    p_list.add_argument("--mask", action="store_true", help="Mask invite codes in output")
    p_list.add_argument("--json", action="store_true", help="Output JSON")

    p_rev = sub.add_parser("revoke", help="Revoke an invite by exact code, user_id, or label")
    p_rev.add_argument("target", help="Exact code, user_id, or label to revoke")

    args = ap.parse_args(argv)
    ac = AccessController(invite_file=Path(args.file))

    if args.cmd == "create":
        rec = ac.create_invite(
            label=args.user,
            user_id=args.user_id,
            days=args.days,
            max_sessions=args.max_sessions,
            max_lanes=args.max_lanes,
            rpm_limit=args.rpm,
            daily_quota=args.daily_quota,
            note=args.note,
            prefix=args.prefix,
        )
        if args.json:
            print(json.dumps(rec, ensure_ascii=False, indent=2))
        else:
            print(f"[OK] 已创建体验码 -> {args.file}")
            print(f"  用户   : {rec['label']} ({rec['user_id']})")
            print(f"  体验码 : {rec['code']}")
            print(f"  有效期 : {_fmt_exp(rec['expires_at'])}")
            print(f"  配额   : {rec['daily_quota']} 次/天 · {rec['rpm_limit']} 次/分 · {rec['max_sessions']} 设备 · {rec['max_lanes']} 路并发")
        return 0

    if args.cmd == "batch":
        created = []
        for idx in range(args.start, args.start + max(1, args.count)):
            lbl = f"{args.prefix}-{idx:02d}"
            rec = ac.create_invite(
                label=lbl,
                user_id=lbl.lower(),
                days=args.days,
                max_sessions=args.max_sessions,
                max_lanes=args.max_lanes,
                rpm_limit=args.rpm,
                daily_quota=args.daily_quota,
                note=args.note,
                prefix=f"qd-{args.prefix}",
            )
            created.append(rec)
        if args.json:
            print(json.dumps(created, ensure_ascii=False, indent=2))
        else:
            print(f"[OK] 已批量生成 {len(created)} 个体验码 -> {args.file}")
            print(f"{'用户':<12} {'体验码':<32} {'有效期':<18} {'额度/天'}")
            print("-" * 74)
            for r in created:
                print(f"{r['label']:<12} {r['code']:<32} {_fmt_exp(r['expires_at']):<18} {r['daily_quota']}")
        return 0

    if args.cmd == "list":
        rows = ac.list_invites(mask_codes=args.mask)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        elif not rows:
            print(f"(暂无体验码: {args.file})")
        else:
            print(f"{'状态':<6} {'用户':<12} {'体验码':<32} {'有效期':<18} {'额度/天'}")
            print("-" * 82)
            for r in rows:
                st = "停用" if not r["enabled"] else ("过期" if r["expired"] else "有效")
                print(f"{st:<6} {r['label']:<12} {r['code']:<32} {_fmt_exp(r['expires_at']):<18} {r['daily_quota']}")
        return 0

    if args.cmd == "revoke":
        n = ac.revoke_invite(args.target)
        if n:
            print(f"[OK] 已停用 {n} 个体验码（匹配：{args.target}）")
            return 0
        print(f"[MISS] 未找到有效体验码：{args.target}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
