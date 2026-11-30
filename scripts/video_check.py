#!/usr/bin/env python3
"""video_check.py - find embedded videos on pages and check VideoObject, og:video and embed performance.

Detects (server HTML): YouTube (youtube.com, youtube-nocookie.com, youtu.be), Vimeo, Wistia (iframes, wistia_async_*,
<wistia-player>), Dailymotion, Vidyard, Brightcove, Loom, TikTok embeds and self-hosted <video>/<source>
(mp4, m4v, webm, mov, ogv). For each page with a video:
  high     video_no_schema          video embedded but no VideoObject JSON-LD (no video rich result / video mode)
  high/... VideoObject value rules from schema_rules.py (thumbnailUrl, uploadDate, contentUrl|embedUrl, ISO duration...)
  low      video_not_linked         VideoObject has no @id or is not referenced from the WebPage/Article (video property)
  low      og_video_missing         no og:video on a page whose main asset is a video
  medium   youtube_iframe_heavy     YouTube iframe(s) in the HTML: ~0.5-1 MB of JS before play; use a click-to-load
                                    facade (templates/video/lite-youtube.html)
  info     multiple_videos_one_schema  more embeds than VideoObjects
Outputs `sitemap_rows` for `sitemap_gen.py --video rows.json`.

  python video_check.py https://example.com/demo
  python video_check.py --crawl .seo/crawl.json --sitemap-rows .seo/video-rows.json
  python video_check.py page.html --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import schema_rules  # noqa: E402

VIDEO_EXT = re.compile(r"\.(mp4|m4v|webm|mov|ogv|mpe?g)(\?|#|$)", re.I)
IFRAME = re.compile(r"<iframe\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
VIDEO_TAG = re.compile(r"<video\b([^>]*)>(.*?)</video>", re.I | re.S)
SOURCE = re.compile(r"<source\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
ATTR = re.compile(r"\b(src|poster)\s*=\s*[\"']([^\"']+)[\"']", re.I)
WISTIA = re.compile(r"wistia_async_([a-z0-9]{6,})|<wistia-player[^>]*media-id=[\"']([a-z0-9]+)", re.I)
LD = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
META = re.compile(r"<meta\b[^>]*>", re.I)


def provider_of(src: str) -> tuple[str, str | None]:
    u = urlparse(src if not src.startswith("//") else "https:" + src)
    h = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path = u.path
    if h in ("youtube.com", "youtube-nocookie.com") or h == "youtu.be":
        m = re.search(r"/(?:embed|shorts|v|live)/([\w-]{11})", path) or (re.match(r"/([\w-]{11})", path) if h == "youtu.be" else None)
        vid = m.group(1) if m else (parse_qs(u.query).get("v") or [None])[0]
        return "youtube", vid
    if h.endswith("vimeo.com"):
        m = re.search(r"/(?:video/)?(\d+)", path)
        return "vimeo", m.group(1) if m else None
    if h.endswith(("wistia.com", "wistia.net", "wi.st")):
        m = re.search(r"/(?:iframe|medias)/([a-z0-9]+)", path)
        return "wistia", m.group(1) if m else None
    if h.endswith(("dailymotion.com", "dai.ly")):
        m = re.search(r"/(?:embed/)?video/([a-z0-9]+)|^/([a-z0-9]+)$", path)
        return "dailymotion", (m.group(1) or m.group(2)) if m else None
    if h.endswith("vidyard.com"):
        return "vidyard", path.rstrip("/").rsplit("/", 1)[-1] or None
    if h.endswith(("brightcove.net", "brightcove.com")):
        return "brightcove", (parse_qs(u.query).get("videoId") or [None])[0]
    if h.endswith("loom.com"):
        return "loom", path.rstrip("/").rsplit("/", 1)[-1] or None
    if h.endswith("tiktok.com"):
        m = re.search(r"/(\d{10,})", path)
        return "tiktok", m.group(1) if m else None
    if VIDEO_EXT.search(path):
        return "file", None
    return "", None


def detect(html: str, base: str = "") -> list[dict]:
    vids, seen = [], set()
    for src in IFRAME.findall(html):
        prov, vid = provider_of(src)
        if prov and prov != "file":
            k = (prov, vid or src)
            if k not in seen:
                seen.add(k)
                vids.append({"provider": prov, "id": vid, "src": urljoin(base, src) if base else src, "kind": "iframe"})
    for attrs, inner in VIDEO_TAG.findall(html):
        a = {k.lower(): v for k, v in ATTR.findall(attrs)}
        srcs = [a["src"]] if a.get("src") else []
        srcs += SOURCE.findall(inner)
        src = next((s for s in srcs if VIDEO_EXT.search(s)), srcs[0] if srcs else None)
        if src and ("file", src) not in seen:
            seen.add(("file", src))
            vids.append({"provider": "file", "id": None, "src": urljoin(base, src) if base else src,
                         "poster": (urljoin(base, a["poster"]) if base else a["poster"]) if a.get("poster") else None, "kind": "video"})
    for m in WISTIA.finditer(html):
        vid = m.group(1) or m.group(2)
        if ("wistia", vid) not in seen:
            seen.add(("wistia", vid))
            vids.append({"provider": "wistia", "id": vid, "src": f"https://fast.wistia.net/embed/iframe/{vid}", "kind": "script"})
    return vids


def metas(html: str) -> dict[str, str]:
    out = {}
    for tag in META.findall(html):
        k = re.search(r"\b(?:property|name)\s*=\s*[\"']([^\"']+)", tag, re.I)
        v = re.search(r"\bcontent\s*=\s*[\"']([^\"']*)", tag, re.I)
        if k and v:
            out.setdefault(k.group(1).lower(), v.group(1))
    return out


def check_page(url: str, html: str) -> dict:
    vids = detect(html, url)
    blocks = schema_rules.parse_blocks(LD.findall(html))
    nodes = [n for b in blocks for n in schema_rules.nodes(b)]
    vos = [n for n in nodes if "VideoObject" in schema_rules.types_of(n) and set(n) != {"@id"}]
    m = metas(html)
    findings = []

    def add(sev, code, msg):
        findings.append({"severity": sev, "code": code, "message": msg})
    if vids:
        if not vos:
            add("high", "video_no_schema", f"{len(vids)} video embed(s) but no VideoObject JSON-LD.")
        for vo in vos:
            for f in schema_rules.check_video(vo):
                add(f["severity"], f["code"], f["message"])
            vid_id = vo.get("@id")
            referenced = vid_id and any(isinstance(n.get("video"), (dict, list)) and any(
                isinstance(x, dict) and x.get("@id") == vid_id for x in schema_rules.as_list(n.get("video"))) for n in nodes)
            if not vid_id or not referenced:
                add("low", "video_not_linked", "VideoObject has no @id referenced from the WebPage/Article 'video' property "
                    "(Yoast wires Article.video -> {page}#video).")
        if len(vids) > len(vos) >= 1:
            add("info", "multiple_videos_one_schema", f"{len(vids)} embeds but {len(vos)} VideoObject(s); describe each important video.")
        if not (m.get("og:video") or m.get("og:video:url") or m.get("og:video:secure_url")):
            add("low", "og_video_missing", "No og:video; link previews and some platforms will not show a playable video.")
        elif not m.get("og:video:type"):
            add("low", "og_video_no_type", "og:video without og:video:type (text/html for a player, video/mp4 for a file).")
        yt = [v for v in vids if v["provider"] == "youtube" and v["kind"] == "iframe"]
        if yt:
            add("medium", "youtube_iframe_heavy", f"{len(yt)} YouTube iframe(s) load the full player up front; use a click-to-load "
                "facade (templates/video/lite-youtube.html) to cut JS and improve LCP/INP.")
        if any(v["provider"] == "file" and not v.get("poster") for v in vids):
            add("low", "video_no_poster", "<video> without poster: no thumbnail before play and a blank LCP frame.")
    rows = []
    for i, v in enumerate(vids):
        vo = vos[i] if i < len(vos) else {}
        thumb = vo.get("thumbnailUrl")
        thumb = thumb[0] if isinstance(thumb, list) else thumb
        if not thumb and v["provider"] == "youtube" and v["id"]:
            thumb = f"https://i.ytimg.com/vi/{v['id']}/hqdefault.jpg"
        thumb = thumb or v.get("poster")
        dur = schema_rules.iso_duration_seconds(vo["duration"]) if vo.get("duration") else None
        player = vo.get("embedUrl") or (f"https://www.youtube.com/embed/{v['id']}" if v["provider"] == "youtube" and v["id"] else
                                        (v["src"] if v["provider"] != "file" else None))
        content = vo.get("contentUrl") or (v["src"] if v["provider"] == "file" else None)
        rows.append({"loc": url, "thumbnail_loc": thumb, "title": vo.get("name"), "description": vo.get("description"),
                     "player_loc": player, "content_loc": content, "duration": dur, "publication_date": vo.get("uploadDate"),
                     "family_friendly": vo.get("isFamilyFriendly", True) is not False})
    return {"url": url, "videos": vids, "video_objects": len(vos), "findings": findings, "sitemap_rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", help="URL or local .html file")
    ap.add_argument("--crawl", help="crawl_audit.py --json output: check every 200 HTML page")
    ap.add_argument("--max-pages", type=int, default=200)
    ap.add_argument("--sitemap-rows", metavar="FILE", help="write video sitemap rows (input for sitemap_gen.py --video)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-private", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    targets: list[str] = []
    if a.crawl:
        data = json.loads(Path(a.crawl).read_text(encoding="utf-8"))
        targets = [p["final_url"] for p in data.get("pages", []) if p.get("status") == 200 and not p.get("non_html")][: a.max_pages]
    elif a.source:
        targets = [a.source]
    else:
        ap.error("give a URL/file or --crawl")
    results = []
    net = [t for t in targets if re.match(r"https?://", t)]
    if net:
        from crawl_audit import fetch, UA_DEFAULT, set_network_mode
        set_network_mode(urlparse(net[0]).hostname, a.allow_private)
    for t in targets:
        if re.match(r"https?://", t):
            r = fetch(t, UA_DEFAULT)
            if r["status"] != 200:
                continue
            results.append(check_page(r.get("final_url") or t, r["body"]))
        else:
            results.append(check_page("", Path(t).read_text(encoding="utf-8", errors="replace")))
    with_video = [r for r in results if r["videos"]]
    rows = [row for r in with_video for row in r["sitemap_rows"]]
    if a.sitemap_rows:
        Path(a.sitemap_rows).write_text(json.dumps({"sitemap_rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    out = {"pages_checked": len(results), "pages_with_video": len(with_video), "pages": with_video, "sitemap_rows": rows}
    if a.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return
    print(f"# Video check — {len(with_video)} of {len(results)} page(s) embed video\n")
    for r in with_video:
        print(f"## {r['url'] or a.source}")
        print("- videos: " + ", ".join(f"{v['provider']}{(':' + v['id']) if v['id'] else ''}" for v in r["videos"]))
        for f in r["findings"]:
            print(f"- **{f['severity']}** `{f['code']}`: {f['message']}")
        print()
    if a.sitemap_rows:
        print(f"wrote {len(rows)} sitemap row(s) to {a.sitemap_rows} → python sitemap_gen.py ... --video {a.sitemap_rows}")


if __name__ == "__main__":
    main()
