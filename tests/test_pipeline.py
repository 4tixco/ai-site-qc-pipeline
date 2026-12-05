import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "make_sample_site.py")], check=True, capture_output=True)

from qcpipe import batching, checks, fetcher, images, models, preflight, qc, status  # noqa: E402
from qcpipe.queue import PermissionDenied, Queue  # noqa: E402

NOW = dt.datetime.fromisoformat("2026-12-05T06:00:00-07:00")
TODAY = NOW.date()
SAMPLE_Q = os.path.join(ROOT, "examples", "queue", "sample-queue.json")
CFG = os.path.join(ROOT, "config", "qc.sample.json")


def load(name):
    with open(os.path.join(ROOT, name)) as fh:
        return json.load(fh)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "q.json")
        shutil.copy(SAMPLE_Q, self.path)
        self.q = Queue(self.path)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_sample_queue_is_valid(self):
        self.assertEqual(self.q.validate(), [])

    def test_schema_files_match_model(self):
        self.assertEqual(sorted(load("schemas/fix-request.schema.json")["required"]), sorted(models.REQUIRED))

    def test_fixer_cannot_resolve(self):
        self.q.mark_fixed("qc-20261203-0910-sample-defects-dates-hard", "fixer", NOW, "done", ["https://sample-defects.test/"])
        self.assertEqual(self.q.get("qc-20261203-0910-sample-defects-dates-hard")["status"], "fixed_pending_verify")
        with self.assertRaises(PermissionDenied):
            self.q.close("qc-20261203-0910-sample-defects-dates-hard", "fixer", NOW, {})

    def test_qc_needs_public_evidence_to_close(self):
        item_id = "qc-20261204-0601-sample-clean-markup-hard"
        with self.assertRaises(ValueError):
            self.q.close(item_id, "qc", NOW, {"public_checked": True})
        self.q.close(item_id, "qc", NOW, {"public_checked": True, "public_matches_origin": True})
        self.assertIn(item_id, [i["id"] for i in self.q.resolved])

    def test_only_fixed_items_can_close(self):
        with self.assertRaises(ValueError):
            self.q.close("qc-20261203-0910-sample-defects-dates-hard", "qc", NOW,
                         {"public_checked": True, "public_matches_origin": True})

    def test_only_qc_files_items(self):
        with self.assertRaises(PermissionDenied):
            self.q.add(dict(self.q.open[0]), "fixer")

    def test_escalation_24h_blocking_only(self):
        ids = [i["id"] for i in self.q.stale_blocking(NOW)]
        self.assertEqual(ids, ["qc-20261203-0910-sample-defects-dates-hard"])
        self.assertEqual(self.q.stale_blocking(NOW - dt.timedelta(days=2)), [])

    def test_save_backs_up_and_is_atomic(self):
        self.q.save(NOW)
        self.assertTrue(any(".bak-20261205-0600" in f for f in os.listdir(self.tmp)))
        self.assertEqual(Queue(self.path).validate(), [])

    def test_validation_catches_bad_items(self):
        bad = dict(self.q.open[0], severity="soft")  # blocking true with soft severity
        self.assertTrue(models.validate_item(bad))
        self.assertTrue(models.validate_item(dict(self.q.open[0], owner="somebody-else")))


class BatchingTests(unittest.TestCase):
    def test_plan(self):
        q = Queue(SAMPLE_Q)
        plan = batching.plan_round(q.open)
        self.assertEqual([i["id"] for i in plan["immediate"]], ["qc-20261203-0910-sample-defects-dates-hard"])
        self.assertEqual(len(plan["held_softs"]), 1)           # two softs, ONE bundle for the one owner
        self.assertEqual(plan["held_softs"][0]["count"], 2)
        self.assertEqual(batching.plan_round(q.open, rounds_done_today=2)["batch"], [])

    def test_purge_list_is_combined_and_plain(self):
        urls = batching.combined_purge_list(Queue(SAMPLE_Q).open)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all("?" not in u for u in urls))


class PreflightTests(unittest.TestCase):
    def test_gate_closed_by_old_template_hard(self):
        rep = preflight.run(SAMPLE_Q, "dated-content", NOW, os.path.join(ROOT, "examples/status/sample-status.json"))
        self.assertFalse(rep["clear_to_ship"])
        self.assertEqual(rep["gate_blockers"], ["qc-20261203-0910-sample-defects-dates-hard"])
        self.assertEqual(rep["status_file"]["state"], "fresh")

    def test_gate_open_for_other_owner(self):
        self.assertTrue(preflight.run(SAMPLE_Q, "content-art", NOW)["clear_to_ship"])


class StatusTests(unittest.TestCase):
    def test_roundtrip_and_staleness(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.json")
            self.assertEqual(status.read_status(path, NOW)["state"], "missing")
            status.write_status(path, pass_name="overnight", now=NOW, ok=True, changed=[], fixed=[], blockers=[],
                                spot_checks=[], qc_summary="x")
            self.assertEqual(status.read_status(path, NOW)["state"], "fresh")
            self.assertEqual(status.read_status(path, NOW + dt.timedelta(hours=19))["state"], "stale")
        self.assertEqual(sorted(load("schemas/status.schema.json")["required"]), sorted(status.FIELDS))


class CheckTests(unittest.TestCase):
    def cfg(self):
        return qc.load_config(CFG)

    def test_clean_site_passes(self):
        cfg = self.cfg()
        rep = qc.check_site(cfg, cfg["sites"][0], TODAY)
        self.assertEqual(qc.all_findings([rep]), [])
        self.assertTrue(rep["pages"][0]["compare"]["match"])  # CDN beacon ignored

    def test_defects_site_fails_expected_checks(self):
        cfg = self.cfg()
        got = {f["check"] for f in qc.all_findings([qc.check_site(cfg, cfg["sites"][1], TODAY)])}
        for want in ("single-h1", "faq-parity", "itemlist-count", "past-dates", "impossible-year", "sort-order",
                     "banned-claim", "public-differs-from-origin", "image-letterbox", "image-not-square"):
            self.assertIn(want, got)

    def test_filing_dedupes_and_routes_owners(self):
        cfg = self.cfg()
        with tempfile.TemporaryDirectory() as tmp:
            q = Queue(os.path.join(tmp, "q.json"))
            reports = [qc.check_site(cfg, cfg["sites"][1], TODAY)]
            first = qc.file_requests(cfg, reports, q, NOW)
            self.assertTrue(first)
            self.assertEqual(q.validate(), [])
            self.assertEqual(qc.file_requests(cfg, reports, q, NOW), [])
            owners = {i["area"]: i["owner"] for i in q.open}
            self.assertEqual(owners["images"], "content-art")
            self.assertEqual(owners["markup"], "layout")

    def test_verify_resolves_clean_and_reopens_stale(self):
        cfg = self.cfg()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "q.json")
            shutil.copy(SAMPLE_Q, path)
            q = Queue(path)
            res = {r["id"]: r["result"] for r in qc.verify_fixed(cfg, q, TODAY, NOW)}
            self.assertEqual(res["qc-20261204-0601-sample-clean-markup-hard"], "resolved")
            self.assertEqual(res["qc-20261204-0600-sample-defects-images-hard"], "reopened")
            self.assertEqual(q.get("qc-20261204-0600-sample-defects-images-hard")["status"], "open")
            self.assertEqual(q.validate(), [])

    def test_unit_checks(self):
        cfg = {"banned_claims": ["best"]}
        page = '<h1>A</h1><p>the best seats</p><ul class="events"><li data-date="2026-12-01"></li></ul>'
        got = {f["check"] for f in checks.check_page(page, today=TODAY, cfg=cfg)}
        self.assertEqual(got, {"banned-claim", "past-dates"})

    def test_slug_dates_are_year_aware(self):
        page = '<a href="/tickets/1/x-sat-mar-6-2027-y/">x</a><a href="/tickets/2/x-sat-mar-6-2063-y/">x</a>'
        dates = checks.event_dates(page)
        self.assertIn(dt.date(2027, 3, 6), dates)
        self.assertTrue(any(f["check"] == "impossible-year" for f in checks.check_page("<h1>a</h1>" + page, today=TODAY, cfg={})))


class ImageTests(unittest.TestCase):
    def test_letterbox_detection(self):
        base = os.path.join(ROOT, "examples/sample-site")
        with open(os.path.join(base, "clean/origin/images/tile-good.png"), "rb") as fh:
            self.assertFalse(images.frame_report(fh.read())["letterboxed"])
        with open(os.path.join(base, "defects/public/images/tile-letterbox.png"), "rb") as fh:
            self.assertTrue(images.frame_report(fh.read())["letterboxed"])


class _Handler(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        _Handler.hits.append(self.path)
        self.send_response(200)
        self.send_header("cf-cache-status", "HIT")
        self.send_header("age", "12")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


class FetcherTests(unittest.TestCase):
    def test_rate_limit_and_no_query_strings(self):
        srv = HTTPServer(("localhost", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://localhost:{srv.server_port}"
        sleeps, t = [], [0.0]
        src = fetcher.HttpSource(base, rate=2, clock=lambda: t[0], sleep=lambda s: (sleeps.append(s), t.__setitem__(0, t[0] + s)))
        r = src.get("/a")
        self.assertEqual(r.cache, {"cf-cache-status": "HIT", "age": "12"})
        src.get("/b")
        self.assertTrue(sleeps and abs(sleeps[0] - 0.5) < 1e-9)   # second request waited 0.5s => 2 req/s
        with self.assertRaises(fetcher.QueryStringRefused):
            src.get("/a?cb=123")
        self.assertNotIn("/a?cb=123", _Handler.hits)
        with self.assertRaises(ValueError):
            fetcher.HttpSource(base, rate=10)
        srv.shutdown()
        srv.server_close()

    def test_single_allowed_bust(self):
        srv = HTTPServer(("localhost", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://localhost:{srv.server_port}"
        url = base + "/fixed?v=1"
        src = fetcher.HttpSource(base, rate=2, sleep=lambda s: None, allow_bust=frozenset({url}))
        self.assertEqual(src.get(url).status, 200)
        with self.assertRaises(fetcher.QueryStringRefused):
            src.get(base + "/other?v=1")
        srv.shutdown()
        srv.server_close()


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "qcpipe", "--now", "2026-12-05T06:00:00-07:00", *args],
                              cwd=ROOT, capture_output=True, text=True)

    def test_cli_flow(self):
        r = self.run_cli("check", "--config", CFG)
        self.assertEqual(r.returncode, 1)
        self.assertIn("RESULT FAIL", r.stdout)
        self.assertEqual(self.run_cli("validate", "--queue", SAMPLE_Q).returncode, 0)
        self.assertEqual(self.run_cli("escalate", "--queue", SAMPLE_Q).returncode, 3)
        self.assertEqual(self.run_cli("preflight", "--queue", SAMPLE_Q, "--owner", "dated-content").returncode, 2)


if __name__ == "__main__":
    unittest.main()
