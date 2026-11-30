#!/usr/bin/env python3
"""local_schema_gen.py - LocalBusiness JSON-LD per location, a locations-hub ItemList, and an optional KML file.

Input: locations.json (list of objects) or locations.csv with these keys (missing ones are skipped, never emitted empty):
  name, url (location page), type (schema.org type, default LocalBusiness), street, street2, city, region, postal_code,
  country (ISO alpha-2), phone, email, lat, lng, price_range, currencies, payment, area_served, image, logo, same_as
  (comma-separated), timezone, hours (see below), special_hours (JSON list of {date|from,to, opens, closes} or "closed")
Hours: "Mon-Fri 09:00-13:00,14:00-18:00; Sat 10:00-14:00; Sun closed" - a break gives TWO specs (Yoast drops it),
"24h" gives 00:00-23:59, days with identical hours are grouped.

  python local_schema_gen.py locations.csv --site https://acme.my --org-name "Acme Sdn Bhd" --out .seo/local/
  python local_schema_gen.py locations.json --site https://acme.my --hub https://acme.my/locations --kml

@id scheme (stable, Yoast-compatible): {page}#place, {page}#address, parentOrganization -> {site}/#organization,
hub list {hub}#list. Writes <slug>.jsonld per location, hub-itemlist.jsonld, locations.kml (with --kml).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import schema_rules  # noqa: E402

DAY_ALIASES = {"mon": "Monday", "tue": "Tuesday", "tues": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "thur": "Thursday",
               "thurs": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
               "isnin": "Monday", "selasa": "Tuesday", "rabu": "Wednesday", "khamis": "Thursday", "jumaat": "Friday",
               "sabtu": "Saturday", "ahad": "Sunday"}
DAYS = schema_rules.DAYS


def _day(tok: str) -> str:
    t = tok.strip().lower().rstrip(".")
    if t.capitalize() in DAYS:
        return t.capitalize()
    if t in DAY_ALIASES:
        return DAY_ALIASES[t]
    raise ValueError(f"unknown day '{tok}'")


def _hm(s: str) -> str:
    s = s.strip().replace(".", ":")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s, re.I)
    if not m:
        raise ValueError(f"bad time '{s}'")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h == 24 and mi == 0:
        return "23:59"
    return f"{h:02d}:{mi:02d}"


def parse_hours(spec: str) -> dict[str, list[tuple[str, str]]]:
    """'Mon-Fri 09:00-18:00; Sat 10:00-14:00; Sun closed' -> {day: [(opens, closes), ...]} (closed = [])."""
    out: dict[str, list[tuple[str, str]]] = {}
    for part in re.split(r"[;\n]+", spec or ""):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^([A-Za-z.,\s-]+?)\s+(.+)$", part)
        if not m:
            raise ValueError(f"bad hours segment '{part}'")
        days_s, times_s = m.group(1), m.group(2).strip()
        days: list[str] = []
        for chunk in days_s.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            if "-" in chunk:
                a, b = (_day(x) for x in chunk.split("-", 1))
                i, j = DAYS.index(a), DAYS.index(b)
                rng = DAYS[i:j + 1] if i <= j else DAYS[i:] + DAYS[:j + 1]
                days += rng
            else:
                days.append(_day(chunk))
        if times_s.lower() in ("closed", "tutup"):
            ranges: list[tuple[str, str]] = []
        elif times_s.lower() in ("24h", "24 hours", "24/7", "open 24 hours"):
            ranges = [("00:00", "23:59")]
        else:
            ranges = []
            for r in times_s.split(","):
                a, b = re.split(r"\s*[-–]\s*", r.strip(), maxsplit=1)
                o, c = _hm(a), _hm(b)
                if c < o and c != "00:00":  # overnight: split at midnight
                    ranges += [(o, "23:59"), ("00:00", c)]
                else:
                    ranges.append((o, "23:59" if c == "00:00" else c))
        for d in days:
            out[d] = ranges
    return out


def hours_specs(hours: dict[str, list[tuple[str, str]]]) -> list[dict]:
    """Group days with identical ranges; one spec per (range, day-group). Closed days are omitted (absence = closed)."""
    groups: dict[tuple, list[str]] = {}
    for d in DAYS:
        if d in hours and hours[d]:
            groups.setdefault(tuple(hours[d]), []).append(d)
    specs = []
    for ranges, days in groups.items():
        for o, c in ranges:
            specs.append({"@type": "OpeningHoursSpecification", "dayOfWeek": days if len(days) > 1 else days[0], "opens": o, "closes": c})
    return specs


def special_specs(raw) -> list[dict]:
    if not raw:
        return []
    items = json.loads(raw) if isinstance(raw, str) else raw
    out = []
    for it in items:
        frm = it.get("from") or it.get("date")
        to = it.get("to") or it.get("date")
        if str(it.get("opens", "")).lower() == "closed" or it.get("closed"):
            o, c = "00:00", "00:00"
        else:
            o, c = _hm(str(it["opens"])), _hm(str(it["closes"]))
        out.append({"@type": "OpeningHoursSpecification", "opens": o, "closes": c, "validFrom": frm, "validThrough": to})
    return out


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "location"


def build_location(loc: dict, site: str, org_name: str | None) -> dict:
    page = (loc.get("url") or "").strip() or f"{site.rstrip('/')}/locations/{slugify(loc.get('name', ''))}"
    t = loc.get("type") or "LocalBusiness"
    node: dict = {"@context": "https://schema.org", "@type": t, "@id": f"{page}#place", "name": loc["name"], "url": page,
                  "parentOrganization": {"@id": f"{site.rstrip('/')}/#organization"}}
    addr = {"@type": "PostalAddress", "@id": f"{page}#address"}
    street = ", ".join(x for x in (loc.get("street"), loc.get("street2")) if x)
    for k, v in (("streetAddress", street), ("addressLocality", loc.get("city")), ("addressRegion", loc.get("region")),
                 ("postalCode", loc.get("postal_code")), ("addressCountry", (loc.get("country") or "").upper() or None)):
        if v:
            addr[k] = v
    if len(addr) > 2:
        node["address"] = addr
    if loc.get("phone"):
        node["telephone"] = loc["phone"]
    if loc.get("email"):
        node["email"] = loc["email"]
    if loc.get("lat") not in (None, "") and loc.get("lng") not in (None, ""):
        node["geo"] = {"@type": "GeoCoordinates", "latitude": float(loc["lat"]), "longitude": float(loc["lng"])}
        node["hasMap"] = f"https://www.google.com/maps/search/?api=1&query={float(loc['lat'])},{float(loc['lng'])}"
    is_lb = t in schema_rules.local_business_types()
    for k, src in (("priceRange", "price_range"), ("currenciesAccepted", "currencies"), ("paymentAccepted", "payment")):
        if loc.get(src) and is_lb:
            node[k] = loc[src]
    if loc.get("area_served"):
        node["areaServed"] = [a.strip() for a in str(loc["area_served"]).split(",") if a.strip()]
    for k in ("image", "logo"):
        if loc.get(k):
            node[k] = loc[k]
    if loc.get("same_as"):
        node["sameAs"] = [s.strip() for s in str(loc["same_as"]).split(",") if s.strip()]
    specs = hours_specs(parse_hours(loc["hours"])) if loc.get("hours") else []
    specs += special_specs(loc.get("special_hours"))
    if specs:
        node["openingHoursSpecification"] = specs
    return node


def build_hub(nodes: list[dict], hub: str) -> dict:
    return {"@context": "https://schema.org", "@type": "ItemList", "@id": f"{hub}#list", "mainEntityOfPage": {"@id": hub},
            "itemListElement": [{"@type": "ListItem", "position": i, "url": n["url"], "name": n["name"]} for i, n in enumerate(nodes, 1)]}


def build_kml(nodes: list[dict], title: str) -> str:
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:atom="http://www.w3.org/2005/Atom">',
         f"<Document><name>{escape(title)}</name><open>1</open><Folder>"]
    for n in nodes:
        if "geo" not in n:
            continue
        a = n.get("address", {})
        addr = ", ".join(str(a[k]) for k in ("streetAddress", "postalCode", "addressLocality", "addressCountry") if a.get(k))
        L.append("<Placemark>")
        L.append(f"<name><![CDATA[{n['name']}]]></name>")
        L.append(f'<atom:link href="{escape(n["url"])}"/>')
        if addr:
            L.append(f"<address><![CDATA[{addr}]]></address>")
        if n.get("telephone"):
            L.append(f"<phoneNumber><![CDATA[{n['telephone']}]]></phoneNumber>")
        L.append(f"<Point><coordinates>{n['geo']['longitude']},{n['geo']['latitude']},0</coordinates></Point>")
        L.append("</Placemark>")
    L.append("</Folder></Document></kml>")
    return "\n".join(L) + "\n"


def load_locations(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        return data.get("locations", data) if isinstance(data, dict) else data
    return [{k.strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(text.splitlines())]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="locations.json or locations.csv")
    ap.add_argument("--site", required=True, help="site origin, e.g. https://acme.my (for the Organization @id)")
    ap.add_argument("--org-name", default=None)
    ap.add_argument("--hub", default=None, help="URL of the locations hub page (writes hub-itemlist.jsonld)")
    ap.add_argument("--kml", action="store_true", help="also write locations.kml")
    ap.add_argument("--out", default=None, help="output folder (default: print JSON)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    locs = load_locations(Path(a.file))
    nodes, problems = [], []
    for loc in locs:
        try:
            n = build_location(loc, a.site, a.org_name)
        except (KeyError, ValueError) as e:
            problems.append(f"{loc.get('name', '?')}: {e}")
            continue
        nodes.append(n)
        for f in schema_rules.check_local_business(n):
            if f["severity"] in ("high", "medium", "low"):
                problems.append(f"{n['name']}: {f['message']}")
    out = {"locations": nodes}
    if a.hub:
        out["hub"] = build_hub(nodes, a.hub)
    if a.out:
        d = Path(a.out)
        d.mkdir(parents=True, exist_ok=True)
        for n in nodes:
            (d / f"{slugify(n['name'])}.jsonld").write_text(json.dumps(n, indent=2, ensure_ascii=False), encoding="utf-8")
        if a.hub:
            (d / "hub-itemlist.jsonld").write_text(json.dumps(out["hub"], indent=2, ensure_ascii=False), encoding="utf-8")
        if a.kml:
            (d / "locations.kml").write_text(build_kml(nodes, f"Locations for {a.org_name or a.site}"), encoding="utf-8")
        print(f"wrote {len(nodes)} location file(s) to {d}" + (" + hub-itemlist.jsonld" if a.hub else "") + (" + locations.kml" if a.kml else ""))
    else:
        if a.kml:
            out["kml"] = build_kml(nodes, f"Locations for {a.org_name or a.site}")
        print(json.dumps(out, indent=2, ensure_ascii=False))
    for pr in problems:
        print(f"warning: {pr}", file=sys.stderr)
    return 1 if any("could not" in p for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
