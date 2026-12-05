"""Preflight for builder / fixer agents. Run it FIRST, before any new ship.

It answers three questions:
  1. Which open items does this owner have to fix (older than FIX_AFTER_HOURS)?
  2. Is a shipper-caused HARD item older than 24h? Then NO new pack may start until it is fixed.
  3. Is the QC status file fresh, and are staged batches waiting to be folded in?

Exit codes: 0 = clear to ship, 2 = gate closed (fix first).
"""
from __future__ import annotations

import datetime as dt
import glob
import os

from . import models, status
from .queue import Queue

FIX_AFTER_HOURS = 12
SHIPPER_GATE_HOURS = 24


def run(queue_path: str, owner: str | None, now: dt.datetime, status_path: str | None = None,
        staged_dir: str | None = None) -> dict:
    q = Queue(queue_path)
    mine = [it for it in q.open if it["status"] == "open" and (owner is None or it["owner"] == owner)]
    must_fix = [it for it in mine if models.age_hours(it, now) > FIX_AFTER_HOURS]
    awaiting = [it for it in q.open if it["status"] == "fixed_pending_verify" and (owner is None or it["owner"] == owner)]
    gate = [it for it in mine if it["blocking"] and it.get("caused_by") == "template"
            and models.age_hours(it, now) > SHIPPER_GATE_HOURS]
    report = {
        "owner": owner,
        "must_fix": [it["id"] for it in must_fix],
        "awaiting_qc_verification": [it["id"] for it in awaiting],
        "gate_blockers": [it["id"] for it in gate],
        "clear_to_ship": not gate,
        "queue_problems": q.validate(),
    }
    if status_path:
        report["status_file"] = {k: v for k, v in status.read_status(status_path, now).items() if k != "status"}
    if staged_dir:
        report["staged_batches"] = sorted(
            os.path.basename(p) for p in glob.glob(os.path.join(staged_dir, "*.md"))
            if not os.path.exists(p + ".done") and not p.endswith(".done")
        )
    return report
