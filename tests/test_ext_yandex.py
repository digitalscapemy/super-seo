"""Offline tests for extensions/yandex/yandex.py (urllib is mocked; no network)."""
from __future__ import annotations

import contextlib
import email.message
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock
from urllib import error
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ext_yandex", ROOT / "extensions" / "yandex" / "yandex.py")
y = importlib.util.module_from_spec(spec)
spec.loader.exec_module(y)

TOKEN = "SECRETTOKEN123"
HOSTS = {"hosts": [
    {"host_id": "https:example.com:443", "ascii_host_url": "https://example.com/", "unicode_host_url": "https://example.com/", "verified": True},
    {"host_id": "http:other.org:80", "ascii_host_url": "http://other.org/", "unicode_host_url": "http://other.org/", "verified": False},
]}


class FakeResp:
    def __init__(self, payload):
        self._b = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.status = 200

    def read(self, *a):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url, code, body: bytes):
    return error.HTTPError(url, code, "err", email.message.Message(), io.BytesIO(body))


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = y.main(argv)
    return rc, out.getvalue(), err.getvalue()


def path_of(req) -> str:
    return unquote(urlparse(req.full_url).path).removeprefix("/v4")


class Router:
    """Fake urlopen: routes by path suffix; records every request."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        p = path_of(req)
        if p == "/user":
            return FakeResp({"user_id": 42})
        if p == "/user/42/hosts":
            return FakeResp(HOSTS)
        for suffix, payload in self.routes.items():
            if p.endswith(suffix):
                return FakeResp(payload(req) if callable(payload) else payload)
        raise AssertionError(f"unexpected request {req.get_method()} {p}")

    def posts(self):
        return [r for r in self.requests if r.get_method() == "POST"]


class Base(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"YANDEX_WEBMASTER_TOKEN": TOKEN})
        self.env.start()
        self.sl = mock.patch.object(y, "_sleep", lambda s: None)
        self.sl.start()

    def tearDown(self):
        self.sl.stop()
        self.env.stop()

    def route(self, routes, argv):
        r = Router(routes)
        with mock.patch("urllib.request.urlopen", side_effect=r):
            rc, out, err = run(argv)
        return r, rc, out, err


class TestHostResolution(Base):
    def test_match_normalises_scheme_host_slash(self):
        hosts = HOSTS["hosts"]
        self.assertEqual(y.match_host("https://EXAMPLE.com", hosts)["host_id"], "https:example.com:443")
        self.assertEqual(y.match_host("https://example.com:443/", hosts)["host_id"], "https:example.com:443")
        self.assertEqual(y.match_host("example.com", hosts)["host_id"], "https:example.com:443")
        self.assertEqual(y.match_host("http://other.org", hosts)["host_id"], "http:other.org:80")

    def test_no_match_lists_available_hosts(self):
        with self.assertRaises(ValueError) as cm:
            y.match_host("https://nothere.com/", HOSTS["hosts"])
        self.assertIn("https://example.com/", str(cm.exception))
        self.assertIn("http://other.org/", str(cm.exception))
        with self.assertRaises(ValueError):
            y.match_host("http://example.com/", HOSTS["hosts"])  # scheme matters

    def test_no_match_cli_exit_2(self):
        r, rc, out, err = self.route({}, ["summary", "--site", "https://nothere.com/", "--no-write"])
        self.assertEqual(rc, 2)
        self.assertIn("Available hosts", err)
        self.assertIn("https://example.com/", err)

    def test_hosts_command_and_auth_header(self):
        r, rc, out, _ = self.route({}, ["hosts", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        for req in r.requests:
            self.assertEqual(req.get_header("Authorization"), f"OAuth {TOKEN}")
            self.assertTrue(req.full_url.startswith("https://api.webmaster.yandex.net/v4/"))
        d = json.loads(out)
        self.assertEqual([h["verified"] for h in d["hosts"]], [True, False])
        self.assertEqual([f["code"] for f in d["findings"]], ["host_not_verified"])
        self.assertNotIn(TOKEN, out)


class TestCommands(Base):
    def test_summary_findings(self):
        s = {"sqi": 120, "searchable_pages_count": 10, "excluded_pages_count": 30,
             "site_problems": {"FATAL": 0, "CRITICAL": 2, "POSSIBLE_PROBLEM": 1, "RECOMMENDATION": 0}}
        r, rc, out, _ = self.route({"/hosts/https:example.com:443/summary": s},
                                   ["summary", "--site", "https://example.com/", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(d["sqi"], 120)
        self.assertEqual([f["severity"] for f in d["findings"]], ["high", "medium", "medium"])
        self.assertIn("many_excluded_pages", [f["code"] for f in d["findings"]])

    def test_diagnostics_mapping_and_ignores_absent(self):
        diag = {"problems": {
            "NO_ROBOTS_TXT": {"severity": "FATAL", "state": "PRESENT"},
            "SLOW_SERVER": {"severity": "CRITICAL", "state": "PRESENT"},
            "NO_SITEMAP": {"severity": "POSSIBLE_PROBLEM", "state": "PRESENT"},
            "NO_FAVICON": {"severity": "RECOMMENDATION", "state": "PRESENT"},
            "DNS_ERROR": {"severity": "FATAL", "state": "ABSENT"},
            "BIG_PAGES": {"severity": "CRITICAL", "state": "UNDEFINED"},
        }}
        r, rc, out, _ = self.route({"/diagnostics": diag}, ["diagnostics", "--site", "https://example.com/", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        sev = {f["code"]: f["severity"] for f in json.loads(out)["findings"]}
        self.assertEqual(sev, {"yandex_no_robots_txt": "critical", "yandex_slow_server": "high",
                               "yandex_no_sitemap": "medium", "yandex_no_favicon": "low"})

    def test_queries_date_range_and_params(self):
        self.assertEqual(y.date_range(28, date(2026, 3, 1)), ("2026-02-01", "2026-03-01"))
        payload = {"queries": [{"query_text": "invoice app",
                                "indicators": {"TOTAL_SHOWS": 200, "TOTAL_CLICKS": 10, "AVG_SHOW_POSITION": 3.456}}]}
        r, rc, out, _ = self.route({"/search-queries/popular": payload},
                                   ["queries", "--site", "https://example.com/", "--days", "7", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        req = [x for x in r.requests if path_of(x).endswith("/search-queries/popular")][0]
        qs = parse_qs(urlparse(req.full_url).query)
        self.assertEqual(qs["order_by"], ["TOTAL_SHOWS"])
        self.assertEqual(qs["query_indicator"], ["TOTAL_SHOWS", "TOTAL_CLICKS", "AVG_SHOW_POSITION"])
        d_from, d_to = date.fromisoformat(qs["date_from"][0]), date.fromisoformat(qs["date_to"][0])
        self.assertEqual((d_to - d_from).days, 7)
        row = json.loads(out)["rows"][0]
        self.assertEqual((row["query"], row["shows"], row["clicks"], row["ctr"], row["avg_position"]),
                         ("invoice app", 200, 10, 0.05, 3.5))

    def test_sitemaps(self):
        sm = {"sitemaps": [{"sitemap_url": "https://example.com/sitemap.xml", "errors_count": 3, "urls_count": 120,
                            "last_access_date": "2026-01-01T00:00:00Z"}]}
        r, rc, out, _ = self.route({"/sitemaps": sm}, ["sitemaps", "--site", "https://example.com/", "--json", "--no-write"])
        d = json.loads(out)
        self.assertEqual(d["sitemaps"][0]["urls_count"], 120)
        self.assertEqual([f["code"] for f in d["findings"]], ["sitemap_errors"])


class TestRecrawl(Base):
    URLS = ["https://example.com/a", "https://example.com/b", "https://example.com/c",
            "https://www.example.com/d", "https://evil.com/x"]

    def test_dry_run_never_posts(self):
        r, rc, out, _ = self.route({"/recrawl/quota": {"daily_quota": 20, "quota_remainder": 20}},
                                   ["recrawl", "--site", "https://example.com/", *self.URLS, "--dry-run", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        self.assertEqual(r.posts(), [])
        d = json.loads(out)
        self.assertEqual([q["url"] for q in d["queued"]], self.URLS[:3])
        self.assertIn("off_host_urls_skipped", [f["code"] for f in d["findings"]])

    def test_respects_quota_and_posts_per_url(self):
        def queue(req):
            return {"task_id": "t-" + json.loads(req.data)["url"][-1]}
        r, rc, out, _ = self.route({"/recrawl/quota": {"daily_quota": 20, "quota_remainder": 2}, "/recrawl/queue": queue},
                                   ["recrawl", "--site", "https://example.com/", *self.URLS, "--json", "--no-write"])
        self.assertEqual(rc, 0)
        posts = r.posts()
        self.assertEqual([json.loads(p.data) for p in posts], [{"url": "https://example.com/a"}, {"url": "https://example.com/b"}])
        self.assertTrue(all(path_of(p).endswith("/hosts/https:example.com:443/recrawl/queue") for p in posts))
        d = json.loads(out)
        self.assertEqual([q["task_id"] for q in d["queued"]], ["t-a", "t-b"])
        self.assertIn("quota_trimmed", [f["code"] for f in d["findings"]])

    def test_zero_quota_queues_nothing(self):
        r, rc, out, _ = self.route({"/recrawl/quota": {"daily_quota": 20, "quota_remainder": 0}},
                                   ["recrawl", "--site", "https://example.com/", "https://example.com/a", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        self.assertEqual(r.posts(), [])
        self.assertEqual(json.loads(out)["queued"], [])


class TestErrorsAndSecrets(Base):
    def test_missing_token_exit_2(self):
        os.environ.pop("YANDEX_WEBMASTER_TOKEN")
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network without a token")):
            rc, out, err = run(["hosts", "--no-write"])
        self.assertEqual(rc, 2)
        self.assertIn("YANDEX_WEBMASTER_TOKEN", err)

    def test_api_error_exit_1_and_token_redacted(self):
        body = ('{"error_code":"INVALID_OAUTH_TOKEN","error_message":"bad token %s"}' % TOKEN).encode()
        with mock.patch("urllib.request.urlopen",
                        side_effect=lambda r, timeout=None: (_ for _ in ()).throw(http_error(r.full_url, 401, body))):
            rc, out, err = run(["hosts", "--no-write"])
        self.assertEqual(rc, 1)
        self.assertIn("INVALID_OAUTH_TOKEN", err)
        self.assertNotIn(TOKEN, out + err)

    def test_retry_on_429(self):
        calls = []

        def fake(req, timeout=None):
            calls.append(1)
            if len(calls) < 3:
                raise http_error(req.full_url, 429, b"slow down")
            return Router({})(req)
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            rc, out, _ = run(["hosts", "--json", "--no-write"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 4)  # 2 failures + /user + /hosts

    def test_writes_files_token_not_leaked(self):
        diag = {"problems": {"X": {"severity": "FATAL", "state": "PRESENT"}}}
        with tempfile.TemporaryDirectory() as tmp:
            seo = Path(tmp) / "proj" / ".seo"
            r, rc, out, err = self.route({"/diagnostics": diag},
                                         ["diagnostics", "--site", "https://example.com/", "--seo-dir", str(seo)])
            files = sorted((seo / "audits").iterdir())
            contents = "".join(p.read_text(encoding="utf-8") for p in files)
        self.assertEqual(rc, 0)
        self.assertEqual(len(files), 2)
        self.assertTrue(files[0].name.startswith("yandex-diagnostics-example.com-") and files[0].name.endswith(".json"))
        self.assertNotIn(TOKEN, contents + out + err)


if __name__ == "__main__":
    unittest.main()
