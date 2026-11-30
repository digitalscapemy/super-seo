"""Offline tests for the Yoast-derived checks added to crawl_audit.audit_page (robots, canonical, OG product, crawl waste)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import crawl_audit as ca  # noqa: E402
from test_core_crawl import page_html, res_for, codes  # noqa: E402

PRODUCT_LD = ('{"@context":"https://schema.org","@type":"Product","name":"Shoe","image":"https://acme.test/s.jpg","sku":"S1",'
              '"gtin13":"4006381333931","offers":{"@type":"Offer","price":"199.00","priceCurrency":"MYR",'
              '"availability":"https://schema.org/InStock"}}')


class YoastChecks(unittest.TestCase):
    def test_max_image_preview(self):
        self.assertIn("robots_no_large_image_preview", codes(ca.audit_page(res_for(page_html()), "acme.test")))
        ok = page_html(robots_meta="index, follow, max-image-preview:large")
        self.assertNotIn("robots_no_large_image_preview", codes(ca.audit_page(res_for(ok), "acme.test")))

    def test_canonical_tracking_params(self):
        html = page_html(canonical="https://acme.test/pricing?utm_source=x")
        self.assertEqual(codes(ca.audit_page(res_for(html), "acme.test"))["canonical_tracking_params"], "medium")

    def test_og_price_mismatch_and_type(self):
        head = ('<meta property="og:type" content="website"><meta property="product:price:amount" content="149.00">'
                '<meta property="product:price:currency" content="MYR"><meta property="product:availability" content="out of stock">')
        c = codes(ca.audit_page(res_for(page_html(head_extra=head, jsonld=PRODUCT_LD)), "acme.test"))
        self.assertEqual(c["og_price_mismatch"], "high")
        self.assertIn("og_availability_mismatch", c)
        self.assertIn("og_type_not_product", c)

    def test_og_price_match_clean(self):
        head = '<meta property="og:type" content="product"><meta property="product:price:amount" content="199">'
        c = codes(ca.audit_page(res_for(page_html(head_extra=head, jsonld=PRODUCT_LD)), "acme.test"))
        self.assertNotIn("og_price_mismatch", c)
        self.assertNotIn("og_type_not_product", c)

    def test_schema_rules_wired(self):
        bad = PRODUCT_LD.replace('"MYR"', '"RM"')
        self.assertIn("offer_no_currency", codes(ca.audit_page(res_for(page_html(jsonld=bad)), "acme.test")))

    def test_og_locale_and_video(self):
        head = '<meta property="og:locale" content="ms-MY"><meta property="og:video" content="https://youtube.com/embed/x">'
        c = codes(ca.audit_page(res_for(page_html(head_extra=head)), "acme.test"))
        self.assertIn("og_locale_format", c)
        self.assertIn("og_locale_mismatch", c)
        self.assertIn("og_video_no_type", c)

    def test_crawl_waste(self):
        head = ('<link rel="shortlink" href="https://acme.test/?p=1"><link rel="EditURI" type="application/rsd+xml" href="/x">'
                '<meta name="generator" content="WordPress 6.9">')
        body = '<a href="/pricing?utm_source=nav">Pricing</a><a href="/?s=invoice">Search</a>'
        page = ca.audit_page(res_for(page_html(head_extra=head, body_extra=body)), "acme.test")
        c = codes(page)
        self.assertIn("head_bloat", c)
        self.assertEqual(c["internal_links_tracking_params"], "medium")
        self.assertIn("internal_search_links", c)

    def test_googlebot_news(self):
        page = ca.audit_page(res_for(page_html(head_extra='<meta name="Googlebot-News" content="noindex">')), "acme.test")
        self.assertTrue(page["googlebot_news_noindex"])

    def test_store_hint(self):
        self.assertTrue(ca.STORE_PATH_HINT.match("/checkout/"))
        self.assertTrue(ca.STORE_PATH_HINT.match("/my-account"))
        self.assertFalse(ca.STORE_PATH_HINT.match("/blog/checkout-tips"))


if __name__ == "__main__":
    unittest.main()
