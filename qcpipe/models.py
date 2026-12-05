"""Fix-request model: fields, validation and lifecycle constants.

Lifecycle
---------
    open  ->  fixed_pending_verify  ->  resolved
      ^______________|  (QC verification failed: back to open with a note)

* The QC agent files items (``open``).
* The fixer agent ships a fix and sets ``fixed_pending_verify``. Fixers can never resolve.
* Only the QC agent resolves an item, and only after the plain public URL passes the
  checks AND matches a fresh copy from the origin.
"""
from __future__ import annotations

import datetime as dt
import re

SCHEMA = "fix-requests/v1"
STATUSES = ("open", "fixed_pending_verify", "resolved")
SEVERITIES = ("hard", "soft")
DEFAULT_OWNERS = ("dated-content", "content-art", "layout")
ESCALATE_AFTER_HOURS = 24
REQUIRED = ("id", "filed_at", "filed_by", "severity", "blocking", "status", "owner", "site", "urls", "area", "defect", "fix")
ID_RE = re.compile(r"^qc-\d{8}-\d{4}-[a-z0-9]+(-[a-z0-9]+)*$")


def parse_ts(value: str) -> dt.datetime:
    ts = dt.datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError(f"timestamp needs a UTC offset: {value!r}")
    return ts


def age_hours(item: dict, now: dt.datetime) -> float:
    return (now - parse_ts(item["filed_at"])).total_seconds() / 3600.0


def validate_item(item: dict, owners: tuple[str, ...] | list[str] = DEFAULT_OWNERS) -> list[str]:
    """Return a list of problems (empty list = valid)."""
    bad = []
    for key in REQUIRED:
        if key not in item:
            bad.append(f"missing field: {key}")
    if bad:
        return bad
    if not ID_RE.match(item["id"]):
        bad.append("id must look like qc-YYYYMMDD-HHMM-<slug>")
    if item["severity"] not in SEVERITIES:
        bad.append(f"severity must be one of {SEVERITIES}")
    if item["status"] not in STATUSES:
        bad.append(f"status must be one of {STATUSES}")
    if item["owner"] not in owners:
        bad.append(f"owner must be one of {tuple(owners)}")
    if item["blocking"] != (item["severity"] == "hard"):
        bad.append("blocking must be true exactly when severity is hard")
    if not isinstance(item["urls"], list) or not item["urls"]:
        bad.append("urls must be a non-empty list")
    try:
        parse_ts(item["filed_at"])
    except ValueError as ex:
        bad.append(str(ex))
    if item["status"] == "fixed_pending_verify":
        for key in ("fixed_at", "fixed_by", "fix_note", "verify_urls"):
            if not item.get(key):
                bad.append(f"fixed_pending_verify needs {key}")
    if item["status"] == "resolved":
        for key in ("resolved_at", "resolved_by", "evidence"):
            if not item.get(key):
                bad.append(f"resolved needs {key}")
    return bad


def make_item(*, now: dt.datetime, slug: str, site: str, severity: str, owner: str, area: str,
              urls: list[str], defect: str, fix: str, filed_by: str = "qc-agent", **extra) -> dict:
    item = {
        "id": f"qc-{now.strftime('%Y%m%d-%H%M')}-{slug}",
        "filed_at": now.isoformat(timespec="seconds"),
        "filed_by": filed_by,
        "severity": severity,
        "blocking": severity == "hard",
        "status": "open",
        "owner": owner,
        "site": site,
        "area": area,
        "urls": urls,
        "defect": defect,
        "fix": fix,
    }
    item.update(extra)
    return item
