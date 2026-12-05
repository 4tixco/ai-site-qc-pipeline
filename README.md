# ai-site-qc-pipeline

A small, dependency-free toolkit for running **daily QC on auto-generated event websites with a team of AI agents**. It holds the deterministic parts of the process: the fix-request queue and its lifecycle, the status-file handoff, a preflight gate, a site checker that compares what buyers see (the CDN edge) with the origin, and the batching and load-safety rules.

It is the QC half of a pair. The companion repo, [ticket-microsite-generator](https://github.com/4tixco/ticket-microsite-generator), builds the dated event pages; this repo checks them, files defects, and verifies fixes. Both are extracted from the pipeline that keeps the BuyTickets.com family of sites current every day.

## Built with Grok

An agent team runs this loop every day, built on Grok:

1. A **builder agent** rebuilds the day's pages and writes a status file describing what changed.
2. A **QC agent** reads that file, then checks the live public pages (not just the origin) against a long checklist: dates, listings, structured data, images, copy rules. It files every defect as a fix request with an owner and a severity.
3. **Fixer agents** work the items they own, back up, ship, check the public site, and mark the item `fixed_pending_verify`. They can never close an item.
4. An **ops agent** purges the CDN cache once per batch from one combined URL list, then asks QC to look again.
5. Only the QC agent closes a request, and only after the plain public URL passes and matches a fresh copy from the origin. Anything blocking that stays open more than 24 hours is escalated to a human with its age and owner.

Humans set the standards (what claims the copy may make, what must never ship) and approve production changes. The standards live in config and in the checks, so the agents cannot quietly drift from them. The code here is the deterministic core those agents call: it is what makes the loop auditable, testable, and safe to run unattended.

## Flow

```mermaid
flowchart TD
    B[Builder agent<br/>rebuild pages] -->|writes| S[(Status file<br/>pipeline-status/v1)]
    B -->|ships to origin| O[Origin]
    OPS[Ops agent<br/>one combined purge per batch] --> CDN[Public CDN edge]
    O --> CDN
    S -->|read first; stale after 18h| Q
    CDN -->|plain URLs, 2 req/s| Q{QC agent<br/>public vs origin checks}
    O -->|fresh copy| Q
    Q -->|files| FQ[(Fix-request queue<br/>open / resolved)]
    FQ -->|owner routing| F[Fixer agents]
    F -->|fixed_pending_verify| FQ
    F --> OPS
    Q -->|verify: pass + matches origin| R[resolved]
    Q -->|verify: fail| FQ
    FQ -->|blocking and open over 24h| H[Human escalation]
    P[Preflight gate] -.->|reads| FQ
    B -.->|runs first| P
```

Lifecycle of a fix request:

```
open  ->  fixed_pending_verify  ->  resolved   (QC only, after a passing public check that matches origin)
  ^________________|  verification failed: reopened with a note
```

## Quickstart

Requires Python 3.10+ and nothing else.

```bash
git clone https://github.com/4tixco/ai-site-qc-pipeline
cd ai-site-qc-pipeline

python3 scripts/make_sample_site.py        # writes the SAMPLE sites (and their images)
python3 -m unittest discover -s tests -v   # 24 tests

# QC the two sample sites (public vs origin). One is clean, one is full of defects.
python3 -m qcpipe --now 2026-12-05T06:00:00-07:00 check --config config/qc.sample.json
```

The clean site passes; the defects site fails with ten findings (two h1s, FAQ markup that disagrees with its JSON-LD, ItemList count, a past date, an impossible year, an unsorted list, a banned claim, a stale edge copy, a letterboxed tile and a non-square tile). `make demo` runs the whole loop below against a scratch copy of the sample queue.

```bash
N=2026-12-05T06:00:00-07:00
cp examples/queue/sample-queue.json /tmp/queue.json

python3 -m qcpipe --now $N preflight --queue /tmp/queue.json --owner dated-content \
        --status examples/status/sample-status.json     # exit 2: a shipper-caused HARD item is over 24h old
python3 -m qcpipe --now $N escalate  --queue /tmp/queue.json   # exit 3: lists blocking items open > 24h
python3 -m qcpipe --now $N plan      --queue /tmp/queue.json   # immediate / batch / held softs + purge list
python3 -m qcpipe --now $N verify --config config/qc.sample.json --queue /tmp/queue.json
python3 -m qcpipe --now $N check  --config config/qc.sample.json --file-to /tmp/queue.json   # file new items
```

Commands: `check`, `verify`, `preflight`, `escalate`, `plan`, `validate`, `mark-fixed`, `status-read`. Use `--now` to pin the clock in tests.

To point it at a real site, set `public_base` to the public URL and `origin_base` to a URL or a local folder that serves the origin's copy (see `_live_site_example` in `config/qc.sample.json`).

## What the QC checker looks at

| Check | Area | Severity |
| --- | --- | --- |
| HTTP status, raw template or script text on the page | markup | HARD |
| Exactly one `<h1>` | markup | HARD |
| JSON-LD parses; visible FAQ equals the `FAQPage` JSON-LD | structured-data | HARD |
| ItemList `numberOfItems` equals the event links on the page | structured-data | HARD |
| Past dates shown as upcoming (data attributes, JSON-LD `startDate`, ticket-URL slug dates, all year-aware) | dates | HARD |
| Dates more than N years out (postponed shows parked far in the future) | dates | HARD |
| Event lists in ascending date order | dates | HARD |
| **Public edge vs origin**: visible text, links and JSON-LD must match; CDN-injected markup is ignored | cache | HARD |
| Image letterbox / pillarbox bars (flat dark opposite edges), non-square tiles, missing images | images | HARD |
| One flat dark image edge, hot-linked images, missing alt text | images | SOFT |
| Banned claims list (configurable words and severity) | copy | HARD by default |

Image checks read PNG with no dependencies; install Pillow to read JPEG and WebP.

## Fix-request format

Schema: [`schemas/fix-request.schema.json`](schemas/fix-request.schema.json). Example item:

```json
{
  "id": "qc-20261203-0910-sample-defects-dates-hard",
  "filed_at": "2026-12-03T09:10:00-07:00",
  "filed_by": "qc-agent",
  "severity": "hard",
  "blocking": true,
  "status": "open",
  "owner": "dated-content",
  "site": "sample-defects",
  "area": "dates",
  "urls": ["https://sample-defects.test/"],
  "defect": "A show dated Nov 20 is still listed as upcoming.",
  "fix": "Rebuild the list from future-only inventory and drop past rows in the template."
}
```

Rules enforced in code (`qcpipe/queue.py`):

* `blocking` is true exactly when `severity` is `hard`.
* Every item has exactly one owner (`dated-content`, `content-art` or `layout`). QC sets it; fixers never re-tag.
* Only QC files and resolves items. Resolving needs `evidence` showing the plain public URL passed **and** matches the origin.
* Fixers set `fixed_pending_verify` with `fix_note` and `verify_urls`, and list `purge_urls_for_ops` so one purge covers the batch.
* The queue is written atomically and backed up (`.bak-YYYYMMDD-HHMM`) before every change.
* A blocking item open more than 24 hours is escalated by age and owner on every pass.

## Status-file handoff

The builder overwrites one JSON file at the end of each run ([`schemas/status.schema.json`](schemas/status.schema.json), sample in `examples/status/`). QC reads it first. Older than 18 hours, or missing: QC says so and still runs its full checklist. The builder does not message QC; the file is the handoff.

## Batching and load safety

* At most two fix rounds a day (overnight, plus one optional daytime batch). Softs are held and bundled one per owner. Only real breakage skips the batch.
* One combined purge list and one QC request per batch.
* The fetcher is strictly sequential, capped at about 2 requests a second, refuses any URL with a query string (no cache-bust sweeps), and records `cf-cache-status` and `age`. Freshness comes from comparing with the origin.

More detail: [`docs/ROLES.md`](docs/ROLES.md).

## Repository layout

```
qcpipe/       models, queue, status, preflight, batching, fetcher, images, compare, checks, qc, cli
schemas/      JSON Schemas for fix requests and the status file
config/       sample QC config (banned claims, owner routing, sites)
examples/     SAMPLE queue, status file and sample sites (invented data)
scripts/      make_sample_site.py
tests/        unit tests
docs/         roles, handoffs and rules
```

## License

MIT, see [LICENSE](LICENSE).
