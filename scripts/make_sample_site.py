#!/usr/bin/env python3
"""Generate the SAMPLE sites used by the quickstart and the tests.

Everything here is invented: "Sample City Arena", the acts, the dates and the URLs.
Two sites are written under examples/sample-site/:

  clean/     origin and public copies agree (the public copy carries a CDN-injected beacon,
             which the comparison ignores). The QC check passes.
  defects/   the public copy is stale and carries on purpose: a past date, an impossible year,
             an out-of-order list, two <h1>s, FAQ markup that disagrees with its JSON-LD, an
             ItemList count mismatch, a banned claim, a letterboxed tile and a non-square tile.
             The origin copy is the corrected version.

Images are generated (PNG, standard library only), so no binary files live in the repo.
"""
import json
import os
import random
import struct
import sys
import zlib

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", "sample-site")


def png(path, w, h, bars=0, seed=1):
    rnd = random.Random(seed)
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        black = bars and (y < bars or y >= h - bars)
        for x in range(w):
            if black:
                raw += b"\x05\x05\x05"
            else:
                raw += bytes((60 + (x * 3 + rnd.randint(0, 90)) % 150, 50 + (y * 3 + rnd.randint(0, 90)) % 160, 80 + rnd.randint(0, 120)))
    def chunk(kind, body):
        c = struct.pack(">I", len(body)) + kind + body
        return c + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def event_row(ev):
    return (f'<li class="ev" data-date="{ev["date"]}"><b>{ev["label"]}</b> <span>{ev["title"]}</span> '
            f'<a href="https://shop.example.test/tickets/{ev["id"]}/{ev["slug"]}/">Buy tickets</a></li>')


def page(events, faq_visible, faq_ld, item_count, h1_count=1, extra_copy="", tiles=(), beacon=False):
    ld_graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": "Sample Venue Tickets", "url": "https://sample.test/"},
        {"@type": "ItemList", "numberOfItems": item_count,
         "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": f"https://shop.example.test/tickets/{e['id']}/{e['slug']}/"}
                             for i, e in enumerate(events)][:item_count]}]}
    ld_faq = {"@context": "https://schema.org", "@type": "FAQPage",
              "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq_ld]}
    h1 = "".join(f"<h1>Sample City Arena tickets{'' if i == 0 else ' (again)'}</h1>" for i in range(h1_count))
    tile_html = "".join(f'<img class="tile" src="{t}" alt="Sample act tile" width="160" height="160">' for t in tiles)
    faq_html = "".join(f"<details><summary>{q}</summary><p>{a}</p></details>" for q, a in faq_visible)
    inject = '<script defer src="/cdn-cgi/scripts/beacon.min.js" data-cf-beacon=\'{"token":"sample"}\'></script>' if beacon else ""
    return f'''<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>Sample City Arena Tickets</title>
<script type="application/ld+json">{json.dumps(ld_graph)}</script>
<script type="application/ld+json">{json.dumps(ld_faq)}</script>
{inject}</head>
<body>
{h1}
<p>Independent resale guide. SAMPLE DATA. {extra_copy}</p>
<div class="tiles">{tile_html}</div>
<ul class="events">{"".join(event_row(e) for e in events)}</ul>
<section id="faq"><h2>FAQ</h2>{faq_html}</section>
</body></html>
'''


GOOD = [
    {"id": 1001, "date": "2026-12-12", "label": "Sat, Dec 12", "title": "The Sample Band", "slug": "the-sample-band-sat-dec-12-2026"},
    {"id": 1002, "date": "2026-12-19", "label": "Sat, Dec 19", "title": "Demo Family Circus", "slug": "demo-family-circus-sat-dec-19-2026"},
    {"id": 1003, "date": "2027-02-06", "label": "Sat, Feb 6, 2027", "title": "Fictional Strings Orchestra", "slug": "fictional-strings-orchestra-sat-feb-6-2027"},
]
FAQ = [("Is this the venue's own site?", "No. It is an independent resale guide with sample data."),
       ("Can prices be above face value?", "Yes. Sellers set prices and the total is shown before checkout.")]


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    good = page(GOOD, FAQ, FAQ, 3, tiles=["/images/tile-good.png"])
    # clean: origin == public (public additionally has a CDN-injected beacon)
    for side in ("origin", "public"):
        d = os.path.join(ROOT, "clean", side)
        write(os.path.join(d, "index.html"), page(GOOD, FAQ, FAQ, 3, tiles=["/images/tile-good.png"], beacon=(side == "public")))
        png(os.path.join(d, "images", "tile-good.png"), 160, 160, seed=7)
    # defects: origin is the corrected page, public is the stale/defective edge copy
    d = os.path.join(ROOT, "defects", "origin")
    write(os.path.join(d, "index.html"), good)
    png(os.path.join(d, "images", "tile-good.png"), 160, 160, seed=7)
    stale_events = [
        {"id": 900, "date": "2026-11-20", "label": "Fri, Nov 20", "title": "Last Month's Show", "slug": "last-months-show-fri-nov-20-2026"},
        GOOD[1], GOOD[0],  # out of order
        {"id": 999, "date": "2077-01-01", "label": "Sat, Jan 1, 2077", "title": "Postponed Show", "slug": "postponed-show-sat-jan-1-2077"},
    ]
    faq_ld = [FAQ[0], ("Can prices be above face value?", "Yes. Prices are the cheapest around.")]
    d = os.path.join(ROOT, "defects", "public")
    write(os.path.join(d, "index.html"), page(stale_events, FAQ, faq_ld, 3, h1_count=2,
                                              extra_copy="Get the cheapest tickets here.",
                                              tiles=["/images/tile-letterbox.png", "/images/tile-wide.png"]))
    png(os.path.join(d, "images", "tile-letterbox.png"), 160, 160, bars=32, seed=3)
    png(os.path.join(d, "images", "tile-wide.png"), 160, 90, seed=5)
    print("sample sites written under", ROOT)


if __name__ == "__main__":
    sys.exit(main())
