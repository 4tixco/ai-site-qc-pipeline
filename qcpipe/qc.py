"""The QC agent's core: check public pages against the origin, file items, verify fixes, escalate."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from urllib.parse import urlparse

from . import checks, compare, models
from .fetcher import make_source
from .queue import Queue

DEFAULT_ROUTING = {"dates": "dated-content", "images": "content-art", "copy": "content-art",
                   "structured-data": "dated-content", "markup": "layout", "cache": "dated-content"}


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["_dir"] = os.path.dirname(os.path.abspath(path))
    cfg.setdefault("owner_routing", DEFAULT_ROUTING)
    cfg.setdefault("rate_limit_per_sec", 2)
    return cfg


def site_url(site: dict, path: str) -> str:
    """Public URL for a path. ``url_base`` names the public host for folder-backed (offline) sites."""
    return (site.get("url_base") or site["public_base"]).rstrip("/") + path


def to_path(site: dict, url: str) -> str:
    base = (site.get("url_base") or site["public_base"]).rstrip("/")
    return (url[len(base):] or "/") if url.startswith(base) else (urlparse(url).path or "/")


def _base(cfg: dict, value: str) -> str:
    return value if value.startswith("http") else os.path.join(cfg["_dir"], value)


def sources(cfg: dict, site: dict):
    kw = {"rate": float(cfg["rate_limit_per_sec"])}
    pub = make_source(_base(cfg, site["public_base"]), **({} if not site["public_base"].startswith("http") else kw))
    org = make_source(_base(cfg, site["origin_base"]), **({} if not site["origin_base"].startswith("http") else kw))
    return pub, org


def check_site(cfg: dict, site: dict, today: dt.date, only_paths: list[str] | None = None) -> dict:
    """Check every configured path of one site. Plain URLs only; one request at a time."""
    pub, org = sources(cfg, site)
    pages = []
    for path in only_paths or site["paths"]:
        p, o = pub.get(path), org.get(path)
        findings = checks.check_page(p.text, today=today, cfg=cfg, status=p.status)
        cmp = {"match": None}
        if p.status == 200 and o.status == 200:
            cmp = compare.compare(p.text, o.text, cfg.get("strip_patterns"))
            if not cmp["match"]:
                findings.append(checks.finding(
                    "public-differs-from-origin", "cache", "hard",
                    "public (CDN edge) copy differs from origin: the edge is stale, purge needed"))
        elif o.status != 200:
            findings.append(checks.finding("origin-unavailable", "markup", "soft", f"origin returned {o.status}"))
        if p.status == 200:
            for src in list(dict.fromkeys(re.findall(r'<img\b[^>]*\bsrc="(/[^"]+)"', p.text)))[: int(cfg.get("max_images_per_page", 12))]:
                img = pub.get(src)
                tile = bool(re.search(r'<img\b[^>]*class="[^"]*\btile\b[^"]*"[^>]*src="' + re.escape(src), p.text)
                            or re.search(r'<img\b[^>]*src="' + re.escape(src) + r'"[^>]*class="[^"]*\btile\b', p.text))
                if img.status != 200:
                    findings.append(checks.finding("image-missing", "images", "hard", f"{src}: HTTP {img.status}"))
                else:
                    findings += checks.check_image(img.body, src, square_required=tile)
        for f in findings:
            f["url"] = site_url(site, path)
        pages.append({"path": path, "status": p.status, "cache": p.cache, "compare": cmp, "findings": findings})
    return {"site": site["name"], "pages": pages}


def run(cfg: dict, today: dt.date) -> list[dict]:
    return [check_site(cfg, s, today) for s in cfg["sites"]]


def all_findings(reports: list[dict]) -> list[dict]:
    return [dict(f, site=r["site"]) for r in reports for p in r["pages"] for f in p["findings"]]


def file_requests(cfg: dict, reports: list[dict], queue: Queue, now: dt.datetime) -> list[dict]:
    """Turn findings into open fix requests (one per site+area+severity, not one per page row)."""
    grouped: dict[tuple, list[dict]] = {}
    for f in all_findings(reports):
        grouped.setdefault((f["site"], f["area"], f["severity"]), []).append(f)
    filed = []
    for (site, area, severity), rows in sorted(grouped.items()):
        owner = cfg["owner_routing"].get(area, models.DEFAULT_OWNERS[0])
        urls = sorted({r["url"] for r in rows})
        defect = "; ".join(sorted({r["message"] for r in rows}))[:500]
        item = models.make_item(
            now=now, slug=re.sub(r"[^a-z0-9]+", "-", f"{site}-{area}-{severity}".lower()).strip("-"),
            site=site, severity=severity, owner=owner, area=area, urls=urls, defect=defect,
            fix=f"Fix on the origin, verify on the plain public URL, then mark fixed_pending_verify. Checks: {sorted({r['check'] for r in rows})}",
            kind=cfg.get("kinds", {}).get(rows[0]["check"]),
        )
        if item["kind"] is None:
            del item["kind"]
        if queue.add(item, role="qc"):
            filed.append(item)
    return filed


def verify_fixed(cfg: dict, queue: Queue, today: dt.date, now: dt.datetime) -> list[dict]:
    """Re-check fixed_pending_verify items on the plain public URL. Pass + origin match = resolved; fail = reopened."""
    results = []
    sites = {s["name"]: s for s in cfg["sites"]}
    for item in [i for i in queue.open if i["status"] == "fixed_pending_verify"]:
        site = sites[item["site"]]
        paths = [to_path(site, u) for u in item["verify_urls"]]
        rep = check_site(cfg, site, today, only_paths=paths)
        hard = [f for p in rep["pages"] for f in p["findings"] if f["severity"] == "hard" and f["area"] == item["area"]]
        matches = all(p["compare"].get("match") for p in rep["pages"])
        if not hard and matches:
            queue.close(item["id"], "qc", now, {"public_checked": True, "public_matches_origin": True,
                                                "checked_at": now.isoformat(timespec="seconds"), "urls": item["verify_urls"]},
                        note="plain public URL passed and matches origin")
            results.append({"id": item["id"], "result": "resolved"})
        else:
            reason = "; ".join(f["message"] for f in hard) or "public copy differs from origin (stale edge: purge)"
            queue.reopen(item["id"], "qc", now, reason)
            results.append({"id": item["id"], "result": "reopened", "reason": reason})
    return results


def escalation(queue: Queue, now: dt.datetime) -> list[dict]:
    return [{"id": it["id"], "owner": it["owner"], "age_hours": round(models.age_hours(it, now), 1), "site": it["site"]}
            for it in queue.stale_blocking(now)]
