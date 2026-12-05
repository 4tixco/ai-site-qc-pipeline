"""Public (CDN edge) vs origin comparison.

An origin copy that is right while the public copy is stale is a FAIL: buyers see the edge.
CDN-injected markup (analytics beacons, font-face blocks) is stripped before comparing, so only
real content differences count: visible text, link set and JSON-LD.
"""
from __future__ import annotations

import html
import json
import re

DEFAULT_STRIP = [
    r"<script[^>]*cloudflareinsights[^>]*>.*?</script>",
    r"<script[^>]*/cdn-cgi/[^>]*>.*?</script>",
    r"<style[^>]*data-cdn[^>]*>.*?</style>",
]
LD_RE = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def normalize(page: str, strip: list[str] | None = None) -> str:
    for pat in (strip if strip is not None else DEFAULT_STRIP):
        page = re.sub(pat, "", page, flags=re.S | re.I)
    return page


def visible_text(page: str) -> str:
    page = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def jsonld(page: str) -> list:
    out = []
    for block in LD_RE.findall(page):
        try:
            out.append(json.loads(block.replace("<\\/", "</")))
        except json.JSONDecodeError:
            out.append({"_unparseable": True})
    return out


def compare(public_html: str, origin_html: str, strip: list[str] | None = None) -> dict:
    a, b = normalize(public_html, strip), normalize(origin_html, strip)
    hrefs = lambda s: set(re.findall(r'href="([^"]+)"', s))  # noqa: E731
    return {
        "text_equal": visible_text(a) == visible_text(b),
        "jsonld_equal": jsonld(a) == jsonld(b),
        "hrefs_only_public": sorted(hrefs(a) - hrefs(b)),
        "hrefs_only_origin": sorted(hrefs(b) - hrefs(a)),
        "match": visible_text(a) == visible_text(b) and jsonld(a) == jsonld(b) and hrefs(a) == hrefs(b),
    }
