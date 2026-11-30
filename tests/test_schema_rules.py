"""Offline tests for scripts/schema_rules.py."""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import schema_rules as sr  # noqa: E402

TODAY = date(2026, 12, 1)


def codes(blocks, url="https://s.test/p"):
    return {f["code"] for f in sr.check_graph(blocks, url, TODAY)}


class Gtin(unittest.TestCase):
    def test_check_digits(self):
        self.assertTrue(sr.gtin_valid("4006381333931"))
        self.assertFalse(sr.gtin_valid("4006381333932"))
        self.assertTrue(sr.gtin_valid("012345678905"))
        self.assertTrue(sr.isbn_valid("9780306406157"))
        self.assertTrue(sr.isbn_valid("0306406152"))
        self.assertFalse(sr.isbn_valid("0306406153"))

    def test_duration(self):
        self.assertEqual(sr.iso_duration_seconds("PT1M30S"), 90)
        self.assertEqual(sr.iso_duration_seconds("PT1H"), 3600)
        self.assertIsNone(sr.iso_duration_seconds("90"))


class Product(unittest.TestCase):
    def test_good_product_clean(self):
        p = {"@type": "Product", "name": "Shoe", "image": "https://s.test/a.jpg", "sku": "SH-1", "gtin13": "4006381333931",
             "offers": {"@type": "Offer", "price": "199.00", "priceCurrency": "MYR", "availability": "https://schema.org/InStock"}}
        self.assertEqual(codes([p]), set())

    def test_bad_product(self):
        p = {"@type": "Product", "name": "Shoe", "image": False, "gtin12": "4006381333931",
             "offers": {"@type": "Offer", "price": "RM199", "priceCurrency": "RM", "availability": "in stock",
                        "priceValidUntil": "2025-01-01"}}
        c = codes([p])
        self.assertTrue({"product_image_false", "gtin_wrong_property", "offer_price_format", "offer_no_currency",
                         "offer_availability_invalid", "price_valid_until_past"} <= c, c)

    def test_product_group_variants(self):
        g = {"@type": "ProductGroup", "name": "Tee", "image": "x", "gtin13": "4006381333931",
             "variesBy": ["https://www.schema.org/size"],
             "hasVariant": [{"@type": "Product", "name": "Tee S", "gtin13": "4006381333931",
                             "offers": {"@type": "Offer", "priceSpecification": [{"@type": "UnitPriceSpecification", "price": 10, "priceCurrency": "USD"}],
                                        "validThrough": "1 December 2026"}}]}
        c = codes([g])
        self.assertTrue({"variesby_noncanonical_url", "variant_offer_no_availability", "variant_gtin_duplicated", "offer_date_not_iso"} <= c, c)

    def test_isbn_book(self):
        self.assertIn("isbn_without_book", codes([{"@type": "Product", "name": "B", "image": "x", "isbn": "9780306406157",
                                                   "offers": {"price": 1, "priceCurrency": "USD", "availability": "https://schema.org/InStock"}}]))

    def test_duplicate_graphs(self):
        p = {"@type": "Product", "name": "S", "image": "x", "offers": {"price": 1, "priceCurrency": "USD", "availability": "InStock"}}
        self.assertIn("jsonld_duplicate_product", codes([p, dict(p)]))
        self.assertIn("jsonld_duplicate_breadcrumblist", codes([{"@type": "BreadcrumbList"}, {"@type": "BreadcrumbList"}]))


class Local(unittest.TestCase):
    def test_types_file(self):
        t = sr.local_business_types()
        self.assertTrue({"Bakery", "Plumber", "Dentist", "AutoRepair"} <= t)

    def test_local_values(self):
        lb = {"@type": "Bakery", "name": "Roti", "telephone": [], "address": {"@type": "PostalAddress", "streetAddress": "1 Jalan",
              "addressCountry": "Malaysia"}, "geo": {"latitude": 0, "longitude": 0}, "url": "http://roti.test",
              "currenciesAccepted": "RM",
              "openingHoursSpecification": [{"dayOfWeek": "Monday", "opens": "09:00", "closes": "24:00"},
                                            {"dayOfWeek": "Tuesday", "opens": "22:00", "closes": "02:00"},
                                            {"dayOfWeek": ["Wednesday"], "opens": "09:00", "closes": "13:00"},
                                            {"dayOfWeek": ["Wednesday"], "opens": "12:00", "closes": "18:00"}]}
        c = codes([lb])
        self.assertTrue({"local_empty_telephone", "local_address_incomplete", "local_country_not_iso", "local_geo_zero",
                         "local_url_not_https", "local_currency_invalid", "hours_invalid", "hours_overnight", "hours_overlap",
                         "hours_no_special"} <= c, c)

    def test_phone_and_wrong_type(self):
        c = codes([{"@type": "Organization", "name": "O", "address": {"streetAddress": "x", "postalCode": "1", "addressCountry": "MY"},
                    "telephone": "03-1234 5678", "priceRange": "$$"}])
        self.assertIn("local_phone_format", c)
        self.assertIn("local_prop_wrong_type", c)

    def test_service_area(self):
        self.assertIn("local_service_area", codes([{"@type": "Plumber", "name": "P", "areaServed": "Selangor",
                                                     "address": {"addressCountry": "MY"}}]))


class Other(unittest.TestCase):
    def test_video(self):
        c = codes([{"@type": "VideoObject", "name": "V", "duration": "90", "uploadDate": "yesterday"}])
        self.assertTrue({"video_missing_prop", "video_no_url", "video_duration_invalid", "video_upload_date_invalid"} <= c, c)

    def test_news(self):
        self.assertIn("news_missing_prop", codes([{"@type": "ReportageNewsArticle", "headline": "H"}]))

    def test_org_and_person(self):
        c = codes([{"@type": "Organization", "name": "O", "foundingDate": "March 2020", "numberOfEmployees": "11-50",
                    "leiCode": "123", "publishingPrinciples": "/ethics"},
                   {"@type": "Person", "name": "P", "worksFor": "O"}])
        self.assertTrue({"org_founding_date_format", "org_employees_format", "org_lei_format", "org_policy_url_relative",
                         "person_worksfor_string"} <= c, c)

    def test_unresolved_id(self):
        c = codes([{"@graph": [{"@type": "WebPage", "@id": "https://s.test/p#webpage", "breadcrumb": {"@id": "https://s.test/p#breadcrumb"}}]}])
        self.assertIn("jsonld_unresolved_id", c)


if __name__ == "__main__":
    unittest.main()
