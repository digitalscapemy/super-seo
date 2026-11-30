"""Offline tests for scripts/redirect_check.py: parsers, Yoast-order validators, flatten, export round-trips."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import redirect_check as rc  # noqa: E402

CSV = '''"Origin","Target","Type","Format"
"/old","/new","301","plain"
"/new","/newer","301","plain"
"/a","/b","301","plain"
"/b/","/a","301","plain"
"/same","/same/","301","plain"
"/old","/dupe","301","plain"
"/gone","","410","plain"
"/nothing","","301","plain"
"/tmp","/x","302","plain"
"https://site.test/abs","/y","301","plain"
"^/blog/(\d+)$","/posts/$1","301","regex"
"/wp-json/v1","/api2","301","plain"
'''


def codes(findings):
    return {(f["code"], f["origin"]) for f in findings}


class Validate(unittest.TestCase):
    def setUp(self):
        self.rules = rc.parse_csv(CSV)

    def test_parse_csv(self):
        self.assertEqual(len(self.rules), 12)
        self.assertEqual(self.rules[-2]["format"], "regex")

    def test_validators(self):
        c = codes(rc.validate(self.rules))
        self.assertIn(("redirect_chain", "/old"), c)
        self.assertIn(("redirect_loop", "/a"), c)
        self.assertIn(("self_redirect", "/same"), c)
        self.assertIn(("duplicate_origin", "/old"), c)
        self.assertIn(("missing_target", "/nothing"), c)
        self.assertNotIn(("missing_target", "/gone"), c)
        self.assertIn(("temporary_redirect", "/tmp"), c)
        self.assertIn(("absolute_origin", "https://site.test/abs"), c)
        self.assertIn(("api_path", "/wp-json/v1"), c)

    def test_chain_direct_target(self):
        f = [x for x in rc.validate(self.rules) if x["code"] == "redirect_chain" and x["origin"] == "/old"][0]
        self.assertEqual(f["direct_target"], "/newer")

    def test_flatten(self):
        flat = {r["origin"]: r["target"] for r in rc.flatten(self.rules)}
        self.assertEqual(flat["/old"], "/newer")
        self.assertNotIn("/a", flat)  # loop dropped
        self.assertNotIn("/same", flat)

    def test_control_chars_and_invalid_type(self):
        rs = [rc.rule("/x\x01", "/y"), rc.rule("/z", "/w", 299)]
        c = {f["code"] for f in rc.validate(rs)}
        self.assertEqual(c, {"control_chars", "invalid_type"})


class Parsers(unittest.TestCase):
    def test_apache(self):
        rs = rc.parse_apache('Redirect 301 "/old" "/new"\nRedirect permanent /p /q\nRedirect gone /g\n'
                             'RedirectMatch 301 ^/blog/(.*)$ /news/$1\nRewriteRule ^old-page/?$ /new-page [R=301,L]\nRewriteRule ^x$ - [G]\n')
        self.assertEqual([(r["origin"], r["target"], r["type"], r["format"]) for r in rs],
                         [("/old", "/new", 301, "plain"), ("/p", "/q", 301, "plain"), ("/g", "", 410, "plain"),
                          ("^/blog/(.*)$", "/news/$1", 301, "regex"), ("^old-page/?$", "/new-page", 301, "regex"), ("/x", "", 410, "plain")])

    def test_nginx(self):
        rs = rc.parse_nginx('location = /old { return 301 /new; }\nlocation ~ ^/b/(.*)$ { return 302 /c/$1; }\nrewrite ^/r$ /s permanent;\n')
        self.assertEqual([(r["origin"], r["target"], r["type"], r["format"]) for r in rs],
                         [("/old", "/new", 301, "plain"), ("^/b/(.*)$", "/c/$1", 302, "regex"), ("/r", "/s", 301, "plain")])

    def test_netlify_skips_rewrites(self):
        rs = rc.parse_netlify("/old /new 301\n/app/* /index.html 200\n/blog/:slug /news/:slug 301!\n")
        self.assertEqual([(r["origin"], r["format"]) for r in rs], [("/old", "plain"), ("/blog/:slug", "pattern")])

    def test_next(self):
        rs = rc.parse_next("module.exports = { async redirects() { return [ { source: '/a', destination: '/b', permanent: true },"
                           " { source: '/c/:slug', destination: '/d/:slug', permanent: false } ] } }")
        self.assertEqual([(r["origin"], r["type"], r["format"]) for r in rs], [("/a", 308, "plain"), ("/c/:slug", 307, "pattern")])


class RoundTrip(unittest.TestCase):
    def test_exports_parse_back(self):
        rules = [rc.rule("/old", "/new", 301), rc.rule("/t", "/u", 302), rc.rule("/gone", "", 410)]
        with tempfile.TemporaryDirectory() as d:
            for fmt, name in (("csv", "r.csv"), ("htaccess", ".htaccess"), ("apache", "apache.conf"), ("nginx", "site.nginx"),
                              ("netlify", "_redirects")):
                p = Path(d) / name
                p.write_text(rc.export(rules, fmt), encoding="utf-8")
                back = rc.detect_and_parse(p, "apache" if fmt in ("htaccess", "apache") else None)
                got = [(r["origin"], r["target"] if r["type"] != 410 else "", r["type"]) for r in back]
                self.assertEqual(got, [("/old", "/new", 301), ("/t", "/u", 302), ("/gone", "", 410)], fmt)
            p = Path(d) / "vercel.json"
            p.write_text(rc.export(rules, "vercel").split("//")[0], encoding="utf-8")
            self.assertEqual([(r["origin"], r["type"]) for r in rc.detect_and_parse(p)], [("/old", 308), ("/t", 302)])
            p = Path(d) / "next.config.js"
            p.write_text(rc.export(rules, "next"), encoding="utf-8")
            self.assertEqual([r["origin"] for r in rc.detect_and_parse(p)], ["/old", "/t"])


if __name__ == "__main__":
    unittest.main()


class DriftRedirects(unittest.TestCase):
    def test_propose(self):
        import drift
        a = {"/old-shoes": {"status": 200, "title": "Best shoes", "h1": ["Best shoes"]},
             "/pricing-2024": {"status": 200, "title": "Pricing 2024", "h1": ["Pricing"]},
             "/legacy": {"status": 200, "title": "Legacy", "h1": ["Legacy"]},
             "/kept": {"status": 200, "title": "Kept"}, "__meta__": {}}
        b = {"/best-shoes": {"status": 200, "title": "Best shoes", "h1": ["Best shoes"]},
             "/pricing-2025": {"status": 200, "title": "Pricing 2025", "h1": ["Plans"]},
             "/legacy": {"status": 404}, "/kept": {"status": 200, "title": "Kept"}, "__meta__": {}}
        got = {r["origin"]: (r["target"], r["type"]) for r in drift.propose_redirects(a, b)}
        self.assertEqual(got, {"/old-shoes": ("/best-shoes", 301), "/pricing-2024": ("/pricing-2025", 301), "/legacy": ("", 410)})


class Security(unittest.TestCase):
    def test_export_refuses_injection(self):
        evil = [rc.rule('/a" "/b"; return 200; #', "/x"), rc.rule("/ok", "/new; } location / { return 302 https://evil.test"),
                rc.rule("/fine", "/new"), rc.rule("^/p/(\d{2,4})$", "/q/$1", fmt="regex")]
        for fmt in ("apache", "htaccess", "nginx", "netlify"):
            out = rc.export(evil, fmt)
            self.assertNotIn("evil.test", out, fmt)
            self.assertNotIn("return 200", out, fmt)
            self.assertIn("/fine", out, fmt)
            self.assertEqual(out.count("skipped unsafe"), 2, fmt)
        self.assertIn("{2,4}", rc.export(evil, "nginx"))
        self.assertNotIn("evil.test", rc.export(evil, "next"))

    def test_target_checks_guard_per_host(self):
        from unittest import mock
        seen = []
        rules = [rc.rule("/a", "http://169.254.169.254/latest"), rc.rule("/b", "/c")]

        def fake_mode(host, allow):
            seen.append(host)
            return True
        with mock.patch("crawl_audit.set_network_mode", side_effect=fake_mode), \
                mock.patch("crawl_audit.fetch", return_value={"status": 200}):
            rc.check_targets(rules, "http://localhost:3000")
        self.assertEqual(seen, [None, "localhost"])  # metadata IP stays guarded; only the --base host is local
