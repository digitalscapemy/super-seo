"""Offline tests for scripts/local_schema_gen.py and the Yoast Local rules in local_check.py."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import local_schema_gen as lg  # noqa: E402
import local_check as lc  # noqa: E402
import schema_rules as sr  # noqa: E402

LOC = {"name": "Acme Bangsar", "url": "https://acme.my/locations/bangsar", "type": "Bakery", "street": "12 Jalan Telawi",
       "city": "Kuala Lumpur", "postal_code": "59100", "country": "my", "phone": "+60 3-2282 1234", "lat": "3.13212",
       "lng": "101.67101", "price_range": "$$", "hours": "Mon-Fri 08:00-13:00,14:00-18:00; Sat 09:00-14:00; Sun closed",
       "special_hours": '[{"date": "2026-12-25", "opens": "closed"}]'}


class Hours(unittest.TestCase):
    def test_split_hours_two_specs(self):
        specs = lg.hours_specs(lg.parse_hours("Mon-Fri 08:00-13:00,14:00-18:00; Sat 9am-2pm; Sun closed"))
        weekday = [s for s in specs if isinstance(s["dayOfWeek"], list)]
        self.assertEqual([(s["opens"], s["closes"]) for s in weekday], [("08:00", "13:00"), ("14:00", "18:00")])
        self.assertEqual(weekday[0]["dayOfWeek"], ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"])
        sat = [s for s in specs if s["dayOfWeek"] == "Saturday"][0]
        self.assertEqual((sat["opens"], sat["closes"]), ("09:00", "14:00"))
        self.assertFalse(any(s["dayOfWeek"] == "Sunday" for s in specs))

    def test_24h_overnight_and_malay_days(self):
        h = lg.parse_hours("Isnin-Ahad 24h")
        self.assertEqual(h["Sunday"], [("00:00", "23:59")])
        h = lg.parse_hours("Fri 22:00-02:00")
        self.assertEqual(h["Friday"], [("22:00", "23:59"), ("00:00", "02:00")])


class Build(unittest.TestCase):
    def test_location_node_valid(self):
        n = lg.build_location(LOC, "https://acme.my", "Acme Sdn Bhd")
        self.assertEqual(n["@id"], "https://acme.my/locations/bangsar#place")
        self.assertEqual(n["parentOrganization"], {"@id": "https://acme.my/#organization"})
        self.assertEqual(n["address"]["addressCountry"], "MY")
        self.assertEqual(n["priceRange"], "$$")
        codes = {f["code"] for f in sr.check_local_business(n)}
        self.assertEqual(codes - {"hours_no_special"}, set())
        self.assertNotIn("hours_no_special", codes)  # special hours present

    def test_no_empty_props(self):
        n = lg.build_location({"name": "X", "type": "Organization", "price_range": "$$"}, "https://a.test", None)
        self.assertNotIn("telephone", n)
        self.assertNotIn("address", n)
        self.assertNotIn("priceRange", n)  # not a LocalBusiness type

    def test_hub_and_kml(self):
        n = lg.build_location(LOC, "https://acme.my", None)
        hub = lg.build_hub([n], "https://acme.my/locations")
        self.assertEqual(hub["@id"], "https://acme.my/locations#list")
        self.assertEqual(hub["itemListElement"][0]["position"], 1)
        kml = lg.build_kml([n], "Acme")
        self.assertIn("<coordinates>101.67101,3.13212,0</coordinates>", kml)


class LocalCheck(unittest.TestCase):
    def page(self, url, ld, body="", title="Acme"):
        html = (f"<html><head><title>{title}</title><script type='application/ld+json'>{ld}</script></head>"
                f"<body><main><h1>{title}</h1><p>{body}</p></main></body></html>")
        return lc.page_signals(url, html)

    def test_bakery_recognised_and_values(self):
        ld = '{"@type":"Bakery","name":"Roti","telephone":[],"address":{"streetAddress":"1 Jalan","addressCountry":"Malaysia"}}'
        res = lc.analyse([self.page("https://r.test/", ld)], None, None)
        codes = {f["code"] for f in res["findings"]}
        self.assertNotIn("no_local_business_schema", codes)
        self.assertIn("local_empty_telephone", codes)
        self.assertIn("local_country_not_iso", codes)

    def test_location_page_city_rules(self):
        ld = ('{"@type":"Dentist","name":"D","address":{"streetAddress":"Jalan Ampang 10","postalCode":"50450",'
              '"addressLocality":"Kuala Lumpur","addressCountry":"MY"},'
              '"openingHoursSpecification":[{"dayOfWeek":"Monday","opens":"09:00","closes":"17:00"}]}')
        pg = self.page("https://d.test/locations/ampang", ld, body="Visit our clinic.", title="Dentist clinic")
        codes = {f["code"] for f in lc.analyse([pg], None, None)["findings"]}
        self.assertTrue({"local_city_not_in_title", "local_city_not_in_slug", "local_address_not_visible", "local_hours_not_visible"} <= codes, codes)

    def test_hub_coverage(self):
        ld = '{"@type":"Store","name":"S%d","address":{"streetAddress":"x","postalCode":"1","addressCountry":"MY","addressLocality":"Ipoh"}}'
        a = self.page("https://s.test/locations/ipoh", ld % 1, title="Store Ipoh")
        b = self.page("https://s.test/locations/ipoh-2", ld % 2, title="Store Ipoh 2")
        hub_html = "<html><body><main><a href='/locations/ipoh'>Ipoh</a></main></body></html>"
        hub = lc.page_signals("https://s.test/locations", hub_html)
        codes = {f["code"] for f in lc.analyse([a, b, hub], None, None)["findings"]}
        self.assertTrue({"local_hub_missing_links", "local_hub_no_itemlist", "local_no_parent_org"} <= codes, codes)


if __name__ == "__main__":
    unittest.main()
