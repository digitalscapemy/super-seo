"""Offline tests for scripts/sitemap_ext.py (news / video / image / hreflang sitemaps) and its sitemap_gen wiring."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sitemap_ext as sx  # noqa: E402
import sitemap_gen as sg  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def iso(h):
    return (NOW - timedelta(hours=h)).isoformat()


class News(unittest.TestCase):
    def test_window_order_and_skips(self):
        items = [{"loc": "https://n.test/a", "title": "A & B", "published": iso(1)},
                 {"loc": "https://n.test/old", "title": "Old", "published": iso(50)},
                 {"loc": "https://n.test/b", "title": "B", "published": iso(3), "stock_tickers": "NASDAQ:A, NYSE:B"},
                 {"loc": "https://n.test/hidden", "title": "H", "published": iso(2), "googlebot_news_noindex": True}]
        xml, _ = sx.news_xml(items, "News Test", "ms-MY", NOW)
        self.assertIn('xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"', xml)
        self.assertLess(xml.index("https://n.test/a"), xml.index("https://n.test/b"))
        self.assertNotIn("/old", xml)
        self.assertNotIn("/hidden", xml)
        self.assertIn("<news:language>ms</news:language>", xml)
        self.assertIn("<![CDATA[A & B]]>", xml)
        self.assertIn("NASDAQ:A, NYSE:B", xml)
        self.assertEqual(sx.validate_extensions(xml, "news.xml", NOW), [])

    def test_empty(self):
        xml, f = sx.news_xml([{"loc": "x", "title": "t", "published": iso(100)}], "N", "en", NOW)
        self.assertIsNone(xml)
        self.assertEqual(f[-1]["code"], "news_empty")

    def test_validate_bad_news(self):
        xml = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">'
               '<url><loc>https://n.test/a</loc><news:news><news:publication><news:name>N</news:name><news:language>English</news:language>'
               '</news:publication><news:publication_date>2026-11-01T00:00:00Z</news:publication_date><news:keywords>x</news:keywords>'
               '</news:news></url></urlset>')
        c = {x["code"] for x in sx.validate_extensions(xml, "n.xml", NOW)}
        self.assertEqual(c, {"news_missing_field", "news_stale_url", "news_language_format", "news_deprecated_tags"})


class Video(unittest.TestCase):
    def test_video_whitelist(self):
        rows = [{"loc": "https://v.test/p", "thumbnail_loc": "//cdn.test/t.jpg", "title": "Demo", "description": "D",
                 "player_loc": "https://www.youtube.com/embed/abc", "duration": 3600, "width": 640, "tag": ["a", "b"],
                 "family_friendly": True, "rating": 7},
                {"loc": "https://v.test/q", "title": "No thumb", "player_loc": "x"}]
        xml, f = sx.video_xml(rows)
        self.assertIn("<video:duration>3600</video:duration>", xml)
        self.assertIn("https://cdn.test/t.jpg", xml)
        self.assertNotIn("width", xml)
        self.assertIn("<video:rating>5.0</video:rating>", xml)
        self.assertNotIn("v.test/q", xml)
        self.assertEqual(f[0]["code"], "video_row_incomplete")
        self.assertEqual(sx.validate_extensions(xml, "v.xml", NOW), [])

    def test_validate_bad_video(self):
        xml = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:video="http://www.google.com/schemas/sitemap-video/1.1">'
               '<url><loc>https://v.test/p</loc><video:video><video:title>T</video:title><video:duration>0</video:duration>'
               '<video:width>640</video:width><video:content_loc>https://v.test/p</video:content_loc></video:video></url></urlset>')
        c = {x["code"] for x in sx.validate_extensions(xml, "v.xml", NOW)}
        self.assertEqual(c, {"video_sitemap_invalid", "video_nonstandard_tags"})

    def test_doctype_refused(self):
        self.assertEqual(sx.validate_extensions('<!DOCTYPE x [<!ENTITY a "b">]><urlset/>', "x"), [])


class ImagesAndHreflang(unittest.TestCase):
    def test_alternates_and_images_in_parts(self):
        entries = [{"loc": "https://s.test/en/a"}, {"loc": "https://s.test/ms/a"}, {"loc": "https://s.test/en/b"}]
        rows = [{"loc": "https://s.test/en/a", "lang": "en", "href": "https://s.test/en/a"},
                {"loc": "https://s.test/en/a", "lang": "ms", "href": "https://s.test/ms/a"},
                {"loc": "https://s.test/en/a", "lang": "x-default", "href": "https://s.test/en/a"}]
        sx.apply_alternates(entries, rows)
        entries[0]["images"] = ["https://s.test/i.jpg"]
        xml = sg.build_parts(entries)[0]
        self.assertIn('xmlns:xhtml="http://www.w3.org/1999/xhtml"', xml)
        self.assertIn('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"', xml)
        self.assertEqual(xml.count('hreflang="ms"'), 2)  # both members carry the full set
        self.assertNotIn("en/b</loc>\n    <xhtml", xml)
        self.assertEqual(sx.validate_extensions(xml, "s.xml"), [])

    def test_store_paths_excluded(self):
        data = {"origin": "https://s.test", "pages": [
            {"final_url": "https://s.test/cart", "status": 200, "is_indexable": True},
            {"final_url": "https://s.test/shoes", "status": 200, "is_indexable": True}]}
        entries, ex = sg.collect_from_crawl(data)
        self.assertEqual([e["loc"] for e in entries], ["https://s.test/shoes"])
        self.assertEqual(ex["store_path"], 1)


if __name__ == "__main__":
    unittest.main()
