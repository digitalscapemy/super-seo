#!/usr/bin/env python3
"""schema_rules.py - value-level JSON-LD validators (Product/Offer, LocalBusiness, VideoObject, NewsArticle, Organization).

Used by crawl_audit.py, local_check.py and video_check.py; also runnable on its own:

  python schema_rules.py page.html            # local file
  python schema_rules.py https://example.com/p/shoe --json

Each finding is {"severity", "code", "message", "type"}. Rules come from Google's structured-data docs and from the
Yoast Product/Local/Video/News add-ons (see references/yoast-addons-premium.md), with Yoast's own output bugs
flagged too (variant offers without availability, www.schema.org in variesBy, non-ISO validThrough...).
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

AVAILABILITY = {"InStock", "OutOfStock", "PreOrder", "BackOrder", "Discontinued", "InStoreOnly", "LimitedAvailability",
                "OnlineOnly", "PreSale", "SoldOut", "OnlineOnly", "Reserved", "MadeToOrder"}
ITEM_CONDITION = {"NewCondition", "UsedCondition", "RefurbishedCondition", "DamagedCondition"}
NEWS_TYPES = {"NewsArticle", "AnalysisNewsArticle", "AskPublicNewsArticle", "BackgroundNewsArticle", "OpinionNewsArticle",
              "ReportageNewsArticle", "ReviewNewsArticle"}
CURRENCY = re.compile(r"^[A-Z]{3}$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_TYPES_FILE = Path(__file__).resolve().parents[1] / "references" / "localbusiness-types.json"
_LB_TYPES: set[str] | None = None


def local_business_types() -> set[str]:
    """schema.org LocalBusiness subtree (plus LocalBusiness itself)."""
    global _LB_TYPES
    if _LB_TYPES is None:
        try:
            data = json.loads(_TYPES_FILE.read_text(encoding="utf-8"))
            _LB_TYPES = set(data.get("LocalBusiness", [])) | {"LocalBusiness"}
        except (OSError, ValueError):
            _LB_TYPES = {"LocalBusiness"}
    return _LB_TYPES


def types_of(n: dict) -> list[str]:
    t = n.get("@type", [])
    t = [t] if isinstance(t, str) else [x for x in t if isinstance(x, str)] if isinstance(t, list) else []
    return [x.replace("https://schema.org/", "").replace("http://schema.org/", "") for x in t]


def nodes(obj) -> list[dict]:
    out = []

    def walk(o):
        if isinstance(o, dict):
            out.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return out


def top_nodes(obj) -> list[dict]:
    """Nodes at graph level (roots and @graph members), not nested property values."""
    out = []
    for o in (obj if isinstance(obj, list) else [obj]):
        if isinstance(o, dict):
            if isinstance(o.get("@graph"), list):
                out += [g for g in o["@graph"] if isinstance(g, dict)]
            else:
                out.append(o)
    return out


def as_list(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


def enum_name(v) -> str:
    s = str(v or "")
    return re.sub(r"^https?://(www\.)?schema\.org/", "", s)


def F(sev, code, msg, typ=""):
    return {"severity": sev, "code": code, "message": msg, "type": typ}


# ---------------------------------------------------------------- GTIN
def gtin_valid(code: str) -> bool:
    if not re.fullmatch(r"\d{8}|\d{12}|\d{13}|\d{14}", code):
        return False
    digits = [int(c) for c in code]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def isbn_valid(code: str) -> bool:
    c = code.replace("-", "").replace(" ", "").upper()
    if re.fullmatch(r"\d{13}", c):
        return gtin_valid(c) and c[:3] in ("978", "979")
    if re.fullmatch(r"\d{9}[\dX]", c):
        s = sum((10 - i) * (10 if ch == "X" else int(ch)) for i, ch in enumerate(c))
        return s % 11 == 0
    return False


def iso_duration_seconds(s: str) -> int | None:
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", str(s or "").strip())
    if not m or s.strip() in ("P", "PT"):
        return None
    d, h, mi, se = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + int(float(se or 0))


def _date(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(str(s)[:10])
        except ValueError:
            return None


# ---------------------------------------------------------------- Product / Offer
def check_offer(o: dict, where: str, today: date, is_variant=False) -> list[dict]:
    out = []
    t = types_of(o)
    if "AggregateOffer" in t:
        if o.get("lowPrice") in (None, "") and o.get("price") in (None, ""):
            out.append(F("high", "offer_no_price", f"{where}: AggregateOffer needs lowPrice.", "AggregateOffer"))
        if not CURRENCY.match(str(o.get("priceCurrency") or "")):
            out.append(F("high", "offer_no_currency", f"{where}: priceCurrency must be an ISO 4217 code (e.g. MYR, USD).", "AggregateOffer"))
        return out
    specs = [s for s in as_list(o.get("priceSpecification")) if isinstance(s, dict)]
    price = o.get("price")
    if price in (None, "") and not any(s.get("price") not in (None, "") for s in specs):
        out.append(F("high", "offer_no_price", f"{where}: Offer has no price (price or priceSpecification.price).", "Offer"))
    cur = o.get("priceCurrency") or next((s.get("priceCurrency") for s in specs if s.get("priceCurrency")), None)
    if not cur or not CURRENCY.match(str(cur)):
        out.append(F("high", "offer_no_currency", f"{where}: priceCurrency missing or not ISO 4217 ('{cur}').", "Offer"))
    if price not in (None, "") and not re.fullmatch(r"\d+(\.\d+)?", str(price).strip()):
        out.append(F("medium", "offer_price_format", f"{where}: price '{price}' should be a plain number (no currency symbol or comma).", "Offer"))
    av = o.get("availability")
    if av is None:
        out.append(F("medium", "variant_offer_no_availability" if is_variant else "offer_no_availability",
                     f"{where}: Offer has no availability (use https://schema.org/InStock etc.).", "Offer"))
    elif enum_name(av) not in AVAILABILITY:
        out.append(F("medium", "offer_availability_invalid", f"{where}: availability '{av}' is not a schema.org ItemAvailability value.", "Offer"))
    elif "www.schema.org" in str(av):
        out.append(F("low", "schema_url_noncanonical", f"{where}: use https://schema.org/… not www.schema.org.", "Offer"))
    if o.get("itemCondition") and enum_name(o["itemCondition"]) not in ITEM_CONDITION:
        out.append(F("low", "offer_condition_invalid", f"{where}: itemCondition '{o['itemCondition']}' is not a schema.org value.", "Offer"))
    for k in ("priceValidUntil", "validFrom", "validThrough"):
        for holder in [o] + specs:
            v = holder.get(k)
            if v and not ISO_DATE.match(str(v)):
                out.append(F("medium", "offer_date_not_iso", f"{where}: {k} '{v}' is not an ISO 8601 date.", "Offer"))
    pvu = _date(o.get("priceValidUntil")) if o.get("priceValidUntil") else None
    if pvu and pvu < today:
        out.append(F("low", "price_valid_until_past", f"{where}: priceValidUntil {o['priceValidUntil']} is in the past; Google may drop the price.", "Offer"))
    return out


def check_product(n: dict, today: date, page_ids: set[str]) -> list[dict]:
    out = []
    t = types_of(n)
    name = n.get("name") or "Product"
    if n.get("image") is False or n.get("image") == "false":
        out.append(F("high", "product_image_false", f"{name}: image is false (WooCommerce bug); give an image URL or ImageObject.", "Product"))
    elif not n.get("image"):
        out.append(F("medium", "product_no_image", f"{name}: no image (required for product rich results).", "Product"))
    sku = str(n.get("sku") or "")
    if not sku and "ProductGroup" not in t:
        out.append(F("info", "product_no_sku", f"{name}: no sku.", "Product"))
    gids = {k: str(n.get(k)).strip() for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "isbn", "mpn") if n.get(k)}
    if not gids and "ProductGroup" not in t:
        out.append(F("info", "product_no_identifier", f"{name}: no gtin/mpn/isbn. Add the real identifier if the product has one.", "Product"))
    for k, v in gids.items():
        if k in ("mpn",):
            continue
        if k == "isbn":
            if not isbn_valid(v):
                out.append(F("high", "isbn_invalid", f"{name}: isbn '{v}' fails its check digit.", "Product"))
            if "Book" not in t:
                out.append(F("low", "isbn_without_book", f"{name}: has an ISBN; type it as [\"Book\", \"Product\"].", "Product"))
            continue
        digits = re.sub(r"\D", "", v)
        if not gtin_valid(digits):
            out.append(F("high", "gtin_invalid", f"{name}: {k} '{v}' is not a valid GTIN (length 8/12/13/14 + check digit).", "Product"))
        elif k != "gtin" and k[4:] != str(len(digits)):
            out.append(F("medium", "gtin_wrong_property", f"{name}: {len(digits)}-digit code in {k}; use gtin{len(digits)} or gtin.", "Product"))
    if sku and sku.isdigit() and n.get("@id") and sku in str(n.get("@id")):
        out.append(F("low", "sku_looks_like_post_id", f"{name}: sku '{sku}' looks like a database ID; use the real SKU or omit it.", "Product"))
    for vb in as_list(n.get("variesBy")):
        if isinstance(vb, str) and re.match(r"^https?://www\.schema\.org/|^http://schema\.org/", vb):
            out.append(F("medium", "variesby_noncanonical_url", f"{name}: variesBy '{vb}' should be https://schema.org/… (no www).", "ProductGroup"))
    offers = [o for o in as_list(n.get("offers")) if isinstance(o, dict) and set(o) != {"@id"}]
    if "ProductGroup" not in t and not offers and not n.get("hasVariant"):
        out.append(F("high", "product_no_offers", f"{name}: no offers (needs price + availability for merchant listings).", "Product"))
    for i, o in enumerate(offers):
        out += check_offer(o, f"{name} offer {i + 1}", today)
    parent_ids = set(gids.values())
    for vi, v in enumerate(as_list(n.get("hasVariant"))):
        if not isinstance(v, dict) or set(v) == {"@id"}:
            continue
        vname = v.get("name") or f"{name} variant {vi + 1}"
        for o in as_list(v.get("offers")):
            if isinstance(o, dict):
                out += check_offer(o, vname, today, is_variant=True)
        vg = {str(v.get(k)).strip() for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14") if v.get(k)}
        if parent_ids and vg and vg <= parent_ids:
            out.append(F("medium", "variant_gtin_duplicated", f"{vname}: same GTIN as the parent; each variant needs its own.", "ProductGroup"))
    return out


# ---------------------------------------------------------------- LocalBusiness
def check_hours(specs, where: str) -> list[dict]:
    out = []
    per_day: dict[str, list[tuple[str, str]]] = {}
    has_special = False
    for s in as_list(specs):
        if not isinstance(s, dict):
            continue
        if s.get("validFrom") or s.get("validThrough"):
            has_special = True
        opens, closes = str(s.get("opens") or ""), str(s.get("closes") or "")
        for t, v in (("opens", opens), ("closes", closes)):
            if v and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?", v):
                out.append(F("medium", "hours_invalid", f"{where}: {t} '{v}' must be HH:MM (00:00-23:59; no 24:00).", "OpeningHoursSpecification"))
        days = [enum_name(d) for d in as_list(s.get("dayOfWeek"))]
        bad = [d for d in days if d not in DAYS and d != "PublicHolidays"]
        if bad:
            out.append(F("medium", "hours_invalid", f"{where}: dayOfWeek {bad} not a schema.org DayOfWeek.", "OpeningHoursSpecification"))
        if opens and closes and closes < opens and closes != "00:00":
            out.append(F("medium", "hours_overnight", f"{where}: closes {closes} before opens {opens}; split overnight hours into two specs.", "OpeningHoursSpecification"))
        if not s.get("validFrom"):
            for d in days:
                per_day.setdefault(d, []).append((opens[:5], closes[:5]))
    for d, ranges in per_day.items():
        rs = sorted(r for r in ranges if r[0] and r[1] and r != ("00:00", "00:00"))
        for a, b in zip(rs, rs[1:]):
            if b[0] < a[1]:
                out.append(F("medium", "hours_overlap", f"{where}: overlapping hours on {d} ({a[0]}-{a[1]} and {b[0]}-{b[1]}).", "OpeningHoursSpecification"))
    if specs and not has_special:
        out.append(F("info", "hours_no_special", f"{where}: no special/holiday hours (validFrom/validThrough). Add them before public holidays.", "OpeningHoursSpecification"))
    return out


def check_local_business(n: dict) -> list[dict]:
    out = []
    t = types_of(n)
    lb = local_business_types()
    is_lb = any(x in lb for x in t)
    name = n.get("name") or (t[0] if t else "LocalBusiness")
    addr = n.get("address")
    if isinstance(addr, dict) and set(addr) != {"@id"}:
        missing = [k for k in ("streetAddress", "postalCode", "addressCountry") if not addr.get(k)]
        if missing:
            if not addr.get("streetAddress") and n.get("areaServed"):
                out.append(F("info", "local_service_area", f"{name}: no street address but areaServed set (service-area business).", "PostalAddress"))
            else:
                out.append(F("medium", "local_address_incomplete", f"{name}: PostalAddress missing {', '.join(missing)}.", "PostalAddress"))
        c = addr.get("addressCountry")
        c = c.get("name") if isinstance(c, dict) else c
        if c and not re.fullmatch(r"[A-Z]{2}", str(c)):
            out.append(F("low", "local_country_not_iso", f"{name}: addressCountry '{c}' should be an ISO 3166-1 alpha-2 code (MY, SG, US).", "PostalAddress"))
    elif is_lb and not addr and not n.get("areaServed"):
        out.append(F("medium", "local_no_address", f"{name}: no address (or areaServed for a service-area business).", t[0] if t else ""))
    if "telephone" in n:
        tels = [x for x in as_list(n.get("telephone")) if str(x).strip()]
        if not tels:
            out.append(F("medium", "local_empty_telephone", f"{name}: telephone is empty; remove it or fill it.", t[0] if t else ""))
        for tel in tels:
            d = re.sub(r"[^\d+]", "", str(tel))
            if not re.fullmatch(r"\+\d{8,15}", d):
                out.append(F("low", "local_phone_format", f"{name}: telephone '{tel}' should use international format (+60 3-1234 5678).", t[0] if t else ""))
    geo = n.get("geo")
    if isinstance(geo, dict) and set(geo) != {"@id"}:
        try:
            lat, lng = float(geo.get("latitude")), float(geo.get("longitude"))
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                out.append(F("high", "local_geo_out_of_range", f"{name}: geo {lat},{lng} out of range.", "GeoCoordinates"))
            elif lat == 0 and lng == 0:
                out.append(F("high", "local_geo_zero", f"{name}: geo is 0,0 (placeholder).", "GeoCoordinates"))
            elif min(len(str(geo.get('latitude')).split('.')[-1]), len(str(geo.get('longitude')).split('.')[-1])) < 5:
                out.append(F("low", "local_geo_precision", f"{name}: use at least 5 decimal places for latitude/longitude.", "GeoCoordinates"))
        except (TypeError, ValueError):
            out.append(F("medium", "local_geo_invalid", f"{name}: latitude/longitude must be numbers.", "GeoCoordinates"))
    if not is_lb:
        for k in ("priceRange", "currenciesAccepted", "paymentAccepted"):
            if n.get(k):
                out.append(F("low", "local_prop_wrong_type", f"{name}: {k} only applies to LocalBusiness types, not {t}.", t[0] if t else ""))
    pr = n.get("priceRange")
    if pr and len(str(pr)) > 100:
        out.append(F("low", "local_price_range_long", f"{name}: priceRange is over 100 characters.", t[0] if t else ""))
    for cur in re.split(r"[,\s]+", str(n.get("currenciesAccepted") or "")):
        if cur and not CURRENCY.match(cur):
            out.append(F("low", "local_currency_invalid", f"{name}: currenciesAccepted '{cur}' is not ISO 4217.", t[0] if t else ""))
    u = n.get("url")
    if isinstance(u, str) and u and not u.startswith("https://"):
        out.append(F("low", "local_url_not_https", f"{name}: url should be an absolute https URL.", t[0] if t else ""))
    if n.get("openingHoursSpecification"):
        out += check_hours(n["openingHoursSpecification"], name)
    return out


# ---------------------------------------------------------------- Video / News / Organization / Person
def check_video(n: dict) -> list[dict]:
    out = []
    name = n.get("name") or "VideoObject"
    for k in ("name", "thumbnailUrl", "uploadDate"):
        if not n.get(k):
            out.append(F("high", "video_missing_prop", f"{name}: VideoObject missing {k}.", "VideoObject"))
    if not (n.get("contentUrl") or n.get("embedUrl")):
        out.append(F("high", "video_no_url", f"{name}: needs contentUrl or embedUrl so Google can fetch the video.", "VideoObject"))
    if n.get("duration"):
        s = iso_duration_seconds(n["duration"])
        if s is None:
            out.append(F("medium", "video_duration_invalid", f"{name}: duration '{n['duration']}' is not ISO 8601 (e.g. PT1M30S).", "VideoObject"))
        elif not 1 <= s <= 28800:
            out.append(F("medium", "video_duration_range", f"{name}: duration {s}s is outside 1-28800 seconds.", "VideoObject"))
    if n.get("uploadDate") and not ISO_DATE.match(str(n["uploadDate"])):
        out.append(F("medium", "video_upload_date_invalid", f"{name}: uploadDate must be ISO 8601 with time zone.", "VideoObject"))
    if n.get("description") and len(str(n["description"])) > 2048:
        out.append(F("low", "video_description_long", f"{name}: description over 2048 characters.", "VideoObject"))
    return out


def check_news(n: dict) -> list[dict]:
    t = [x for x in types_of(n) if x in NEWS_TYPES][0]
    out = [F("high" if k != "image" else "medium", "news_missing_prop", f"{t} missing {k}.", t)
           for k in ("headline", "datePublished", "author", "image") if not n.get(k)]
    if n.get("headline") and len(str(n["headline"])) > 110:
        out.append(F("low", "news_headline_long", f"{t}: headline over 110 characters.", t))
    if not n.get("dateModified"):
        out.append(F("info", "news_no_date_modified", f"{t}: add dateModified when the story is updated.", t))
    return out


def check_organization(n: dict) -> list[dict]:
    out = []
    name = n.get("name") or "Organization"
    fd = n.get("foundingDate")
    if fd and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", str(fd)):
        out.append(F("low", "org_founding_date_format", f"{name}: foundingDate '{fd}' should be YYYY, YYYY-MM or YYYY-MM-DD.", "Organization"))
    ne = n.get("numberOfEmployees")
    if isinstance(ne, (str, int)) and not re.fullmatch(r"\d+", str(ne)):
        out.append(F("low", "org_employees_format", f"{name}: numberOfEmployees should be a number or a QuantitativeValue (minValue/maxValue).", "Organization"))
    if n.get("description") and len(str(n["description"])) > 2000:
        out.append(F("low", "org_description_long", f"{name}: description over 2000 characters.", "Organization"))
    for k in ("publishingPrinciples", "ownershipFundingInfo", "actionableFeedbackPolicy", "correctionsPolicy", "ethicsPolicy",
              "diversityPolicy", "diversityStaffingReport", "masthead", "noBylinesPolicy", "unnamedSourcesPolicy",
              "verificationFactCheckingPolicy", "missionCoveragePrioritiesPolicy"):
        v = n.get(k)
        if isinstance(v, str) and v and not v.startswith("http"):
            out.append(F("low", "org_policy_url_relative", f"{name}: {k} must be an absolute URL.", "Organization"))
    lei = n.get("leiCode")
    if lei and not re.fullmatch(r"[A-Z0-9]{18}\d{2}", str(lei)):
        out.append(F("low", "org_lei_format", f"{name}: leiCode '{lei}' is not a 20-character LEI.", "Organization"))
    duns = n.get("duns")
    if duns and not re.fullmatch(r"\d{9}", re.sub(r"-", "", str(duns))):
        out.append(F("low", "org_duns_format", f"{name}: duns should be 9 digits.", "Organization"))
    return out


def check_person(n: dict) -> list[dict]:
    out = []
    name = n.get("name") or "Person"
    if isinstance(n.get("worksFor"), str):
        out.append(F("low", "person_worksfor_string", f"{name}: worksFor is a string; reference the Organization by @id.", "Person"))
    return out


# ---------------------------------------------------------------- page-level
def check_graph(blocks: list, page_url: str = "", today: date | None = None) -> list[dict]:
    """blocks: parsed JSON-LD values (one per <script>)."""
    today = today or datetime.now(timezone.utc).date()
    out = []
    all_nodes = [n for b in blocks for n in nodes(b)]
    tops = [n for b in blocks for n in top_nodes(b)]
    ids = {n["@id"] for n in all_nodes if isinstance(n.get("@id"), str) and set(n) != {"@id"}}
    seen = set()
    for n in all_nodes:
        if id(n) in seen or set(n) == {"@id"}:
            continue
        seen.add(id(n))
        t = types_of(n)
        if any(x in ("Product", "ProductGroup") for x in t):
            out += check_product(n, today, ids)
        if any(x in local_business_types() for x in t) or (any(x in ("Organization", "Place") for x in t) and (n.get("address") or n.get("geo"))):
            out += check_local_business(n)
        if "VideoObject" in t:
            out += check_video(n)
        if any(x in NEWS_TYPES for x in t):
            out += check_news(n)
        if any(x in ("Organization", "Corporation", "NewsMediaOrganization", "OnlineBusiness", "OnlineStore") for x in t):
            out += check_organization(n)
        if "Person" in t:
            out += check_person(n)
    counts: dict[str, int] = {}
    for n in tops:
        for x in types_of(n):
            counts[x] = counts.get(x, 0) + 1
    for x in ("Product", "BreadcrumbList", "ProductGroup"):
        if counts.get(x, 0) > 1:
            out.append(F("medium", f"jsonld_duplicate_{x.lower()}", f"{counts[x]} separate {x} graphs on one page (theme + plugin?). Keep one.", x))
    page_base = page_url.split("#")[0]
    for n in all_nodes:
        if set(n) == {"@id"} and isinstance(n["@id"], str):
            ref = n["@id"]
            if page_base and ref.startswith(page_base + "#") and ref not in ids:
                out.append(F("low", "jsonld_unresolved_id", f"Reference to {ref} but no node on this page defines it.", ""))
    # dedupe
    uniq, keys = [], set()
    for f in out:
        k = (f["code"], f["message"])
        if k not in keys:
            keys.add(k)
            uniq.append(f)
    return uniq


def parse_blocks(raws: list[str]) -> list:
    out = []
    for r in raws:
        try:
            out.append(json.loads(r))
        except ValueError:
            continue
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="URL or local .html / .json file")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-private", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    url = ""
    if re.match(r"https?://", a.source):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from urllib.parse import urlparse
        from crawl_audit import fetch, UA_DEFAULT, set_network_mode
        set_network_mode(urlparse(a.source).hostname, a.allow_private)
        r = fetch(a.source, UA_DEFAULT)
        html, url = r["body"], r.get("final_url") or a.source
    else:
        html = Path(a.source).read_text(encoding="utf-8", errors="replace")
    if a.source.endswith(".json"):
        blocks = [json.loads(html)]
    else:
        raws = re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I)
        blocks = parse_blocks(raws)
    res = check_graph(blocks, url)
    if a.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"# Schema rules: {a.source} — {len(res)} finding(s)\n")
        for f in res:
            print(f"- **{f['severity']}** `{f['code']}`: {f['message']}")


if __name__ == "__main__":
    main()
