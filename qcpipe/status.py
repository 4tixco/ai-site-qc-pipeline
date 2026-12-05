"""Status-file handoff: the builder writes it, the QC agent reads it.

The file *is* the handoff: the builder does not message QC. If the file is missing or
older than ``STALE_HOURS`` QC says so and still runs its full checklist.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil

from .models import parse_ts

SCHEMA = "pipeline-status/v1"
STALE_HOURS = 18
FIELDS = ("schema", "pass", "ran_at", "ok", "changed", "fixed", "blockers", "spot_checks", "qc_requested", "qc_summary")


def write_status(path: str, *, pass_name: str, now: dt.datetime, ok: bool, changed: list, fixed: list,
                 blockers: list, spot_checks: list, qc_summary: str) -> dict:
    status = {
        "schema": SCHEMA, "pass": pass_name, "ran_at": now.isoformat(timespec="seconds"), "ok": ok,
        "changed": changed, "fixed": fixed, "blockers": blockers, "spot_checks": spot_checks,
        "qc_requested": True, "qc_summary": qc_summary,
    }
    if os.path.exists(path):
        shutil.copy2(path, f"{path}.bak-{now.strftime('%Y%m%d-%H%M')}")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(status, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return status


def read_status(path: str, now: dt.datetime) -> dict:
    """Return {'state': 'fresh'|'stale'|'missing'|'invalid', 'age_hours': float|None, 'status': dict|None}."""
    if not os.path.exists(path):
        return {"state": "missing", "age_hours": None, "status": None}
    try:
        with open(path, encoding="utf-8") as fh:
            status = json.load(fh)
        missing = [f for f in FIELDS if f not in status]
        if missing or status["schema"] != SCHEMA:
            return {"state": "invalid", "age_hours": None, "status": status, "problems": missing}
        age = (now - parse_ts(status["ran_at"])).total_seconds() / 3600.0
    except (ValueError, json.JSONDecodeError) as ex:
        return {"state": "invalid", "age_hours": None, "status": None, "problems": [str(ex)]}
    return {"state": "stale" if age > STALE_HOURS else "fresh", "age_hours": round(age, 1), "status": status}
