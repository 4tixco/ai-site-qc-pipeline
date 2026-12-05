"""Command line:  python -m qcpipe <command> ..."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from . import batching, preflight, qc, status
from .queue import Queue


def _now(arg):
    return dt.datetime.fromisoformat(arg) if arg else dt.datetime.now().astimezone()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="qcpipe", description=__doc__)
    ap.add_argument("--now", help="override the clock, ISO time with UTC offset (testing)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="QC the configured sites (public vs origin) and print findings")
    c.add_argument("--config", required=True)
    c.add_argument("--file-to", help="queue file: file open fix requests for the findings")

    v = sub.add_parser("verify", help="re-check fixed_pending_verify items; QC resolves or reopens them")
    v.add_argument("--config", required=True)
    v.add_argument("--queue", required=True)

    p = sub.add_parser("preflight", help="builder/fixer preflight (exit 2 = gate closed)")
    p.add_argument("--queue", required=True)
    p.add_argument("--owner")
    p.add_argument("--status")
    p.add_argument("--staged")

    e = sub.add_parser("escalate", help="list blocking items open > 24h (exit 3 if any)")
    e.add_argument("--queue", required=True)

    q = sub.add_parser("validate", help="validate a queue file")
    q.add_argument("--queue", required=True)

    m = sub.add_parser("mark-fixed", help="fixer: mark an item fixed_pending_verify")
    m.add_argument("--queue", required=True)
    m.add_argument("--id", required=True)
    m.add_argument("--note", required=True)
    m.add_argument("--verify-url", action="append", required=True)
    m.add_argument("--purge-url", action="append", default=[])

    b = sub.add_parser("plan", help="batching plan: immediate / this batch / held softs, plus the purge list")
    b.add_argument("--queue", required=True)
    b.add_argument("--rounds-done", type=int, default=0)

    s = sub.add_parser("status-read", help="read the status-file handoff")
    s.add_argument("--status", required=True)

    a = ap.parse_args(argv)
    now = _now(a.now)
    today = now.date()
    dump = lambda obj: print(json.dumps(obj, indent=2, ensure_ascii=False))  # noqa: E731

    if a.cmd == "check":
        cfg = qc.load_config(a.config)
        reports = qc.run(cfg, today)
        found = qc.all_findings(reports)
        for f in found:
            print(f"{f['severity'].upper():4} {f['site']} {f['url']} [{f['check']}] {f['message']}")
        hard = sum(1 for f in found if f["severity"] == "hard")
        print(f"RESULT {'FAIL' if hard else ('PASS_WITH_SOFTS' if found else 'PASS')} (hard={hard}, soft={len(found) - hard})")
        if a.file_to:
            qu = Queue(a.file_to)
            filed = qc.file_requests(cfg, reports, qu, now)
            qu.save(now)
            print(f"filed {len(filed)} new fix request(s) -> {a.file_to}")
        return 1 if hard else 0
    if a.cmd == "verify":
        cfg = qc.load_config(a.config)
        qu = Queue(a.queue)
        res = qc.verify_fixed(cfg, qu, today, now)
        qu.save(now)
        dump(res)
        return 0
    if a.cmd == "preflight":
        rep = preflight.run(a.queue, a.owner, now, a.status, a.staged)
        dump(rep)
        return 0 if rep["clear_to_ship"] else 2
    if a.cmd == "escalate":
        rows = qc.escalation(Queue(a.queue), now)
        dump(rows)
        return 3 if rows else 0
    if a.cmd == "validate":
        problems = Queue(a.queue).validate()
        print("\n".join(problems) or "OK")
        return 1 if problems else 0
    if a.cmd == "mark-fixed":
        qu = Queue(a.queue)
        qu.mark_fixed(a.id, "fixer", now, a.note, a.verify_url, a.purge_url)
        qu.save(now)
        print("marked fixed_pending_verify:", a.id)
        return 0
    if a.cmd == "plan":
        qu = Queue(a.queue)
        plan = batching.plan_round(qu.open, a.rounds_done)
        plan["purge_list"] = batching.combined_purge_list(qu.open)
        for k in ("immediate", "batch"):
            plan[k] = [i["id"] for i in plan[k]]
        dump(plan)
        return 0
    if a.cmd == "status-read":
        dump(status.read_status(a.status, now))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
