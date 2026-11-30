#!/usr/bin/env python3
"""link_suggest.py - internal link suggestions from content similarity (Yoast Premium-style prominent words).

For every page: extract "prominent words" (function words dropped, words merged on a light stem, words in the
title / meta description / H2-H3 / keyphrase counted x3, pages under 100 words skipped, min 4 occurrences with a
stemmer, top 20 kept). Weight each word by occurrences / document frequency across the site and score page pairs
with cosine similarity. Suggestions put cornerstone pages first, then by score.

Sources (pick one):
  --crawl crawl.json   output of `crawl_audit.py URL --json` (pages are re-fetched for their text)
  --dir content/       local .md/.mdx/.html files (offline; URL = path without extension, or front matter slug)
  --urls urls.txt      one URL per line

  python link_suggest.py --crawl .seo/crawl.json --cornerstone https://acme.com/guide --json
  python link_suggest.py --dir content/blog --lang ms --orphans
  python link_suggest.py --crawl .seo/crawl.json --cornerstone-report

Modes:
  default             top N (--limit, default 5) link targets per page, excluding pages it already links to
  --orphans           pages with fewer than 3 internal inlinks: which pages should link TO them (target: +2 links)
  --cornerstone-report cornerstone pages vs the 20 most-linked pages; stale if not modified for 6+ months
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import content_analysis as ca  # noqa: E402

MIN_WORDS = 100
PER_DOC_LIMIT = 20
STALE_DAYS = 182


def norm(u: str) -> str:
    u, _ = urldefrag(u or "")
    p = urlparse(u)
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return (f"{p.scheme}://{p.netloc}" if p.netloc else "") + path


class Doc:
    def __init__(self, url: str, paper: ca.Paper, keyphrase: str = "", modified: str | None = None,
                 outlinks: set[str] | None = None, indexable: bool = True):
        self.url = norm(url)
        self.paper = paper
        self.title = paper.title or paper.text_title or url
        self.keyphrase = keyphrase
        self.modified = modified
        self.indexable = indexable
        if outlinks is None:
            outlinks = set()
            for ln in paper.links:
                href = ln["href"].strip()
                if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                    continue
                outlinks.add(norm(urljoin(url if urlparse(url).scheme else "https://local.invalid" + url, href))
                             .replace("https://local.invalid", ""))
        self.outlinks = outlinks
        self.vector: dict[str, int] = {}
        self.display: dict[str, str] = {}
        self.inlinks = 0

    def build_vector(self, use_stemmer: bool = True) -> None:
        p = self.paper
        if p.word_count < MIN_WORDS:
            return
        body = [t for b in p.blocks if not (b["type"] == "h" and b["level"] in (2, 3)) for t in b["tokens"]]
        attrs = ca.tokens(" ".join([self.keyphrase, p.title or "", p.description or ""] +
                                   [b["text"] for b in p.blocks if b["type"] == "h" and b["level"] in (2, 3)]), p.lang)
        rows = ca.prominent_words(body, p.lang, attrs, min_occ=4 if use_stemmer else 2, limit=100)
        limit = PER_DOC_LIMIT if p.lang["_fw"] else 30
        for r in rows[:limit]:
            self.vector[r["stem"]] = r["occurrences"]
            self.display[r["stem"]] = r["word"]


def similarity(a: Doc, b: Doc, df: dict[str, int]) -> tuple[float, list[str]]:
    """Cosine over tf/df weights (Yoast: weight x 1/df, not log-IDF); norms use each page's full vector."""
    if not a.vector or not b.vector:
        return 0.0, []
    wa = {s: o / max(1, df.get(s, 1)) for s, o in a.vector.items()}
    wb = {s: o / max(1, df.get(s, 1)) for s, o in b.vector.items()}
    shared = set(wa) & set(wb)
    if not shared:
        return 0.0, []
    raw = sum(wa[s] * wb[s] for s in shared)
    den = math.sqrt(sum(v * v for v in wa.values())) * math.sqrt(sum(v * v for v in wb.values()))
    top = sorted(shared, key=lambda s: -(wa[s] * wb[s]))[:3]
    return (round(raw / den, 2) if den else 0.0), [b.display.get(s, s) for s in top]


def doc_frequency(docs: list[Doc]) -> dict[str, int]:
    df: dict[str, int] = {}
    for d in docs:
        for s in d.vector:
            df[s] = df.get(s, 0) + 1
    return df


def suggest(docs: list[Doc], cornerstones: set[str], limit: int = 5, min_score: float = 0.1) -> list[dict]:
    df = doc_frequency(docs)
    out = []
    for a in docs:
        cands = []
        for b in docs:
            if b is a or not b.indexable or b.url in a.outlinks:
                continue
            score, shared = similarity(a, b, df)
            if score >= min_score and score > 0:
                cands.append({"url": b.url, "title": b.title, "score": score, "cornerstone": b.url in cornerstones,
                              "anchor_hint": " ".join(shared)})
        cands.sort(key=lambda c: (-c["score"], c["url"]))
        best = cands[:limit]  # Yoast keeps the best `limit`, then lists cornerstones first
        top = [c for c in best if c["cornerstone"]] + [c for c in best if not c["cornerstone"]]
        out.append({"url": a.url, "title": a.title, "words": a.paper.word_count, "analysed": bool(a.vector),
                    "prominent_words": [a.display[s] for s in list(a.vector)[:10]], "suggestions": top})
    return out


def orphans(docs: list[Doc], limit: int = 5, threshold: int = 3, min_score: float = 0.1) -> list[dict]:
    df = doc_frequency(docs)
    linked_from: dict[str, set] = {d.url: set() for d in docs}
    for d in docs:
        for o in d.outlinks:
            if o in linked_from and o != d.url:
                linked_from[o].add(d.url)
    out = []
    for t in docs:
        n = t.inlinks if t.inlinks else len(linked_from.get(t.url, ()))
        if not t.indexable or n >= threshold or urlparse(t.url).path in ("", "/"):
            continue
        srcs = []
        for s in docs:
            if s is t or t.url in s.outlinks:
                continue
            score, shared = similarity(s, t, df)
            if score >= min_score and score > 0:
                srcs.append({"url": s.url, "title": s.title, "score": score, "anchor_hint": " ".join(shared)})
        srcs.sort(key=lambda c: (-c["score"], c["url"]))
        out.append({"url": t.url, "title": t.title, "inlinks": n, "add_links_needed": max(2, threshold - n),
                    "link_from": srcs[:limit]})
    out.sort(key=lambda r: (r["inlinks"], r["url"]))
    return out


def _parse_date(s: str | None):
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s[:25].replace("Z", "+0000"), fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def cornerstone_report(docs: list[Doc], cornerstones: set[str], now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    linked_from: dict[str, int] = {d.url: 0 for d in docs}
    for d in docs:
        for o in d.outlinks:
            if o in linked_from and o != d.url:
                linked_from[o] += 1
    count = {d.url: (d.inlinks or linked_from.get(d.url, 0)) for d in docs}
    top = sorted(count.items(), key=lambda kv: -kv[1])[:20]
    top_vals = sorted(v for _, v in top)
    median = top_vals[len(top_vals) // 2] if top_vals else 0
    rows = []
    for d in docs:
        if d.url not in cornerstones:
            continue
        mod = _parse_date(d.modified)
        stale = bool(mod and (now - mod).days > STALE_DAYS)
        issues = []
        if count[d.url] < median:
            issues.append(f"fewer inlinks ({count[d.url]}) than the median of the 20 most-linked pages ({median})")
        if stale:
            issues.append(f"not updated for {(now - mod).days} days (stale cornerstone, > 6 months)")
        if not mod:
            issues.append("no modified date found (dateModified / article:modified_time / front matter)")
        rows.append({"url": d.url, "title": d.title, "inlinks": count[d.url], "modified": d.modified, "stale": stale, "issues": issues})
    missing = sorted(cornerstones - {d.url for d in docs})
    return {"top_linked": [{"url": u, "inlinks": n} for u, n in top], "median_top20": median, "cornerstones": rows,
            "cornerstones_not_found": missing}


# ---------------------------------------------------------------- loading
def modified_from_paper(p: ca.Paper, fm: dict | None = None) -> str | None:
    fm = fm or {}
    for k in ("updated", "lastmod", "last_modified", "modified", "date_modified", "date"):
        if fm.get(k):
            return fm[k]
    if p.meta.get("article:modified_time"):
        return p.meta["article:modified_time"]
    for n in ca.jsonld_nodes(p):
        if isinstance(n.get("dateModified"), str):
            return n["dateModified"]
    return None


def load_dir(root: Path, lang: str | None) -> list[Doc]:
    docs = []
    for f in sorted(root.rglob("*")):
        if f.suffix.lower() not in (".md", ".mdx", ".html", ".htm") or not f.is_file():
            continue
        html, _, fm = ca.load_source(str(f))
        rel = f.relative_to(root).with_suffix("").as_posix()
        if rel.endswith("index"):
            rel = rel[: -len("index")].rstrip("/")
        url = "/" + (fm.get("slug").strip("/") if fm.get("slug") and "/" in fm.get("slug", "") else rel)
        if fm.get("slug") and "/" not in fm["slug"]:
            url = "/" + "/".join(rel.split("/")[:-1] + [fm["slug"]]).strip("/")
        ov = {k: v for k, v in {"title": fm.get("title"), "description": fm.get("description"),
                                 "lang": lang or fm.get("lang"), "post_title": fm.get("title")}.items() if v}
        p = ca.Paper(html, ov.get("lang"), "", ov)
        d = Doc(url, p, fm.get("keyphrase") or fm.get("focus_keyphrase") or "", modified_from_paper(p, fm),
                indexable=str(fm.get("draft", "")).lower() not in ("true", "yes") and str(fm.get("noindex", "")).lower() not in ("true", "yes"))
        d.cornerstone_flag = str(fm.get("cornerstone", "")).lower() in ("true", "yes", "1")
        docs.append(d)
    return docs


def load_urls(urls: list[str], lang: str | None, allow_private: bool, crawl_pages: dict | None = None) -> list[Doc]:
    from crawl_audit import fetch, UA_DEFAULT, set_network_mode
    docs = []
    if urls:
        set_network_mode(urlparse(urls[0]).hostname, allow_private)
    for u in urls:
        info = (crawl_pages or {}).get(norm(u), {})
        r = fetch(u, UA_DEFAULT)
        if r["status"] != 200:
            continue
        p = ca.Paper(r["body"], lang, r.get("final_url") or u, {"lang": lang} if lang else {})
        out = {norm(x) for x in info["internal_links"]} if info.get("internal_links") is not None else None
        d = Doc(r.get("final_url") or u, p, "", modified_from_paper(p), out,
                indexable=info.get("is_indexable", True) and not info.get("noindex", False))
        d.inlinks = info.get("inlinks", 0)
        docs.append(d)
    return docs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--crawl", help="crawl_audit.py --json output")
    src.add_argument("--dir", help="folder of .md/.mdx/.html content")
    src.add_argument("--urls", help="file with one URL per line")
    ap.add_argument("--lang", default=None, help="en | ms | id (default: page <html lang> / front matter)")
    ap.add_argument("--cornerstone", default="", help="comma-separated cornerstone URLs/paths")
    ap.add_argument("--cornerstone-file", default=None, help="file with one cornerstone URL/path per line")
    ap.add_argument("--limit", type=int, default=5, help="suggestions per page (default 5)")
    ap.add_argument("--max-pages", type=int, default=300)
    ap.add_argument("--min-score", type=float, default=0.1, help="drop weak matches (cosine below this; default 0.1)")
    ap.add_argument("--orphans", action="store_true", help="report under-linked pages (<3 inlinks) and who should link to them")
    ap.add_argument("--cornerstone-report", action="store_true", help="cornerstone inlinks vs top-20 most linked, stale (>6 months)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-private", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if a.dir:
        docs = load_dir(Path(a.dir), a.lang)
    elif a.crawl:
        data = json.loads(Path(a.crawl).read_text(encoding="utf-8"))
        pages = {norm(p["final_url"]): p for p in data.get("pages", []) if p.get("status") == 200 and not p.get("non_html")}
        docs = load_urls(list(pages)[: a.max_pages], a.lang, a.allow_private, pages)
    else:
        urls = [x.strip() for x in Path(a.urls).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
        docs = load_urls(urls[: a.max_pages], a.lang, a.allow_private)
    docs = docs[: a.max_pages]
    for d in docs:
        d.build_vector()

    cs = {x.strip() for x in a.cornerstone.split(",") if x.strip()}
    if a.cornerstone_file:
        cs |= {x.strip() for x in Path(a.cornerstone_file).read_text(encoding="utf-8").splitlines() if x.strip()}
    cs = {norm(x) for x in cs} | {d.url for d in docs if getattr(d, "cornerstone_flag", False)}

    if a.orphans:
        res = {"mode": "orphans", "pages": orphans(docs, a.limit, min_score=a.min_score)}
    elif a.cornerstone_report:
        res = {"mode": "cornerstone", **cornerstone_report(docs, cs)}
    else:
        res = {"mode": "suggestions", "cornerstones": sorted(cs), "pages": suggest(docs, cs, a.limit, a.min_score)}
    res["documents"] = len(docs)
    res["analysed"] = sum(1 for d in docs if d.vector)
    if a.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    print(f"# Internal links ({res['mode']}) — {res['analysed']}/{res['documents']} pages analysed (pages < {MIN_WORDS} words skipped)\n")
    if res["mode"] == "suggestions":
        for pg in res["pages"]:
            if not pg["suggestions"]:
                continue
            print(f"## {pg['title']}  ({pg['url']})")
            for s in pg["suggestions"]:
                star = "★ " if s["cornerstone"] else ""
                print(f"- {star}{s['title']} → {s['url']}  (score {s['score']}, anchor idea: \"{s['anchor_hint']}\")")
            print()
    elif res["mode"] == "orphans":
        for pg in res["pages"]:
            print(f"## {pg['title']} ({pg['url']}) — {pg['inlinks']} inlink(s); add {pg['add_links_needed']}")
            for s in pg["link_from"]:
                print(f"- link from {s['title']} ({s['url']}), score {s['score']}, anchor idea \"{s['anchor_hint']}\"")
            print()
    else:
        print(f"Median inlinks of the 20 most-linked pages: {res['median_top20']}\n")
        for c in res["cornerstones"]:
            print(f"- {c['title']} ({c['url']}): {c['inlinks']} inlinks" + ("; " + "; ".join(c["issues"]) if c["issues"] else " — OK"))
        for m in res["cornerstones_not_found"]:
            print(f"- not found in the analysed pages: {m}")


if __name__ == "__main__":
    main()
