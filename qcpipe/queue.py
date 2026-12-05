"""The fix-request queue file: open[] and resolved[] lists with role-checked transitions.

Writes are atomic (temp file + rename) and the previous file is copied to
``<name>.bak-YYYYMMDD-HHMM`` first. Resolved items never come back; a failed
re-check reopens the item in open[].
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile

from . import models


class PermissionDenied(PermissionError):
    pass


class Queue:
    def __init__(self, path: str, owners=models.DEFAULT_OWNERS):
        self.path = path
        self.owners = tuple(owners)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.data = json.load(fh)
        else:
            self.data = {"schema": models.SCHEMA, "open": [], "resolved": []}
        self.data.setdefault("open", [])
        self.data.setdefault("resolved", [])

    # -- persistence ---------------------------------------------------------
    def save(self, now: dt.datetime | None = None) -> None:
        now = now or dt.datetime.now().astimezone()
        if os.path.exists(self.path):
            shutil.copy2(self.path, f"{self.path}.bak-{now.strftime('%Y%m%d-%H%M')}")
        folder = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".queue-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, self.path)

    # -- lookups -------------------------------------------------------------
    @property
    def open(self) -> list[dict]:
        return self.data["open"]

    @property
    def resolved(self) -> list[dict]:
        return self.data["resolved"]

    def get(self, item_id: str) -> dict:
        for it in self.open:
            if it["id"] == item_id:
                return it
        raise KeyError(item_id)

    def validate(self) -> list[str]:
        problems = []
        for it in self.open + self.resolved:
            for p in models.validate_item(it, self.owners):
                problems.append(f"{it.get('id', '?')}: {p}")
        for it in self.open:
            if it.get("status") == "resolved":
                problems.append(f"{it['id']}: resolved item must live in resolved[]")
        return problems

    # -- QC agent ------------------------------------------------------------
    def add(self, item: dict, role: str) -> bool:
        """File a new item. Returns False if an equivalent open item exists."""
        if role != "qc":
            raise PermissionDenied("only the QC agent files items")
        problems = models.validate_item(item, self.owners)
        if problems:
            raise ValueError("; ".join(problems))
        for existing in self.open:
            if (existing["site"], existing["area"], sorted(existing["urls"]), existing["defect"]) == (
                item["site"], item["area"], sorted(item["urls"]), item["defect"]
            ):
                return False
        self.open.append(item)
        return True

    def close(self, item_id: str, role: str, now: dt.datetime, evidence: dict, note: str = "") -> dict:
        """Resolve an item. QC only, only from fixed_pending_verify, only with proof of a public check."""
        if role != "qc":
            raise PermissionDenied("only the QC agent can resolve items")
        item = self.get(item_id)
        if item["status"] != "fixed_pending_verify":
            raise ValueError("only fixed_pending_verify items can be resolved")
        if not (evidence.get("public_checked") and evidence.get("public_matches_origin")):
            raise ValueError("evidence must show the plain public URL passed and matches the origin")
        item.update(status="resolved", resolved_at=now.isoformat(timespec="seconds"),
                    resolved_by="qc-agent", resolve_note=note, evidence=evidence)
        self.open.remove(item)
        self.resolved.append(item)
        return item

    def reopen(self, item_id: str, role: str, now: dt.datetime, note: str) -> dict:
        if role != "qc":
            raise PermissionDenied("only the QC agent reopens items")
        item = self.get(item_id)
        item["status"] = "open"
        item.setdefault("recheck_notes", []).append({"at": now.isoformat(timespec="seconds"), "note": note})
        return item

    # -- fixer agent ---------------------------------------------------------
    def mark_fixed(self, item_id: str, role: str, now: dt.datetime, fix_note: str,
                   verify_urls: list[str], purge_urls: list[str] | None = None, fixed_by: str = "fixer-agent") -> dict:
        if role != "fixer":
            raise PermissionDenied("only a fixer agent can mark an item fixed")
        item = self.get(item_id)
        if item["status"] == "resolved":
            raise PermissionDenied("fixers can never resolve items")
        item.update(status="fixed_pending_verify", fixed_at=now.isoformat(timespec="seconds"),
                    fixed_by=fixed_by, fix_note=fix_note, verify_urls=verify_urls,
                    purge_urls_for_ops=purge_urls or [])
        return item

    # -- escalation ----------------------------------------------------------
    def stale_blocking(self, now: dt.datetime, hours: float = models.ESCALATE_AFTER_HOURS) -> list[dict]:
        """Open blocking items older than ``hours``, oldest first. Never silent."""
        out = [it for it in self.open
               if it["blocking"] and it["status"] == "open" and models.age_hours(it, now) > hours]
        return sorted(out, key=lambda it: it["filed_at"])
