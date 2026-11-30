"""Offline tests for scripts/link_suggest.py on a 6-page content fixture."""
import math
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import link_suggest as ls  # noqa: E402

ROOT = Path(__file__).resolve().parent / "fixtures" / "linking"


class LinkSuggest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = ls.load_dir(ROOT, "en")
        for d in cls.docs:
            d.build_vector()
        cls.by = {d.url: d for d in cls.docs}

    def test_urls_and_short_page_skipped(self):
        self.assertIn("/guide", self.by)
        self.assertIn("/blog/payroll-tax", self.by)
        self.assertEqual(self.by["/about"].vector, {})  # < 100 words

    def test_outlinks_parsed(self):
        self.assertEqual(self.by["/blog/e-invoicing"].outlinks, {"/blog/invoice-reminders", "/guide"})

    def test_cosine_matches_hand_computation(self):
        a, b = self.by["/blog/payroll"], self.by["/blog/payroll-tax"]
        df = ls.doc_frequency(self.docs)
        wa = {s: o / df[s] for s, o in a.vector.items()}
        wb = {s: o / df[s] for s, o in b.vector.items()}
        raw = sum(wa[s] * wb[s] for s in set(wa) & set(wb))
        exp = raw / (math.sqrt(sum(v * v for v in wa.values())) * math.sqrt(sum(v * v for v in wb.values())))
        self.assertEqual(ls.similarity(a, b, df)[0], round(exp, 2))

    def test_topic_clusters(self):
        res = {r["url"]: r for r in ls.suggest(self.docs, {"/guide"}, 5)}
        top = res["/guide"]["suggestions"][0]["url"]
        self.assertIn(top, ("/blog/e-invoicing", "/blog/invoice-reminders"))
        self.assertTrue(all("payroll" not in s["url"] for s in res["/guide"]["suggestions"]))  # weak matches filtered
        self.assertTrue(all(s["url"] != "/guide" for s in res["/blog/e-invoicing"]["suggestions"]))  # already linked
        pay = res["/blog/payroll"]["suggestions"]
        self.assertEqual(pay[0]["url"], "/blog/payroll-tax")

    def test_cornerstone_first(self):
        res = {r["url"]: r for r in ls.suggest(self.docs, {"/blog/invoice-reminders"}, 5)}
        self.assertTrue(res["/guide"]["suggestions"][0]["cornerstone"])

    def test_orphans(self):
        rows = {r["url"]: r for r in ls.orphans(self.docs)}
        self.assertEqual(rows["/blog/e-invoicing"]["inlinks"], 0)
        self.assertNotIn("/", rows)
        srcs = [s["url"] for s in rows["/blog/e-invoicing"]["link_from"]]
        self.assertNotIn("/blog/invoice-reminders", [s for s in srcs if s == "/blog/e-invoicing"])
        self.assertIn("/guide", srcs)
        self.assertEqual(rows["/guide"]["inlinks"], 2)
        self.assertEqual(rows["/guide"]["add_links_needed"], 2)

    def test_cornerstone_report_stale(self):
        rep = ls.cornerstone_report(self.docs, {"/guide", "/missing"}, now=datetime(2026, 12, 1, tzinfo=timezone.utc))
        row = rep["cornerstones"][0]
        self.assertTrue(row["stale"])
        self.assertEqual(rep["cornerstones_not_found"], ["/missing"])


if __name__ == "__main__":
    unittest.main()
