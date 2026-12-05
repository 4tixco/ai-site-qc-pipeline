"""Batching rules, as code.

* At most MAX_ROUNDS_PER_DAY fix rounds a day: the overnight ship plus one optional daytime batch.
* Only real breakage is fixed immediately, outside a batch.
* Non-blocking items (softs, nits) are held and bundled into ONE item per owner for the next batch.
* Each batch produces one combined, de-duplicated exact-URL purge list and one QC request.
"""
from __future__ import annotations

MAX_ROUNDS_PER_DAY = 2

# Areas / defect kinds that count as real breakage and skip the batch.
IMMEDIATE_KINDS = {"page-error", "http-5xx", "wrong-image", "broken-checkout", "past-dates-on-hard-surface"}


def is_immediate(item: dict) -> bool:
    return bool(item.get("blocking")) and item.get("kind") in IMMEDIATE_KINDS


def rounds_left(rounds_done_today: int) -> int:
    return max(0, MAX_ROUNDS_PER_DAY - rounds_done_today)


def plan_round(open_items: list[dict], rounds_done_today: int = 0) -> dict:
    """Split open items into: fix now, fix in this batch (if a round is left), and held softs."""
    immediate, batch, held = [], [], []
    for it in open_items:
        if it["status"] != "open":
            continue
        if is_immediate(it):
            immediate.append(it)
        elif it["blocking"]:
            batch.append(it)
        else:
            held.append(it)
    if rounds_left(rounds_done_today) == 0:
        held = held + batch  # no round left today: wait for the next overnight ship
        batch = []
    return {"immediate": immediate, "batch": batch, "held_softs": bundle_softs(held)}


def bundle_softs(items: list[dict]) -> list[dict]:
    """One bundled soft per owner, so softs never become a stream of one-item rounds."""
    by_owner: dict[str, list[dict]] = {}
    for it in items:
        by_owner.setdefault(it["owner"], []).append(it)
    return [
        {"owner": owner, "count": len(rows), "ids": [r["id"] for r in rows],
         "summary": "; ".join(r["defect"] for r in rows)}
        for owner, rows in sorted(by_owner.items())
    ]


def combined_purge_list(items: list[dict]) -> list[str]:
    """One exact-URL list for the whole batch (plain URLs, de-duplicated, stable order)."""
    seen, out = set(), []
    for it in items:
        for url in it.get("purge_urls_for_ops", []) or []:
            if "?" in url or url in seen:
                continue
            seen.add(url)
            out.append(url)
    return out
