"""Page checks. Each finding: {check, area, severity, message}.

Areas map to fix-request owners through config ``owner_routing``:
  dates, structured-data, images, copy, markup, cache.
Severity HARD blocks (a buyer would see a defect); SOFT is held for the next batch.
"""
from __future__ import annotations

import datetime as dt
import html
import re

from . import compare, images

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
SLUG_DATE = re.compile(r"-([a-z]{3})-(\d{1,2})-(20\d\d)-")


def finding(check, area, severity, message):
    return {"check": check, "area": area, "severity": severity, "message": message}


def event_dates(page: str) -> list[dt.date]:
    """All event dates on the page: data-date attributes, JSON-LD startDate and ticket-slug dates (year-aware)."""
    found = [dt.date.fromisoformat(d) for d in re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"', page)]
    for ld in compare.jsonld(page):
        stack = [ld]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                if isinstance(node.get("startDate"), str):
                    try:
                        found.append(dt.date.fromisoformat(node["startDate"][:10]))
                    except ValueError:
                        pass
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
    for mon, day, year in SLUG_DATE.findall(page):
        try:
            found.append(dt.date(int(year), MONTHS[mon], int(day)))
        except (KeyError, ValueError):
            pass
    return found


def check_page(page: str, *, today: dt.date, cfg: dict, status: int = 200) -> list[dict]:
    out: list[dict] = []
    if status != 200:
        return [finding("http-status", "markup", "hard", f"HTTP {status}")]

    # structure
    if len(re.findall(r"<h1[ >]", page)) != 1:
        out.append(finding("single-h1", "markup", "hard", f"expected exactly one <h1>, found {len(re.findall(r'<h1[ >]', page))}"))
    if re.search(r"<\?php|\{\{\s*[a-z_]+\s*\}\}|Traceback \(most recent", page):
        out.append(finding("template-leak", "markup", "hard", "raw template or script text on the page"))

    # JSON-LD + FAQ parity
    blocks = compare.LD_RE.findall(page)
    docs = compare.jsonld(page)
    if any(d.get("_unparseable") for d in docs):
        out.append(finding("jsonld-parse", "structured-data", "hard", "a JSON-LD block does not parse"))
    faq = next((d for d in docs if d.get("@type") == "FAQPage"), None)
    visible = [(html.unescape(a), html.unescape(b)) for a, b in
               re.findall(r"<details><summary>(.*?)</summary><p>(.*?)</p></details>", page, re.S)]
    if faq:
        ld_pairs = [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]]
        if ld_pairs != visible:
            out.append(finding("faq-parity", "structured-data", "hard",
                               f"visible FAQ ({len(visible)}) does not match FAQPage JSON-LD ({len(ld_pairs)})"))
    elif visible:
        out.append(finding("faq-parity", "structured-data", "hard", "visible FAQ has no FAQPage JSON-LD"))
    graph = next((d for d in docs if "@graph" in d), None)
    if graph:
        lst = next((x for x in graph["@graph"] if x.get("@type") == "ItemList"), None)
        if lst:
            pat = cfg.get("event_href_fragment", "/tickets/")
            hrefs = {h for h in re.findall(r'href="([^"]+)"', page) if pat in h}
            if lst.get("numberOfItems") != len(lst.get("itemListElement", [])) or len(hrefs) != lst.get("numberOfItems"):
                out.append(finding("itemlist-count", "structured-data", "hard",
                                   f"ItemList says {lst.get('numberOfItems')}, page links {len(hrefs)} event URLs"))

    # dates
    dates = event_dates(page)
    past = sorted({d for d in dates if d < today})
    if past:
        out.append(finding("past-dates", "dates", "hard", f"{len(past)} past date(s) shown as upcoming, oldest {past[0]}"))
    limit = today.year + int(cfg.get("max_future_years", 3))
    far = sorted({d for d in dates if d.year > limit})
    if far:
        out.append(finding("impossible-year", "dates", "hard", f"date more than {cfg.get('max_future_years', 3)} years out: {far[0]}"))
    cls = cfg.get("list_class", "events")
    for ul in re.findall(rf'<ul[^>]*class="[^"]*\b{re.escape(cls)}\b[^"]*"[^>]*>(.*?)</ul>', page, re.S):
        seq = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"', ul)
        if seq != sorted(seq):
            out.append(finding("sort-order", "dates", "hard", "event list is not in ascending date order"))
            break

    # banned claims (visible copy only)
    text = compare.visible_text(page)
    sev = cfg.get("banned_severity", "hard")
    for word in cfg.get("banned_claims", []):
        if re.search(r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])", text, re.I):
            out.append(finding("banned-claim", "copy", sev, f"banned claim in visible copy: {word!r}"))

    # image attributes
    for tag in re.findall(r"<img\b[^>]*>", page):
        src = re.search(r'src="([^"]+)"', tag)
        if src and src.group(1).startswith("http"):
            out.append(finding("hotlinked-image", "images", "soft", f"hot-linked image: {src.group(1)}"))
        if "alt=" not in tag:
            out.append(finding("image-alt", "images", "soft", "image without alt text"))
    return out


def check_image(data: bytes, name: str, square_required: bool = False) -> list[dict]:
    try:
        rep = images.frame_report(data)
    except ValueError as ex:
        return [finding("image-unreadable", "images", "soft", f"{name}: {ex}")]
    out = []
    if rep["letterboxed"]:
        out.append(finding("image-letterbox", "images", "hard", f"{name}: letterbox/pillarbox bars on {rep['bars']}"))
    elif rep["warning"]:
        out.append(finding("image-edge-warning", "images", "soft", f"{name}: one flat dark edge ({rep['bars'][0]})"))
    if square_required and rep["width"] != rep["height"]:
        out.append(finding("image-not-square", "images", "hard", f"{name}: tile is {rep['width']}x{rep['height']}, expected square"))
    return out
