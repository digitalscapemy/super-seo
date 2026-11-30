"""sitemap_ext.py - News, Video, Image and hreflang (xhtml:link) sitemap extensions for sitemap_gen.py.

Generation rules follow Google's sitemap extensions and Yoast News/Video/WPML behaviour (see
references/yoast-addons-premium.md), minus Yoast's bugs (non-standard <video:width>, blacklist filtering, http: for
protocol-relative URLs). Validation rules are applied by sitemap_gen.py --validate.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from xml.sax.saxutils import escape

NS_SM = "http://www.sitemaps.org/schemas/sitemap/0.9"
NS_NEWS = "http://www.google.com/schemas/sitemap-news/0.9"
NS_VIDEO = "http://www.google.com/schemas/sitemap-video/1.1"
NS_IMAGE = "http://www.google.com/schemas/sitemap-image/1.1"
NS_XHTML = "http://www.w3.org/1999/xhtml"
NEWS_WINDOW_H = 48
NEWS_MAX = 1000
VIDEO_TAGS = ["thumbnail_loc", "title", "description", "content_loc", "player_loc", "duration", "expiration_date", "rating",
              "view_count", "publication_date", "family_friendly", "restriction", "platform", "requires_subscription",
              "uploader", "live", "tag"]  # whitelist, in Google's documented order
DEPRECATED_NEWS = {"keywords", "genres", "access", "geo_locations"}


def cdata(s: str) -> str:
    return "<![CDATA[" + str(s).replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _abs(u: str) -> str:
    return "https:" + u if u and u.startswith("//") else u


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            d = datetime.strptime(str(s)[:10], "%Y-%m-%d")
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _w3c(d: datetime) -> str:
    return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- generation
def news_xml(items: list[dict], publication: str, language: str, now: datetime | None = None) -> tuple[str | None, list[dict]]:
    """items: {loc, title, published, [language], [stock_tickers], [noindex], [googlebot_news_noindex]}."""
    now = now or datetime.now(timezone.utc)
    findings = []
    keep = []
    for it in items:
        if it.get("noindex") or it.get("googlebot_news_noindex"):
            continue
        pub = _parse_dt(it.get("published"))
        if not pub:
            findings.append({"severity": "info", "code": "news_no_date", "message": f"{it.get('loc')}: no publish date; skipped"})
            continue
        if now - pub > timedelta(hours=NEWS_WINDOW_H) or pub - now > timedelta(hours=1):
            continue
        keep.append((pub, it))
    keep.sort(key=lambda x: x[0], reverse=True)
    if len(keep) > NEWS_MAX:
        findings.append({"severity": "info", "code": "news_capped", "message": f"{len(keep)} recent articles; kept the newest {NEWS_MAX}"})
        keep = keep[:NEWS_MAX]
    if not keep:
        return None, findings + [{"severity": "info", "code": "news_empty",
                                  "message": "no articles published in the last 48 hours; do not list an empty news sitemap in the index"}]
    L = ['<?xml version="1.0" encoding="UTF-8"?>', f'<urlset xmlns="{NS_SM}" xmlns:news="{NS_NEWS}">']
    for pub, it in keep:
        lang = (it.get("language") or language or "en").lower().split("-")[0].split("_")[0][:3]
        L.append("  <url>")
        L.append(f"    <loc>{escape(it['loc'])}</loc>")
        L.append("    <news:news>")
        L.append(f"      <news:publication><news:name>{escape(publication)}</news:name><news:language>{escape(lang)}</news:language></news:publication>")
        L.append(f"      <news:publication_date>{_w3c(pub)}</news:publication_date>")
        L.append(f"      <news:title>{cdata(it.get('title') or '')}</news:title>")
        tick = [t.strip() for t in str(it.get("stock_tickers") or "").split(",") if t.strip()][:5]
        if tick:
            L.append(f"      <news:stock_tickers>{cdata(', '.join(tick))}</news:stock_tickers>")
        L.append("    </news:news>")
        L.append("  </url>")
    L.append("</urlset>")
    return "\n".join(L) + "\n", findings


def video_xml(rows: list[dict]) -> tuple[str, list[dict]]:
    """rows: {loc (page), thumbnail_loc, title, description, content_loc|player_loc, duration (s), ...}."""
    findings = []
    by_page: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("noindex"):
            continue
        if not r.get("thumbnail_loc") or not (r.get("content_loc") or r.get("player_loc")) or not r.get("title"):
            findings.append({"severity": "medium", "code": "video_row_incomplete",
                             "message": f"{r.get('loc')}: video needs thumbnail_loc, title and content_loc or player_loc; skipped"})
            continue
        by_page.setdefault(r["loc"], []).append(r)
    L = ['<?xml version="1.0" encoding="UTF-8"?>', f'<urlset xmlns="{NS_SM}" xmlns:video="{NS_VIDEO}">']
    for loc, vids in by_page.items():
        L.append("  <url>")
        L.append(f"    <loc>{escape(loc)}</loc>")
        for v in vids:
            L.append("    <video:video>")
            for k in VIDEO_TAGS:
                val = v.get(k)
                if val in (None, "", []):
                    continue
                if k == "description":
                    val = str(val)[:2048] or v.get("title")
                if k in ("title", "description"):
                    L.append(f"      <video:{k}>{cdata(val)}</video:{k}>")
                elif k == "tag":
                    for tg in (val if isinstance(val, list) else str(val).split(","))[:32]:
                        if str(tg).strip():
                            L.append(f"      <video:tag>{cdata(str(tg).strip())}</video:tag>")
                elif k == "uploader":
                    info = v.get("uploader_info")
                    attr = f' info="{escape(info)}"' if info else ""
                    L.append(f"      <video:uploader{attr}>{escape(str(val))}</video:uploader>")
                elif k == "duration":
                    try:
                        d = int(float(val))
                    except (TypeError, ValueError):
                        continue
                    if 1 <= d <= 28800:
                        L.append(f"      <video:duration>{d}</video:duration>")
                elif k == "family_friendly":
                    L.append(f"      <video:family_friendly>{'no' if str(val).lower() in ('no', 'false', '0') else 'yes'}</video:family_friendly>")
                elif k == "rating":
                    try:
                        L.append(f"      <video:rating>{min(5.0, max(0.0, float(val))):.1f}</video:rating>")
                    except ValueError:
                        pass
                elif k in ("thumbnail_loc", "content_loc", "player_loc"):
                    L.append(f"      <video:{k}>{escape(_abs(str(val)))}</video:{k}>")
                else:
                    L.append(f"      <video:{k}>{escape(str(val))}</video:{k}>")
            L.append("    </video:video>")
        L.append("  </url>")
    L.append("</urlset>")
    return "\n".join(L) + "\n", findings


def extra_blocks(e: dict) -> str:
    """image:image and xhtml:link children for a normal <url> entry."""
    out = []
    for href_lang, href in e.get("alternates") or []:
        out.append(f'    <xhtml:link rel="alternate" hreflang="{escape(href_lang)}" href="{escape(href)}"/>\n')
    for img in (e.get("images") or [])[:1000]:
        out.append(f"    <image:image><image:loc>{escape(_abs(img))}</image:loc></image:image>\n")
    return "".join(out)


def urlset_head(entries: list[dict]) -> str:
    ns = f'xmlns="{NS_SM}"'
    if any(e.get("alternates") for e in entries):
        ns += f' xmlns:xhtml="{NS_XHTML}"'
    if any(e.get("images") for e in entries):
        ns += f' xmlns:image="{NS_IMAGE}"'
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset {ns}>\n'


def apply_alternates(entries: list[dict], rows: list[dict], noindex: set[str] | None = None) -> list[dict]:
    """rows: {loc, lang, href}. Builds full reciprocal sets per cluster (WPML rule): self-reference included,
    missing translations simply absent, noindex alternates dropped, x-default only when given."""
    noindex = noindex or set()
    clusters: dict[str, dict[str, str]] = {}
    member_of: dict[str, str] = {}
    for r in rows:
        loc, lang, href = r["loc"].strip(), r["lang"].strip(), r["href"].strip()
        cid = member_of.get(loc) or member_of.get(href) or loc
        cl = clusters.setdefault(cid, {})
        if href not in noindex:
            cl[lang] = href
        member_of[loc] = member_of[href] = cid
    findings = []
    for e in entries:
        cid = member_of.get(e["loc"])
        if not cid:
            continue
        cl = clusters[cid]
        if e["loc"] not in cl.values():
            findings.append({"severity": "medium", "code": "hreflang_self_missing",
                             "message": f"{e['loc']}: not listed under its own language in the alternates map"})
        if len([k for k in cl if k != "x-default"]) < 2:
            continue
        e["alternates"] = sorted(cl.items())
    return findings


# ---------------------------------------------------------------- validation
def validate_extensions(text: str, src: str, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    f: list[dict] = []
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):  # stdlib parser: refuse entity declarations (billion laughs / XXE)
        return f
    try:
        root = ET.fromstring(text.encode("utf-8", errors="replace"))
    except ET.ParseError:
        return f
    if root.tag.split("}")[-1] != "urlset":
        return f

    def add(sev, code, msg, **kw):
        f.append({"severity": sev, "code": code, "message": msg, **kw})
    news_n, stale, lang_bad, dep = 0, 0, 0, set()
    missing_news: dict[str, int] = {}
    vid_issues: dict[str, int] = {}
    nonstd = set()
    xh_bad = 0
    for url in root:
        loc = (url.findtext(f"{{{NS_SM}}}loc") or "").strip()
        for n in url.findall(f"{{{NS_NEWS}}}news"):
            news_n += 1
            pubn = n.find(f"{{{NS_NEWS}}}publication")
            for k, path in (("publication name", f"{{{NS_NEWS}}}publication/{{{NS_NEWS}}}name"),
                            ("publication language", f"{{{NS_NEWS}}}publication/{{{NS_NEWS}}}language"),
                            ("publication_date", f"{{{NS_NEWS}}}publication_date"), ("title", f"{{{NS_NEWS}}}title")):
                if not (n.findtext(path) or "").strip():
                    missing_news[k] = missing_news.get(k, 0) + 1
            lang = (n.findtext(f"{{{NS_NEWS}}}publication/{{{NS_NEWS}}}language") or "").strip()
            if lang and not re.fullmatch(r"[a-z]{2,3}|zh-cn|zh-tw", lang):
                lang_bad += 1
            d = _parse_dt(n.findtext(f"{{{NS_NEWS}}}publication_date"))
            if d and now - d > timedelta(hours=NEWS_WINDOW_H):
                stale += 1
            for c in n:
                nm = c.tag.split("}")[-1]
                if nm in DEPRECATED_NEWS:
                    dep.add(nm)
            _ = pubn
        for v in url.findall(f"{{{NS_VIDEO}}}video"):
            kids = {c.tag.split("}")[-1]: (c.text or "").strip() for c in v}
            tags = [c for c in v if c.tag.split("}")[-1] == "tag"]
            for c in v:
                nm = c.tag.split("}")[-1]
                if nm not in VIDEO_TAGS and nm not in ("price", "gallery_loc", "category"):
                    nonstd.add(nm)
            for k in ("thumbnail_loc", "title", "description"):
                if not kids.get(k):
                    vid_issues[f"missing {k}"] = vid_issues.get(f"missing {k}", 0) + 1
            if not (kids.get("content_loc") or kids.get("player_loc")):
                vid_issues["missing content_loc/player_loc"] = vid_issues.get("missing content_loc/player_loc", 0) + 1
            if kids.get("content_loc") and kids["content_loc"].rstrip("/") == loc.rstrip("/"):
                vid_issues["content_loc equals the page URL"] = vid_issues.get("content_loc equals the page URL", 0) + 1
            if kids.get("description") and len(kids["description"]) > 2048:
                vid_issues["description over 2048 chars"] = vid_issues.get("description over 2048 chars", 0) + 1
            if kids.get("duration"):
                try:
                    if not 1 <= int(kids["duration"]) <= 28800:
                        raise ValueError
                except ValueError:
                    vid_issues["duration not 1-28800 s"] = vid_issues.get("duration not 1-28800 s", 0) + 1
            if kids.get("rating"):
                try:
                    if not 0 <= float(kids["rating"]) <= 5:
                        raise ValueError
                except ValueError:
                    vid_issues["rating not 0.0-5.0"] = vid_issues.get("rating not 0.0-5.0", 0) + 1
            if kids.get("family_friendly") and kids["family_friendly"] not in ("yes", "no"):
                vid_issues["family_friendly not yes/no"] = vid_issues.get("family_friendly not yes/no", 0) + 1
            if len(tags) > 32:
                vid_issues["more than 32 tags"] = vid_issues.get("more than 32 tags", 0) + 1
        links = url.findall(f"{{{NS_XHTML}}}link")
        if links:
            hrefs = [l.get("href") for l in links]
            if loc not in hrefs:
                xh_bad += 1
    if news_n:
        if root.find(f".//{{{NS_NEWS}}}news") is not None and news_n > NEWS_MAX:
            add("high", "news_too_many", f"{src}: {news_n} news entries (max {NEWS_MAX}); split or trim")
        for k, n in missing_news.items():
            add("high", "news_missing_field", f"{src}: {n} news entr(ies) missing {k}")
        if stale:
            add("medium", "news_stale_url", f"{src}: {stale} article(s) older than 48 h; Google ignores them in news sitemaps")
        if lang_bad:
            add("low", "news_language_format", f"{src}: {lang_bad} news:language value(s) are not ISO 639 (e.g. en, ms, zh-cn)")
        if dep:
            add("info", "news_deprecated_tags", f"{src}: deprecated news tags {sorted(dep)} (ignored by Google)")
    for k, n in vid_issues.items():
        sev = "high" if k.startswith("missing") or "page URL" in k else "medium"
        add(sev, "video_sitemap_invalid", f"{src}: {n} video entr(ies): {k}")
    if nonstd:
        add("medium", "video_nonstandard_tags", f"{src}: non-standard video tags {sorted(nonstd)} (e.g. Yoast's video:width) are not part of the schema")
    if xh_bad:
        add("medium", "hreflang_sitemap_no_self", f"{src}: {xh_bad} URL(s) with xhtml:link alternates do not include themselves")
    return f
