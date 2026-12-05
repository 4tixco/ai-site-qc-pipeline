# Roles and handoffs

The pipeline has four roles. In production each is an AI agent with its own instructions and permissions; here they are modeled as plain roles so the rules can be tested.

| Role | Does | May NOT |
| --- | --- | --- |
| **Builder** | Rebuilds the daily pages, writes the status file at the end of a run, runs `preflight` first. | Message QC for the handoff (the file is the handoff). Start a new pack while a shipper-caused HARD item is over 24h old. |
| **QC** | Checks the **public** page against the **origin**, files fix requests, verifies fixes, escalates stale blockers. The only role that can resolve an item. | Fix things itself. Resolve without a passing plain-public-URL check that matches the origin. |
| **Fixer** | Works the open items it owns, backs up, ships, checks the public CDN, marks `fixed_pending_verify`. | Resolve items. Re-tag owners. |
| **Ops** | Turns the batch's `purge_urls_for_ops` into one combined purge list, purges the CDN, then asks QC to re-check. | Purge more than the exact listed URLs, or purge per fix. |

## Daily flow

1. Builder runs `qcpipe preflight`. If the gate is closed it fixes the old item first.
2. Builder ships and writes the status file.
3. Ops purges the batch's combined URL list (the companion generator repo has a `purge` helper).
4. QC reads the status file (if missing or older than 18h it says so and still runs the full checklist), runs `qcpipe check`, files items, and runs `qcpipe verify` on everything `fixed_pending_verify`.
5. QC runs `qcpipe escalate`. Any blocking item open more than 24 hours is reported with its age and owner, even on an otherwise quiet pass.

## Severity

* **HARD** (`blocking: true`): a buyer would see a defect. Past dates, wrong or letterboxed images, broken markup, structured data that disagrees with the page, a stale CDN copy.
* **SOFT** (`blocking: false`): wording, casing, small copy. Held and bundled, one item per owner, for the next batch.

## Batching (see `qcpipe/batching.py`)

* At most two fix rounds a day: the overnight ship and one optional daytime round.
* Only real breakage skips the batch: page errors / 5xx, wrong image, broken checkout, past dates on a hard surface.
* One combined purge list and one QC request per batch, never one per fix.

## Load safety

* Sweeps fetch plain URLs only and record `cf-cache-status` and `age`. A query string forces an uncached render on the origin, so `HttpSource` refuses them.
* To see a fresh copy, compare with the origin. A single changed URL may be cache-busted on purpose (`allow_bust`), at most three per run.
* One request at a time, at most about two per second.
