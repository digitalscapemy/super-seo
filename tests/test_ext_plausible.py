"""Offline tests for extensions/plausible/plausible.py (HTTP mocked)."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extensions" / "plausible"))
import plausible as pl  # noqa: E402

SITE = "example.com"
SOURCES = [("Google", 120), ("Bing", 10), ("DuckDuckGo", 5), ("ChatGPT", 7), ("Perplexity", 2),
           ("Bing Chat", 1), ("github.com", 50), ("Direct / None", 300)]


class PlausibleTests(unittest.TestCase):
    def fake(self, method, url, headers, body=None, **kw):
        self.calls.append((method, url, headers, body))
        dims = body["dimensions"]
        if dims == ["visit:source"]:
            return {"results": [{"dimensions": [n], "metrics": [v]} for n, v in SOURCES]}
        if dims == ["visit:entry_page"] and body["metrics"] == ["visitors"]:
            return {"results": [{"dimensions": ["/pricing"], "metrics": [40]}, {"dimensions": ["/"], "metrics": [60]}]}
        if dims == ["visit:entry_page"]:
            return {"results": [{"dimensions": ["/"], "metrics": [500, 42.0]},
                                {"dimensions": ["/blog/a"], "metrics": [150, 86.5]},
                                {"dimensions": ["/tiny"], "metrics": [20, 95.0]}]}
        if dims == ["time:week"]:
            return {"results": [{"dimensions": ["2026-11-23"], "metrics": [4]},
                                {"dimensions": ["2026-11-16"], "metrics": [6]}]}
        raise AssertionError(body)

    def setUp(self):
        self.calls = []
        p = mock.patch.object(pl, "http_json", side_effect=self.fake)
        p.start()
        self.addCleanup(p.stop)

    def env(self, **kv):
        base = {"PLAUSIBLE_API_KEY": "", "PLAUSIBLE_SITE_ID": SITE, "PLAUSIBLE_URL": ""}
        base.update(kv)
        return mock.patch.dict(os.environ, base)

    def test_request_shape_and_organic_rollup(self):
        with self.env(PLAUSIBLE_API_KEY="pl_secret"):
            cfg = pl.config()
            res = pl.cmd_organic(cfg, 28, 10)
        method, url, headers, body = self.calls[0]
        self.assertEqual((method, url), ("POST", "https://plausible.io/api/v2/query"))
        self.assertEqual(headers, {"Authorization": "Bearer pl_secret"})
        self.assertEqual(body["site_id"], SITE)
        self.assertEqual(body["metrics"], ["visitors"])
        start, end = (date.fromisoformat(x) for x in body["date_range"])
        self.assertEqual((end - start).days, 27)
        self.assertIn("limit", body["pagination"])
        self.assertEqual({e["source"]: e["visitors"] for e in res["engines"]}, {"google": 120, "bing": 10, "duckduckgo": 5})
        flt = self.calls[1][3]["filters"]
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(flt[0][:2], ["is", "visit:source"])
        self.assertEqual(sorted(flt[0][2]), ["Bing", "DuckDuckGo", "Google"])
        self.assertEqual(res["landing"][0], {"landing": "/", "visitors": 60})
        self.assertEqual(res["findings"], [])

    def test_classify_source(self):
        self.assertEqual(pl.classify_source("Google"), ("search", "google"))
        self.assertEqual(pl.classify_source("bing chat"), ("ai", "copilot.microsoft.com"))
        self.assertEqual(pl.classify_source("Gemini"), ("ai", "gemini.google.com"))
        self.assertEqual(pl.classify_source("Claude"), ("ai", "claude.ai"))
        self.assertEqual(pl.classify_source("https://www.perplexity.ai/search"), ("ai", "perplexity.ai"))
        self.assertEqual(pl.classify_source("search.brave.com"), ("search", "brave"))
        self.assertIsNone(pl.classify_source("Direct / None"))

    def test_self_hosted_base_url(self):
        with self.env(PLAUSIBLE_API_KEY="k", PLAUSIBLE_URL="https://stats.example.org/"):
            cfg = pl.config()
            pl.cmd_landing(cfg, 7, 10)
        self.assertEqual(self.calls[0][1], "https://stats.example.org/api/v2/query")
        with self.env(PLAUSIBLE_API_KEY="k", PLAUSIBLE_URL="ftp://stats.example.org"):
            self.assertRaises(pl.ApiError, pl.config)
        with self.env(PLAUSIBLE_API_KEY="k", PLAUSIBLE_SITE_ID="not a domain"):
            self.assertRaises(pl.ApiError, pl.config)

    def test_ai_sources_and_trend(self):
        with self.env(PLAUSIBLE_API_KEY="k"):
            res = pl.cmd_ai(pl.config(), 14, 10)
        self.assertEqual({s["source"]: s["visitors"] for s in res["sources"]},
                         {"chatgpt.com": 7, "perplexity.ai": 2, "copilot.microsoft.com": 1})
        trend_call = [c for c in self.calls if c[3]["dimensions"] == ["time:week"]][0]
        self.assertEqual(sorted(trend_call[3]["filters"][0][2]), ["Bing Chat", "ChatGPT", "Perplexity"])
        self.assertEqual([t["week"] for t in res["trend"]], ["2026-11-16", "2026-11-23"])
        self.assertEqual(res["total_sessions_floor"], 10)
        self.assertIn("floor", res["notes"][0])
        self.assertIn("ai_referrals_floor", {f["code"] for f in res["findings"]})

    def test_landing_bounce_finding(self):
        with self.env(PLAUSIBLE_API_KEY="k"):
            res = pl.cmd_landing(pl.config(), 28, 10)
        self.assertEqual(self.calls[0][3]["metrics"], ["visitors", "bounce_rate"])
        flagged = [f for f in res["findings"] if f["code"] == "high_bounce_landing"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["severity"], "medium")
        self.assertIn("/blog/a", flagged[0]["message"])

    def test_no_organic(self):
        global SOURCES
        saved, SOURCES = SOURCES, [("Direct / None", 10)]
        try:
            with self.env(PLAUSIBLE_API_KEY="k"):
                res = pl.cmd_organic(pl.config(), 28, 10)
        finally:
            SOURCES = saved
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(res["findings"][0]["code"], "no_organic_sessions")
        self.assertEqual(res["findings"][0]["severity"], "high")

    def test_missing_key(self):
        with self.env(), mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(pl.main(["organic", "--no-write"]), 2)
        self.assertIn("PLAUSIBLE_API_KEY", err.getvalue())
        self.assertTrue(err.getvalue().startswith("[plausible]"))

    def test_cli_writes_no_secret(self):
        with self.env(PLAUSIBLE_API_KEY="pl_secret"), tempfile.TemporaryDirectory() as td, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(pl.main(["ai-referrals", "--days", "7", "--seo-dir", td]), 0)
            files = list((Path(td) / "audits").glob("plausible-ai-referrals-example.com-*"))
            written = "".join(p.read_text(encoding="utf-8") for p in files)
        self.assertEqual(len(files), 2)
        self.assertNotIn("pl_secret", out.getvalue() + written)
        self.assertIn("AI assistant referrals", written)

    def test_date_range(self):
        self.assertEqual(pl.date_range(1, date(2026, 11, 30)), ["2026-11-30", "2026-11-30"])
        self.assertEqual(pl.date_range(7, date(2026, 11, 30)), ["2026-11-24", "2026-11-30"])


if __name__ == "__main__":
    unittest.main()
