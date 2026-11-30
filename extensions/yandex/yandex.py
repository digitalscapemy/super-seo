#!/usr/bin/env python3
"""yandex.py - Yandex Webmaster API v4 for super-seo (free). Stdlib only, Python 3.10+.

Setup: create an app at https://oauth.yandex.com/ with the Yandex.Webmaster permissions, get an OAuth token for it,
then set YANDEX_WEBMASTER_TOKEN. Yandex is the main search engine in Russia and several CIS markets, so its data
matters for any site with traffic there.

  python yandex.py hosts
  python yandex.py summary --site https://example.com/
  python yandex.py queries --site https://example.com/ [--days 28]
  python yandex.py diagnostics --site https://example.com/
  python yandex.py sitemaps --site https://example.com/
  python yandex.py recrawl --site https://example.com/ https://example.com/new-page [--file urls.txt] [--dry-run]

--site is the site URL (e.g. https://example.com/); it is resolved to a Yandex host_id ("https:example.com:443") from
the hosts on the account. Every command accepts --json, --no-write and --seo-dir (default .seo; outputs go to
<seo-dir>/audits/yandex-<cmd>-<host>-<stamp>.json|md).
If a call fails, the raw Yandex error is shown (resource paths and fields follow Yandex's public Webmaster API v4;
verify against Yandex's documentation if a call returns an error). Yandex also accepts IndexNow, so routine change
notifications can go through the indexnow extension instead of the recrawl quota.
Exit codes: 0 ok, 1 API error, 2 missing token / bad arguments.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import socket
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib import error, request
from urllib.parse import quote, urlencode, urlparse

BASE = "https://api.webmaster.yandex.net/v4"
UA = "super-seo-yandex/1.0"
ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
# Yandex diagnostics / site_problems severity -> super-seo severity
SEVERITY = {"FATAL": "critical", "CRITICAL": "high", "POSSIBLE_PROBLEM": "medium", "RECOMMENDATION": "low"}
RETRY_STATUS = (429, 500, 502, 503, 504)

_sleep = time.sleep


class YandexError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class MissingToken(Exception):
    pass


def token() -> str:
    t = os.environ.get("YANDEX_WEBMASTER_TOKEN")
    if not t:
        raise MissingToken("Set YANDEX_WEBMASTER_TOKEN (create an app at oauth.yandex.com with Yandex.Webmaster "
                           "permissions and get an OAuth token).")
    return t


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def call(path: str, params=None, body: dict | None = None, timeout: float = 60.0, retries: int = 5):
    """Call a Yandex Webmaster v4 resource. params may be a dict or a list of (key, value) pairs (repeated keys)."""
    tok = token()
    url = BASE + path
    if params:
        url += "?" + urlencode(params, doseq=True)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", "User-Agent": UA, "Authorization": f"OAuth {tok}"}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    for attempt in range(retries + 1):
        req = request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            break
        except error.HTTPError as e:
            try:
                raw = e.read() or b""
            except Exception:
                raw = b""
            if e.code in RETRY_STATUS and attempt < retries:
                ra = e.headers.get("Retry-After") if e.headers else None
                _sleep(max(2 ** attempt + random.uniform(0, 1), float(ra) if ra and ra.isdigit() else 0))
                continue
            text = _redact(raw.decode("utf-8", errors="replace"), tok)[:800]
            raise YandexError(e.code, f"{path} -> HTTP {e.code}: {text or e.reason}") from None
        except (error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
            if attempt < retries:
                _sleep(2 ** attempt + random.uniform(0, 1))
                continue
            raise YandexError(0, f"{path} -> network error: {_redact(str(getattr(e, 'reason', e)), tok)}") from None
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        raise YandexError(200, f"{path} -> non-JSON response: {_redact(raw[:300].decode('utf-8', 'replace'), tok)}")


# --------------------------------------------------------------------------- hosts
def user_id() -> int:
    uid = (call("/user") or {}).get("user_id")
    if uid is None:
        raise YandexError(200, "/user -> response has no user_id")
    return uid


def list_hosts(uid) -> list[dict]:
    return (call(f"/user/{uid}/hosts") or {}).get("hosts") or []


def _norm(url: str | None) -> tuple[str, str, int, str] | None:
    """(scheme, host, port, path-without-trailing-slash) for comparing site URLs."""
    if not url:
        return None
    p = urlparse(url if "://" in url else "https://" + url)
    scheme = (p.scheme or "https").lower()
    host = (p.hostname or "").lower().rstrip(".")
    if not host:
        return None
    try:
        port = p.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 443 if scheme == "https" else 80
    return scheme, host, port, p.path.rstrip("/")


def match_host(site: str, hosts: list[dict]) -> dict:
    """Find the Yandex host matching --site by ascii_host_url / unicode_host_url (scheme, host, port, slash)."""
    want = _norm(site)
    if not want:
        raise ValueError(f"--site is not a valid URL: {site!r}")
    for h in hosts:
        for field in ("ascii_host_url", "unicode_host_url"):
            if _norm(h.get(field)) == want:
                return h
    try:
        idn = want[1].encode("idna").decode("ascii")
    except UnicodeError:
        idn = want[1]
    if idn != want[1]:
        alt = (want[0], idn, want[2], want[3])
        for h in hosts:
            if _norm(h.get("ascii_host_url")) == alt:
                return h
    available = ", ".join(h.get("ascii_host_url") or h.get("host_id") or "?" for h in hosts) or "none"
    raise ValueError(f"site {site} is not on this Yandex Webmaster account. Available hosts: {available}")


def resolve(a) -> tuple[int, dict]:
    uid = user_id()
    host = match_host(a.site, list_hosts(uid))
    return uid, host


def host_path(uid, host: dict) -> str:
    return f"/user/{uid}/hosts/{quote(str(host['host_id']), safe=':')}"


# --------------------------------------------------------------------------- output
def host_of(site: str | None) -> str:
    if not site:
        return "account"
    return urlparse(site if "://" in site else "https://" + site).hostname or "site"


def md_table(headers, rows) -> list[str]:
    def cell(v):
        return str("" if v is None else v).replace("|", "\\|").replace("\n", " ")
    return ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)] + \
        ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]


def md_findings(findings) -> list[str]:
    if not findings:
        return ["", "No findings."]
    return ["", "## Findings", ""] + [f"- **{f['severity']}** `{f['code']}`: {f['message']}" for f in findings]


def emit(a, data: dict, md: str) -> None:
    data["findings"] = sorted(data.get("findings", []), key=lambda f: ORDER.get(f["severity"], 9))
    print(json.dumps(data, indent=2, ensure_ascii=False) if a.json else md)
    if not a.no_write:
        out = Path(a.seo_dir) / "audits"
        out.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9.-]+", "_", host_of(getattr(a, "site", None)))[:80]
        base = out / f"yandex-{a.cmd}-{safe}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        (base.parent / (base.name + ".json")).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        (base.parent / (base.name + ".md")).write_text(md, encoding="utf-8")
        print(f"[saved] {base}.json / .md", file=sys.stderr)


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- commands
def cmd_hosts(a):
    hosts = list_hosts(user_id())
    rows = [{"host_id": h.get("host_id"), "url": h.get("unicode_host_url") or h.get("ascii_host_url"),
             "verified": h.get("verified")} for h in hosts]
    findings = [{"severity": "medium", "code": "host_not_verified", "message": f"{r['url']} is not verified in Yandex Webmaster"}
                for r in rows if r["verified"] is False]
    md = ["# Yandex Webmaster hosts", ""] + md_table(["Host", "host_id", "Verified"],
                                                     [[r["url"], r["host_id"], r["verified"]] for r in rows]) + md_findings(findings)
    return {"command": "hosts", "hosts": rows, "raw": hosts, "findings": findings}, "\n".join(md)


def cmd_summary(a):
    uid, host = resolve(a)
    s = call(host_path(uid, host) + "/summary") or {}
    problems = s.get("site_problems") or {}
    findings = []
    for ysev, sev in SEVERITY.items():
        n = int(_num(problems.get(ysev)))
        if n:
            findings.append({"severity": sev, "code": f"yandex_site_problems_{ysev.lower()}",
                             "message": f"Yandex reports {n} {ysev} site problem(s); run `diagnostics` for details."})
    searchable, excluded = int(_num(s.get("searchable_pages_count"))), int(_num(s.get("excluded_pages_count")))
    if excluded > searchable and excluded:
        findings.append({"severity": "medium", "code": "many_excluded_pages",
                         "message": f"{excluded} pages excluded from search vs {searchable} searchable."})
    md = [f"# Yandex summary: {a.site}", "", f"- host_id: `{host.get('host_id')}`", f"- SQI (site quality index): {s.get('sqi')}",
          f"- Searchable pages: {searchable}", f"- Excluded pages: {excluded}",
          "- Site problems: " + (", ".join(f"{k} {v}" for k, v in problems.items()) or "none")]
    md += md_findings(findings)
    return {"command": "summary", "site": a.site, "host_id": host.get("host_id"), "sqi": s.get("sqi"),
            "searchable_pages_count": searchable, "excluded_pages_count": excluded, "site_problems": problems,
            "raw": s, "findings": findings}, "\n".join(md)


def date_range(days: int, today: date | None = None) -> tuple[str, str]:
    end = today or date.today()
    return (end - timedelta(days=days)).isoformat(), end.isoformat()


def cmd_queries(a):
    if a.days < 1:
        raise ValueError("--days must be at least 1")
    uid, host = resolve(a)
    d_from, d_to = date_range(a.days)
    params = [("order_by", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_SHOWS"), ("query_indicator", "TOTAL_CLICKS"),
              ("query_indicator", "AVG_SHOW_POSITION"), ("date_from", d_from), ("date_to", d_to),
              ("limit", max(1, min(a.top, 500)))]
    d = call(host_path(uid, host) + "/search-queries/popular", params) or {}
    rows = []
    for q in d.get("queries") or []:
        ind = q.get("indicators") or {}
        shows, clicks = _num(ind.get("TOTAL_SHOWS")), _num(ind.get("TOTAL_CLICKS"))
        pos = ind.get("AVG_SHOW_POSITION")
        rows.append({"query": q.get("query_text"), "shows": int(shows), "clicks": int(clicks),
                     "ctr": round(clicks / shows, 4) if shows else 0,
                     "avg_position": round(_num(pos), 1) if pos is not None else None})
    findings = [] if rows else [{"severity": "info", "code": "no_data", "message": f"Yandex returned no query stats for {a.site}."}]
    md = [f"# Yandex popular queries: {a.site}", "", f"- {d_from} to {d_to} ({a.days} days), {len(rows)} queries", ""]
    md += md_table(["Query", "Shows", "Clicks", "CTR", "Avg position"],
                   [[r["query"], r["shows"], r["clicks"], f"{100 * r['ctr']:.1f}%", r["avg_position"]] for r in rows[:a.top]])
    md += md_findings(findings)
    return {"command": "queries", "site": a.site, "host_id": host.get("host_id"), "date_from": d_from, "date_to": d_to,
            "rows": rows, "findings": findings}, "\n".join(md)


def diagnostics_findings(problems: dict) -> list[dict]:
    """Only PRESENT problems become findings; Yandex severity mapped to super-seo severity."""
    out = []
    for code, p in (problems or {}).items():
        if not isinstance(p, dict) or p.get("state") != "PRESENT":
            continue
        sev = SEVERITY.get(str(p.get("severity")), "medium")
        when = f" (updated {p['last_state_update']})" if p.get("last_state_update") else ""
        out.append({"severity": sev, "code": f"yandex_{code.lower()}",
                    "message": f"Yandex diagnostics: {code} [{p.get('severity')}]{when}"})
    return out


def cmd_diagnostics(a):
    uid, host = resolve(a)
    d = call(host_path(uid, host) + "/diagnostics") or {}
    problems = d.get("problems") or {}
    findings = diagnostics_findings(problems)
    md = [f"# Yandex diagnostics: {a.site}", "", f"- {len(problems)} checks, {len(findings)} present", ""]
    md += md_table(["Check", "Severity", "State"],
                   [[k, v.get("severity"), v.get("state")] for k, v in problems.items() if isinstance(v, dict)])
    md += md_findings(findings)
    return {"command": "diagnostics", "site": a.site, "host_id": host.get("host_id"), "problems": problems,
            "findings": findings}, "\n".join(md)


def cmd_sitemaps(a):
    uid, host = resolve(a)
    d = call(host_path(uid, host) + "/sitemaps") or {}
    rows = [{"url": s.get("sitemap_url"), "errors_count": int(_num(s.get("errors_count"))),
             "urls_count": int(_num(s.get("urls_count"))), "last_access_date": s.get("last_access_date")}
            for s in d.get("sitemaps") or []]
    findings = [{"severity": "medium", "code": "sitemap_errors", "message": f"{r['url']}: {r['errors_count']} error(s) in Yandex"}
                for r in rows if r["errors_count"]]
    if not rows:
        findings.append({"severity": "low", "code": "no_sitemaps", "message": f"Yandex knows no sitemaps for {a.site}."})
    md = [f"# Yandex sitemaps: {a.site}", ""] + md_table(["Sitemap", "Errors", "URLs", "Last access"],
                                                         [[r["url"], r["errors_count"], r["urls_count"], r["last_access_date"]] for r in rows])
    md += md_findings(findings)
    return {"command": "sitemaps", "site": a.site, "host_id": host.get("host_id"), "sitemaps": rows,
            "findings": findings}, "\n".join(md)


def same_host(url: str, site: str) -> bool:
    return (urlparse(url).hostname or "").lower() == host_of(site).lower()


def cmd_recrawl(a):
    urls = list(a.urls)
    if a.file:
        urls += [l.strip() for l in Path(a.file).read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    urls = list(dict.fromkeys(urls))
    findings = []
    off = [u for u in urls if not same_host(u, a.site)]
    urls = [u for u in urls if same_host(u, a.site)]
    if off:
        findings.append({"severity": "low", "code": "off_host_urls_skipped", "message": f"Skipped {len(off)} URL(s) not on {host_of(a.site)}"})
    if not urls:
        raise ValueError("no URLs on the site's host to recrawl")
    uid, host = resolve(a)
    base = host_path(uid, host)
    q = call(base + "/recrawl/quota") or {}
    daily, remainder = int(_num(q.get("daily_quota"))), int(_num(q.get("quota_remainder")))
    if len(urls) > remainder:
        findings.append({"severity": "medium", "code": "quota_trimmed",
                         "message": f"Recrawl quota allows {remainder} URL(s) now; {len(urls) - remainder} not queued."})
        urls = urls[:remainder]
    queued, errors = [], []
    for u in urls:
        if a.dry_run:
            queued.append({"url": u, "task_id": None})
            continue
        try:
            r = call(base + "/recrawl/queue", body={"url": u}) or {}
            queued.append({"url": u, "task_id": r.get("task_id")})
        except YandexError as e:
            errors.append(str(e))
            findings.append({"severity": "high", "code": "recrawl_failed", "message": str(e)})
            break
    md = [f"# Yandex recrawl: {a.site}" + (" (dry run)" if a.dry_run else ""), "",
          f"- Quota before: {remainder} of {daily} left today", f"- Queued: {len(queued)}"]
    md += [f"  - {x['url']}" for x in queued[:50]] + md_findings(findings)
    return {"command": "recrawl", "site": a.site, "host_id": host.get("host_id"), "dry_run": a.dry_run,
            "queued": queued, "errors": errors, "quota_before": {"daily_quota": daily, "quota_remainder": remainder},
            "findings": findings}, "\n".join(md)


COMMANDS = {"hosts": cmd_hosts, "summary": cmd_summary, "queries": cmd_queries, "diagnostics": cmd_diagnostics,
            "sitemaps": cmd_sitemaps, "recrawl": cmd_recrawl}


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true")
    common.add_argument("--no-write", action="store_true")
    common.add_argument("--seo-dir", default=".seo")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hosts", parents=[common], help="GET /user/{uid}/hosts")
    for name, hlp in (("summary", "GET .../summary"), ("queries", "GET .../search-queries/popular"),
                      ("diagnostics", "GET .../diagnostics"), ("sitemaps", "GET .../sitemaps"),
                      ("recrawl", "GET .../recrawl/quota, POST .../recrawl/queue")):
        p = sub.add_parser(name, parents=[common], help=hlp)
        p.add_argument("--site", required=True, help="site URL, e.g. https://example.com/")
        if name == "queries":
            p.add_argument("--days", type=int, default=28)
            p.add_argument("--top", type=int, default=50)
        if name == "recrawl":
            p.add_argument("urls", nargs="*")
            p.add_argument("--file", help="text file, one URL per line")
            p.add_argument("--dry-run", action="store_true")
    return ap


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a = build_parser().parse_args(argv)
    try:
        data, md = COMMANDS[a.cmd](a)
        emit(a, data, md)
        return 0
    except (MissingToken, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except YandexError as e:
        print(f"error: Yandex API: {e}\n(If a resource or field is rejected, check it against the Yandex Webmaster API v4 docs.)",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
