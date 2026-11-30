#!/usr/bin/env python3
"""plausible.py - organic search, AI-referral and landing-page reports from Plausible (Cloud or self-hosted).

  python extensions/plausible/plausible.py organic --days 28
  python extensions/plausible/plausible.py ai-referrals --days 90
  python extensions/plausible/plausible.py landing --days 28 --json

Environment (secrets only from env, never printed):
  PLAUSIBLE_API_KEY  Stats API key (Plausible > Settings > API keys > "Stats API"), sent as Authorization: Bearer
  PLAUSIBLE_SITE_ID  the site domain as registered in Plausible, e.g. example.com
  PLAUSIBLE_URL      self-hosted base URL, e.g. https://plausible.example.com (default https://plausible.io)

Endpoint: POST {base}/api/v2/query (Stats API v2). Writes .seo/audits/plausible-<command>-<site>-<stamp>.json|md
unless --no-write. Stdlib only. AI-referral numbers are a floor: many AI clicks carry no referrer.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib import error, request
from urllib.parse import urlencode, urlparse

TOOL = "plausible"
CLOUD_BASE = "https://plausible.io"
SEARCH_ENGINES = ["google", "bing", "duckduckgo", "yahoo", "ecosia", "brave"]
AI_DOMAINS = ["chatgpt.com", "chat.openai.com", "perplexity.ai", "gemini.google.com", "copilot.microsoft.com",
              "claude.ai", "you.com", "meta.ai"]
# Regexes are built from the fixed lists above only (no user input reaches queries).
SEARCH_RX = r"(^|\.)(" + "|".join(SEARCH_ENGINES) + r")\.[a-z.]+$"
AI_RX = r"(^|\.)(" + "|".join(re.escape(d) for d in AI_DOMAINS) + r")$"
AI_FLOOR_NOTE = ("AI referral counts are a floor, not a total: ChatGPT/Claude/Perplexity apps, copy-pasted links and "
                 "privacy settings often send no referrer, so many AI visits are counted as direct traffic.")
# Plausible's visit:source returns friendly names ("Google", "ChatGPT"); map them case-insensitively.
SOURCE_NAMES: dict[str, tuple[str, str]] = {
    "google": ("search", "google"), "google search": ("search", "google"),
    "bing": ("search", "bing"), "microsoft bing": ("search", "bing"),
    "duckduckgo": ("search", "duckduckgo"), "duck duck go": ("search", "duckduckgo"),
    "yahoo": ("search", "yahoo"), "yahoo!": ("search", "yahoo"),
    "ecosia": ("search", "ecosia"),
    "brave": ("search", "brave"), "brave search": ("search", "brave"),
    "chatgpt": ("ai", "chatgpt.com"), "openai": ("ai", "chatgpt.com"), "chat gpt": ("ai", "chatgpt.com"),
    "perplexity": ("ai", "perplexity.ai"), "perplexity ai": ("ai", "perplexity.ai"),
    "gemini": ("ai", "gemini.google.com"), "google gemini": ("ai", "gemini.google.com"), "bard": ("ai", "gemini.google.com"),
    "copilot": ("ai", "copilot.microsoft.com"), "microsoft copilot": ("ai", "copilot.microsoft.com"),
    "bing chat": ("ai", "copilot.microsoft.com"),
    "claude": ("ai", "claude.ai"), "anthropic": ("ai", "claude.ai"),
    "you.com": ("ai", "you.com"), "meta ai": ("ai", "meta.ai"),
}
HOST_RX = r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"


class ApiError(RuntimeError):
    pass


# --------------------------------------------------------------------------- shared helpers
def classify_referrer(domain: str | None) -> tuple[str, str] | None:
    """Return ("ai"|"search", label) for a referring domain, else None. AI is checked first (gemini.google.com)."""
    d = (domain or "").strip().lower()
    if not d:
        return None
    if "://" in d:
        d = urlparse(d).hostname or ""
    d = d.removeprefix("www.")
    for ai in AI_DOMAINS:
        if d == ai or d.endswith("." + ai):
            return "ai", ai
    m = re.search(SEARCH_RX, d)
    if m:
        return "search", m.group(2)
    return None


def classify_source(name: str | None) -> tuple[str, str] | None:
    """Classify a Plausible visit:source value: friendly name first, then as a referrer domain."""
    n = re.sub(r"\s+", " ", (name or "").strip().lower())
    if not n:
        return None
    if n in SOURCE_NAMES:
        return SOURCE_NAMES[n]
    if n.rstrip("!") in SOURCE_NAMES:
        return SOURCE_NAMES[n.rstrip("!")]
    return classify_referrer(n)


def http_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: float = 60.0,
              retries: int = 5, sleep=time.sleep, form: dict | None = None):
    """JSON request with exponential backoff on 429/5xx (1, 2, 4, 8, 16 s + jitter), honouring Retry-After.
    body= sends JSON; form= sends application/x-www-form-urlencoded (keeps secrets out of the URL)."""
    hdrs = {"Accept": "application/json", "User-Agent": "super-seo/1.0", **headers}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    elif form is not None:
        data = urlencode(form).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    last = ""
    for attempt in range(retries + 1):
        req = request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw.decode("utf-8") or "{}")
        except error.HTTPError as e:
            text = ""
            try:
                text = e.read().decode("utf-8", errors="replace")[:2000]
            except Exception:
                pass
            if e.code == 429 or e.code >= 500:
                last = f"HTTP {e.code}: {text[:300]}"
                if attempt < retries:
                    ra = e.headers.get("Retry-After") if e.headers else None
                    wait = float(ra) if ra and ra.strip().isdigit() else 2 ** attempt + random.uniform(0, 0.5)
                    sleep(min(wait, 60))
                    continue
            raise ApiError(f"HTTP {e.code}: {text[:600]}") from None
        except (error.URLError, TimeoutError, OSError) as e:
            last = f"network error: {getattr(e, 'reason', e)}"
            if attempt < retries:
                sleep(2 ** attempt + random.uniform(0, 0.5))
                continue
        except json.JSONDecodeError:
            raise ApiError("response was not JSON") from None
    raise ApiError(f"gave up after {retries + 1} attempts ({last})")


def write_outputs(result: dict, md: str, seo_dir: str, slug: str) -> list[str]:
    out = Path(seo_dir) / "audits"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", slug).strip("-") or "report"
    j, m = out / f"{TOOL}-{safe}-{stamp}.json", out / f"{TOOL}-{safe}-{stamp}.md"
    j.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    m.write_text(md, encoding="utf-8")
    return [j.as_posix(), m.as_posix()]


def md_table(rows: list[dict], cols: list[str], limit: int = 25) -> list[str]:
    if not rows:
        return ["_No rows._"]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows[:limit]:
        out.append("| " + " | ".join(str(r.get(c, "")).replace("|", "\\|") for c in cols) + " |")
    return out


def to_markdown(res: dict) -> str:
    L = [f"# {res['title']}", "", f"Source: {res['source']} · period: last {res['days']} days · generated {res['generated']}", ""]
    if res.get("findings"):
        L += ["## Findings", ""] + [f"- **{f['severity']}** `{f['code']}`: {f['message']}" for f in res["findings"]] + [""]
    for sec in res.get("sections", []):
        L += [f"## {sec['title']}", ""] + md_table(sec["rows"], sec["cols"]) + [""]
    if res.get("notes"):
        L += ["## Notes", ""] + [f"- {n}" for n in res["notes"]] + [""]
    return "\n".join(L)


def add(findings: list, severity: str, code: str, message: str) -> None:
    findings.append({"severity": severity, "code": code, "message": message})


# --------------------------------------------------------------------------- Plausible
def config() -> dict:
    key = (os.environ.get("PLAUSIBLE_API_KEY") or "").strip()
    site = (os.environ.get("PLAUSIBLE_SITE_ID") or "").strip().lower()
    url = (os.environ.get("PLAUSIBLE_URL") or "").strip().rstrip("/") or CLOUD_BASE
    if not key:
        raise ApiError("set PLAUSIBLE_API_KEY (Plausible > Settings > API keys > Stats API key)")
    if not re.fullmatch(HOST_RX, site):
        raise ApiError("PLAUSIBLE_SITE_ID must be set to the site domain as registered in Plausible (e.g. example.com)")
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ApiError("PLAUSIBLE_URL must be an http(s) base URL (e.g. https://plausible.example.com)")
    base = re.sub(r"/api(/v2(/query)?)?$", "", url)
    return {"base": base, "url": base + "/api/v2/query", "headers": {"Authorization": f"Bearer {key}"}, "site": site}


def date_range(days: int, today: date | None = None) -> list[str]:
    """Inclusive [start, end] covering `days` calendar days ending today (UTC)."""
    end = today or datetime.now(timezone.utc).date()
    start = end - timedelta(days=days - 1)
    return [start.isoformat(), end.isoformat()]


def query(cfg: dict, metrics: list[str], dimensions: list[str], drange: list[str], filters: list | None = None,
          limit: int = 1000) -> list[dict]:
    body = {"site_id": cfg["site"], "metrics": metrics, "date_range": drange, "dimensions": dimensions,
            "filters": filters or [], "pagination": {"limit": limit}}
    d = http_json("POST", cfg["url"], cfg["headers"], body, timeout=60)
    rows = d.get("results") if isinstance(d, dict) else None
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        dims = r.get("dimensions") or []
        vals = r.get("metrics") or []
        out.append({"dims": [str(x) for x in dims], **{m: (vals[i] if i < len(vals) else None) for i, m in enumerate(metrics)}})
    return out


def num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def rollup(rows: list[dict], kind: str) -> list[dict]:
    agg: dict[str, dict] = {}
    for r in rows:
        name = r["dims"][0] if r["dims"] else ""
        c = classify_source(name)
        if not c or c[0] != kind:
            continue
        a = agg.setdefault(c[1], {"source": c[1], "visitors": 0, "names": set()})
        a["visitors"] += int(num(r.get("visitors")))
        a["names"].add(name)
    out = sorted(agg.values(), key=lambda x: -x["visitors"])
    for a in out:
        a["names"] = ", ".join(sorted(a["names"]))
    return out


def source_names(groups: list[dict]) -> list[str]:
    return [n for g in groups for n in g["names"].split(", ") if n]


def pages_for_sources(cfg: dict, names: list[str], drange: list[str], limit: int) -> list[dict]:
    if not names:
        return []
    rows = query(cfg, ["visitors"], ["visit:entry_page"], drange, [["is", "visit:source", names]], limit)
    out = [{"landing": r["dims"][0] if r["dims"] else "", "visitors": int(num(r.get("visitors")))} for r in rows]
    return sorted(out, key=lambda x: -x["visitors"])[:limit]


def cmd_organic(cfg: dict, days: int, limit: int) -> dict:
    findings: list = []
    dr = date_range(days)
    engines = rollup(query(cfg, ["visitors"], ["visit:source"], dr), "search")
    landing = pages_for_sources(cfg, source_names(engines), dr, limit)
    if sum(e["visitors"] for e in engines) == 0:
        add(findings, "high", "no_organic_sessions",
            f"No visitors from search engines in {days} days. Check indexing (Search Console / Bing Webmaster) and that "
            "the Plausible script runs on public marketing pages.")
    return {"title": "Organic search traffic (Plausible)", "engines": engines, "landing": landing, "date_range": dr,
            "findings": findings,
            "sections": [{"title": "Visitors by search engine", "rows": engines, "cols": ["source", "visitors", "names"]},
                         {"title": "Entry pages for organic visitors", "rows": landing, "cols": ["landing", "visitors"]}],
            "notes": ["Search engines matched by Plausible source name or referrer domain: " + ", ".join(SEARCH_ENGINES) + ".",
                      "Entry pages come from one query filtered to the organic source names found (visit:source is ...)."]}


def cmd_ai(cfg: dict, days: int, limit: int) -> dict:
    findings: list = []
    dr = date_range(days)
    sources = rollup(query(cfg, ["visitors"], ["visit:source"], dr), "ai")
    names = source_names(sources)
    trend: list[dict] = []
    if names:
        rows = query(cfg, ["visitors"], ["time:week"], dr, [["is", "visit:source", names]], 500)
        trend = sorted(({"week": (r["dims"][0] if r["dims"] else "")[:10], "visitors": int(num(r.get("visitors")))}
                        for r in rows), key=lambda x: x["week"])
    landing = pages_for_sources(cfg, names, dr, limit)
    total = sum(s["visitors"] for s in sources)
    if total == 0:
        add(findings, "info", "no_ai_referrals",
            f"No referred visitors from AI assistants in {days} days (floor only; see notes). Run the AI visibility "
            "check to see whether the brand is cited at all.")
    else:
        add(findings, "info", "ai_referrals_floor", f"At least {total} visitors arrived from AI assistants in {days} days.")
    return {"title": "AI assistant referrals (Plausible)", "sources": sources, "trend": trend, "landing": landing,
            "date_range": dr, "total_sessions_floor": total, "findings": findings,
            "sections": [{"title": "Visitors by AI source (floor)", "rows": sources, "cols": ["source", "visitors", "names"]},
                         {"title": "Weekly trend", "rows": trend, "cols": ["week", "visitors"]},
                         {"title": "Entry pages for AI-referred visitors", "rows": landing, "cols": ["landing", "visitors"]}],
            "notes": [AI_FLOOR_NOTE, "Matched sources: ChatGPT, Perplexity, Gemini, Copilot / Bing Chat, Claude, You.com, "
                      "Meta AI, plus referrer domains " + ", ".join(AI_DOMAINS) + "."]}


def cmd_landing(cfg: dict, days: int, limit: int) -> dict:
    findings: list = []
    dr = date_range(days)
    rows = query(cfg, ["visitors", "bounce_rate"], ["visit:entry_page"], dr, limit=limit)
    landing = [{"landing": r["dims"][0] if r["dims"] else "", "visitors": int(num(r.get("visitors"))),
                "bounce_rate": round(num(r.get("bounce_rate")), 1)} for r in rows]
    landing = sorted(landing, key=lambda x: -x["visitors"])[:limit]
    for p in landing:
        if p["bounce_rate"] >= 80 and p["visitors"] >= 100:
            add(findings, "medium", "high_bounce_landing",
                f"{p['landing']} bounces {p['bounce_rate']}% of {p['visitors']} visitors: check search intent match, "
                "above-the-fold answer and internal links.")
    return {"title": "Top landing pages (Plausible)", "landing": landing, "date_range": dr, "findings": findings,
            "sections": [{"title": "Entry pages", "rows": landing, "cols": ["landing", "visitors", "bounce_rate"]}],
            "notes": ["bounce_rate is Plausible's per-entry-page bounce rate (%). Pages flagged at >= 80% with >= 100 visitors."]}


COMMANDS = {"organic": cmd_organic, "ai-referrals": cmd_ai, "landing": cmd_landing}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=list(COMMANDS))
    ap.add_argument("--days", type=int, default=28, help="look-back window, 1-365 (default 28)")
    ap.add_argument("--limit", type=int, default=25, help="rows for page tables (default 25)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of markdown")
    ap.add_argument("--no-write", action="store_true", help="do not write .seo/audits files")
    ap.add_argument("--seo-dir", default=".seo")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    days, limit = max(1, min(365, a.days)), max(1, min(500, a.limit))
    try:
        cfg = config()
        res = COMMANDS[a.command](cfg, days, limit)
    except ApiError as e:
        print(f"[plausible] {e}", file=sys.stderr)
        return 2
    res.update({"tool": TOOL, "command": a.command, "days": days, "source": f"Plausible site {cfg['site']}",
                "generated": datetime.now().isoformat(timespec="seconds")})
    md = to_markdown(res)
    if not a.no_write:
        res["written"] = write_outputs(res, md, a.seo_dir, f"{a.command}-{cfg['site']}")
    print(json.dumps(res, indent=2, ensure_ascii=False, default=str) if a.json else md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
