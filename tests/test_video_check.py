"""Offline tests for scripts/video_check.py."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import video_check as vc  # noqa: E402

PAGE = """<html><head><meta property="og:video" content="https://www.youtube.com/embed/dQw4w9WgXcQ"></head><body>
<iframe src="https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?rel=0"></iframe>
<iframe src="https://player.vimeo.com/video/76979871"></iframe>
<video controls><source src="/media/demo.webm" type="video/webm"></video>
<div class="wistia_embed wistia_async_abc123xyz"></div>
<script type="application/ld+json">{"@type":"VideoObject","name":"Demo","thumbnailUrl":"https://x/t.jpg","uploadDate":"2026-01-01",
"duration":"PT2M","embedUrl":"https://www.youtube.com/embed/dQw4w9WgXcQ"}</script></body></html>"""


class Detect(unittest.TestCase):
    def test_providers(self):
        self.assertEqual(vc.provider_of("https://youtu.be/dQw4w9WgXcQ"), ("youtube", "dQw4w9WgXcQ"))
        self.assertEqual(vc.provider_of("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), ("youtube", "dQw4w9WgXcQ"))
        self.assertEqual(vc.provider_of("//player.vimeo.com/video/123"), ("vimeo", "123"))
        self.assertEqual(vc.provider_of("https://www.dailymotion.com/embed/video/x7abc"), ("dailymotion", "x7abc"))
        self.assertEqual(vc.provider_of("https://example.com/a.webm")[0], "file")
        self.assertEqual(vc.provider_of("https://example.com/page")[0], "")

    def test_detect_all(self):
        vids = vc.detect(PAGE, "https://s.test/demo")
        self.assertEqual([v["provider"] for v in vids], ["youtube", "vimeo", "file", "wistia"])
        self.assertEqual(vids[2]["src"], "https://s.test/media/demo.webm")


class Check(unittest.TestCase):
    def test_page_findings(self):
        r = vc.check_page("https://s.test/demo", PAGE)
        codes = {f["code"] for f in r["findings"]}
        self.assertNotIn("video_no_schema", codes)
        self.assertTrue({"video_not_linked", "og_video_no_type", "youtube_iframe_heavy", "video_no_poster",
                         "multiple_videos_one_schema"} <= codes, codes)
        row = r["sitemap_rows"][0]
        self.assertEqual(row["duration"], 120)
        self.assertEqual(row["player_loc"], "https://www.youtube.com/embed/dQw4w9WgXcQ")
        self.assertEqual(r["sitemap_rows"][2]["content_loc"], "https://s.test/media/demo.webm")

    def test_no_schema(self):
        r = vc.check_page("https://s.test/x", '<iframe src="https://www.youtube.com/embed/dQw4w9WgXcQ"></iframe>')
        self.assertIn("video_no_schema", {f["code"] for f in r["findings"]})
        self.assertEqual(r["sitemap_rows"][0]["thumbnail_loc"], "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg")

    def test_rows_feed_video_sitemap(self):
        import sitemap_ext as sx
        rows = vc.check_page("https://s.test/demo", PAGE)["sitemap_rows"]
        xml, _ = sx.video_xml(rows)
        self.assertIn("<video:duration>120</video:duration>", xml)


class YouTubeSchema(unittest.TestCase):
    def test_video_schema_helper(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extensions" / "youtube"))
        import youtube as yt
        self.assertEqual(yt.best_thumbnail({"high": {"url": "h"}, "maxres": {"url": "m"}}), "m")
        vo, row = yt.video_schema("dQw4w9WgXcQ", "T", "", None, "2026-01-01T00:00:00Z", 3661, "https://s.test/p", True,
                                  [{"seconds": 0, "title": "Intro"}])
        self.assertEqual(vo["duration"], "PT1H1M1S")
        self.assertEqual(vo["@id"], "https://s.test/p#video")
        self.assertEqual(vo["hasPart"][0]["@type"], "Clip")
        self.assertEqual(row["player_loc"], "https://www.youtube.com/embed/dQw4w9WgXcQ")
        vo2, _ = yt.video_schema("dQw4w9WgXcQ", "T", "", None, None, 60, None, embeddable=False)
        self.assertNotIn("embedUrl", vo2)
        self.assertEqual(vo2["duration"], "PT1M")


if __name__ == "__main__":
    unittest.main()
