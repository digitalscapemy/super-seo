#!/usr/bin/env python3
"""redirect_check.py - validate, flatten and convert redirect maps (Yoast Premium redirect-manager rules).

Reads: CSV (Origin,Target,Type,Format - Yoast's export), Apache / .htaccess (Redirect, RedirectMatch, RewriteRule [R=]),
nginx (return / rewrite), Netlify _redirects, vercel.json, next.config.js/mjs/ts redirects(), or a JSON list.

Checks (Yoast order; errors block, warnings are advice):
  error    control_chars, self_redirect, duplicate_origin, missing_target (410/451 need none), invalid_type, redirect_loop
  warning  absolute_origin, api_path (wp-json/ or /api/), redirect_chain (suggests the direct target), temporary_redirect
  warning  target_status (with --check-targets: HEAD each target; 3xx = not directly reachable, 4xx/5xx = broken)
Matching is trailing-slash and case insensitive for plain rules; plain rules are matched before regex rules.

  python redirect_check.py redirects.csv
  python redirect_check.py .htaccess --flatten --export nginx > redirects.nginx
  python redirect_check.py _redirects --check-targets --base https://example.com --json
  python redirect_check.py old.csv --export next          # paste into next.config.js
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

VALID_TYPES = {301, 302, 303, 307, 308, 410, 451}
TEMPORARY = {302, 303, 307}
NO_TARGET = {410, 451}
CTRL = re.compile(r"[\x00-\x1F\x7F]")


def rule(origin, target, type_=301, fmt="plain", line=0, src=""):
    return {"origin": (origin or "").strip(), "target": (target or "").strip(), "type": int(type_), "format": fmt,
            "line": line, "source": src}


def _status(tok: str | None, default=301) -> int:
    if not tok:
        return default
    t = tok.lower().strip()
    return {"permanent": 301, "temp": 302, "redirect": 302, "seeother": 303, "gone": 410}.get(t, int(t) if t.isdigit() else default)


# ---------------------------------------------------------------- parsers
def parse_csv(text: str, src="") -> list[dict]:
    rows = list(csv.reader(io.StringIO(text)))
    out = []
    for i, r in enumerate(rows, 1):
        if not r or not any(c.strip() for c in r):
            continue
        if i == 1 and r[0].strip().lower() in ("origin", "source", "from", "old", "old url"):
            continue
        o = r[0]
        t = r[1] if len(r) > 1 else ""
        ty = r[2] if len(r) > 2 and r[2].strip() else "301"
        fm = (r[3].strip().lower() if len(r) > 3 and r[3].strip() else "plain")
        out.append(rule(o, t, _status(ty), "regex" if fm == "regex" else "plain", i, src))
    return out


def _unq(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].replace('\\"', '"')
    return s


def parse_apache(text: str, src="") -> list[dict]:
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = re.findall(r'"(?:\\.|[^"])*"|\S+', s)
        kw = parts[0].lower()
        if kw == "redirect":
            args = parts[1:]
            st = 302
            if args and (args[0].isdigit() or args[0].lower() in ("permanent", "temp", "seeother", "gone")):
                st = _status(args[0])
                args = args[1:]
            o = _unq(args[0]) if args else ""
            t = _unq(args[1]) if len(args) > 1 else ""
            out.append(rule(o, t, st, "plain", i, src))
        elif kw == "redirectmatch":
            args = parts[1:]
            st = 302
            if args and (args[0].isdigit() or args[0].lower() in ("permanent", "temp", "seeother", "gone")):
                st = _status(args[0])
                args = args[1:]
            out.append(rule(_unq(args[0]) if args else "", _unq(args[1]) if len(args) > 1 else "", st, "regex", i, src))
        elif kw == "rewriterule" and len(parts) >= 3:
            flags = parts[3] if len(parts) > 3 else ""
            m = re.search(r"R(?:=(\d{3}))?", flags)
            if not m and "G" not in flags:
                continue
            st = 410 if re.search(r"\bG\b", flags.strip("[]")) else int(m.group(1) or 302)
            pat, tgt = parts[1], parts[2]
            plain = re.fullmatch(r"\^?/?([\w\-./%~]*)\$?", pat)
            if plain and not re.search(r"[()*+?\[\]|]", pat):
                o = "/" + plain.group(1).lstrip("/")
                out.append(rule(o, "" if tgt == "-" else tgt, st, "plain", i, src))
            else:
                out.append(rule(pat, "" if tgt == "-" else tgt, st, "regex", i, src))
    return out


def parse_nginx(text: str, src="") -> list[dict]:
    out = []
    for m in re.finditer(r"location\s+(=|~\*?|\^~)?\s*(\S+)\s*\{([^}]*)\}", text):
        mod, path, body = m.group(1) or "", m.group(2), m.group(3)
        line = text.count("\n", 0, m.start()) + 1
        r = re.search(r"return\s+(\d{3})\s*([^;]*);", body)
        if not r:
            continue
        out.append(rule(path.strip('"'), r.group(2).strip().strip('"'), int(r.group(1)), "regex" if mod.startswith("~") else "plain", line, src))
    for m in re.finditer(r"^\s*rewrite\s+(\S+)\s+(\S+)\s+(permanent|redirect)\s*;", text, re.M):
        line = text.count("\n", 0, m.start()) + 1
        pat, tgt = m.group(1), m.group(2)
        st = 301 if m.group(3) == "permanent" else 302
        pl = re.fullmatch(r"\^(/[\w\-./%~]*)\$", pat)
        out.append(rule(pl.group(1) if pl else pat, tgt, st, "plain" if pl else "regex", line, src))
    return out


def parse_netlify(text: str, src="") -> list[dict]:
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        parts = s.split()
        if len(parts) < 2:
            continue
        st = 301
        for p in parts[2:]:
            mm = re.fullmatch(r"(\d{3})!?", p)
            if mm:
                st = int(mm.group(1))
                break
        if st == 200:  # rewrite, not a redirect
            continue
        fmt = "pattern" if re.search(r"[:*]", parts[0]) else "plain"
        out.append(rule(parts[0], "" if st in NO_TARGET else parts[1], st, fmt, i, src))
    return out


def _from_objects(objs: list, src: str) -> list[dict]:
    out = []
    for i, o in enumerate(objs, 1):
        if not isinstance(o, dict):
            continue
        s = o.get("source") or o.get("origin") or o.get("from") or ""
        d = o.get("destination") or o.get("target") or o.get("to") or ""
        st = o.get("statusCode") or o.get("type") or (308 if o.get("permanent", True) else 307)
        fmt = o.get("format") or ("pattern" if re.search(r"[:*(]", s) else "plain")
        out.append(rule(s, d, int(st), fmt, i, src))
    return out


def parse_vercel(text: str, src="") -> list[dict]:
    data = json.loads(text)
    return _from_objects(data.get("redirects", []) if isinstance(data, dict) else data, src)


def parse_next(text: str, src="") -> list[dict]:
    out = []
    for m in re.finditer(r"\{[^{}]*?source\s*:\s*(['\"`])(.*?)\1[^{}]*?destination\s*:\s*(['\"`])(.*?)\3[^{}]*?\}", text, re.S):
        blob = m.group(0)
        st = re.search(r"statusCode\s*:\s*(\d{3})", blob)
        perm = re.search(r"permanent\s*:\s*(true|false)", blob)
        code = int(st.group(1)) if st else (308 if not perm or perm.group(1) == "true" else 307)
        s = m.group(2)
        out.append(rule(s, m.group(4), code, "pattern" if re.search(r"[:*(]", s) else "plain",
                        text.count("\n", 0, m.start()) + 1, src))
    return out


def detect_and_parse(path: Path, fmt: str | None = None) -> list[dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    name = path.name.lower()
    f = fmt or ("csv" if name.endswith(".csv") else "vercel" if name == "vercel.json" else
                "json" if name.endswith(".json") else "netlify" if name == "_redirects" else
                "next" if name.startswith("next.config") else "nginx" if "nginx" in name or name.endswith(".conf") else
                "apache" if name in (".htaccess", "htaccess") or "apache" in name else None)
    if f is None:
        if re.search(r"^\s*(Redirect|RedirectMatch|RewriteRule)\b", text, re.M | re.I):
            f = "apache"
        elif re.search(r"\breturn\s+\d{3}\b", text):
            f = "nginx"
        elif "," in text.splitlines()[0] if text.strip() else False:
            f = "csv"
        else:
            f = "netlify"
    if f == "json":
        data = json.loads(text)
        return _from_objects(data.get("redirects", data) if isinstance(data, dict) else data, str(path))
    return {"csv": parse_csv, "apache": parse_apache, "nginx": parse_nginx, "netlify": parse_netlify,
            "vercel": parse_vercel, "next": parse_next}[f](text, str(path))


# ---------------------------------------------------------------- validation
def key(path: str, base_host: str | None = None) -> str:
    """Comparison key: path only (same-host absolute URLs reduced), lowercase, no trailing slash, keep query."""
    p = urlparse(path)
    if p.scheme and p.netloc and (base_host is None or p.hostname == base_host):
        path = p.path + (("?" + p.query) if p.query else "")
    elif p.scheme:
        return path.lower().rstrip("/")
    path = path.split("#")[0]
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1:
        path = path.rstrip("/")
    return path.lower()


def finding(sev, code, r, msg, **extra):
    return {"severity": sev, "code": code, "origin": r["origin"], "target": r["target"], "line": r["line"], "message": msg, **extra}


def resolve_chain(start_key: str, plain: dict[str, dict], base_host, limit: int = 20):
    """Follow plain redirects from a target. Returns (final_target, hops, loop)."""
    seen = [start_key]
    cur = start_key
    final = None
    for _ in range(limit):
        nxt = plain.get(cur)
        if not nxt or nxt["type"] in NO_TARGET:
            return final, len(seen) - 1, False
        final = nxt["target"]
        k = key(final, base_host)
        if k in seen:
            return final, len(seen), True
        seen.append(k)
        cur = k
    return final, len(seen), True


def validate(rules: list[dict], base: str | None = None) -> list[dict]:
    base_host = urlparse(base).hostname if base else None
    out = []
    plain: dict[str, dict] = {}
    seen_origin: dict[str, dict] = {}
    for r in rules:
        if CTRL.search(r["origin"]) or CTRL.search(r["target"]):
            out.append(finding("error", "control_chars", r, "Origin or target contains control characters."))
            continue
        if r["type"] not in VALID_TYPES:
            out.append(finding("error", "invalid_type", r, f"Redirect type {r['type']} is not valid (use 301/302/307/308/410/451)."))
            continue
        ok = key(r["origin"], base_host) if r["format"] == "plain" else r["origin"]
        if ok in seen_origin:
            out.append(finding("error", "duplicate_origin", r, f"Origin already redirected on line {seen_origin[ok]['line']}."))
            continue
        seen_origin[ok] = r
        if not r["target"] and r["type"] not in NO_TARGET:
            out.append(finding("error", "missing_target", r, "No target. Only 410/451 may have an empty target."))
            continue
        if r["format"] == "plain":
            if urlparse(r["origin"]).scheme:
                out.append(finding("warning", "absolute_origin", r, "Origin is an absolute URL; use a path (e.g. /old-page)."))
            if r["type"] not in NO_TARGET and key(r["target"], base_host) == ok:
                out.append(finding("error", "self_redirect", r, "Origin and target are the same URL."))
                continue
            if r["type"] not in NO_TARGET and re.search(r"(^|/)(wp-json|api)/", r["origin"] + " " + r["target"]):
                out.append(finding("warning", "api_path", r, "Redirecting an API path (wp-json/ or /api/) can break integrations."))
            plain[ok] = r
        if r["type"] in TEMPORARY:
            out.append(finding("warning", "temporary_redirect", r, f"{r['type']} is temporary; use 301/308 for moved pages so signals transfer."))
    for ok, r in plain.items():
        if r["type"] in NO_TARGET:
            continue
        tk = key(r["target"], base_host)
        if tk not in plain:
            continue
        final, hops, loop = resolve_chain(tk, plain, base_host)
        if loop or (final and key(final, base_host) == ok):
            out.append(finding("error", "redirect_loop", r, "This redirect ends up back at its origin (loop)."))
        elif final:
            out.append(finding("warning", "redirect_chain", r, f"Target redirects again ({hops} more hop(s)); point directly to {final}.",
                               direct_target=final, hops=hops + 1))
    return out


def flatten(rules: list[dict], base: str | None = None) -> list[dict]:
    base_host = urlparse(base).hostname if base else None
    plain: dict[str, dict] = {}
    for r in rules:
        if r["format"] == "plain":
            plain.setdefault(key(r["origin"], base_host), r)  # first rule wins, as in validation
    out, seen = [], set()
    for r in rules:
        ok = key(r["origin"], base_host) if r["format"] == "plain" else r["origin"]
        if ok in seen:
            continue
        seen.add(ok)
        r2 = dict(r)
        if r["format"] == "plain" and r["type"] not in NO_TARGET:
            tk = key(r["target"], base_host)
            if tk in plain:
                final, _, loop = resolve_chain(tk, plain, base_host)
                if loop:
                    continue
                if final:
                    r2["target"] = final
            if key(r2["target"], base_host) == key(r["origin"], base_host):
                continue
        out.append(r2)
    return out


def check_targets(rules: list[dict], base: str | None, allow_private: bool = False) -> list[dict]:
    from crawl_audit import fetch, UA_DEFAULT, set_network_mode
    out = []
    targets = {}
    for r in rules:
        if r["type"] in NO_TARGET or r["format"] != "plain" or not r["target"]:
            continue
        absu = r["target"] if urlparse(r["target"]).scheme else (urljoin(base, r["target"]) if base else None)
        if absu:
            targets.setdefault(absu, []).append(r)
    base_host = (urlparse(base).hostname or "").lower() if base else None
    for u, rs in targets.items():
        # Private/loopback targets are allowed only on the host the user named with --base (e.g. localhost) or with
        # --allow-private; every other host in the map is fetched with the public-only guard on.
        host = (urlparse(u).hostname or "").lower()
        set_network_mode(base_host if base_host and host == base_host else None, allow_private)
        res = fetch(u, UA_DEFAULT, max_redirects=0)
        st = res["status"]
        for r in rs:
            if st == 0:
                out.append(finding("warning", "target_status", r, f"Target could not be reached ({res.get('error')}).", status=0))
            elif 300 <= st < 400:
                out.append(finding("warning", "target_status", r, f"Target returns {st}: not directly reachable; redirect to the final URL.", status=st))
            elif st >= 400:
                out.append(finding("warning", "target_status", r, f"Target returns {st}; this redirect leads to an error.", status=st))
    return out


# ---------------------------------------------------------------- exports
UNSAFE_PLAIN = re.compile(r"[\s\"'`;{}\\<>|\x00-\x1f\x7f]")
UNSAFE_REGEX = re.compile(r"[\s\"'`;{}\x00-\x1f\x7f]")


def export_safe(r: dict) -> bool:
    """True when origin and target cannot inject directives into Apache/nginx/Netlify config."""
    rx = UNSAFE_REGEX if r["format"] == "regex" else UNSAFE_PLAIN
    o = r["origin"]
    if r["format"] == "regex":
        # braces are legal regex quantifiers but terminate an nginx block; allow only {n} / {n,m}
        o = re.sub(r"\{\d+(,\d*)?\}", "", o)
    return bool(r["origin"]) and not rx.search(o) and not UNSAFE_PLAIN.search(r["target"] or "")


def _slash(p: str) -> str:
    return p if urlparse(p).scheme or p.startswith("/") or not p else "/" + p


def export(rules: list[dict], fmt: str) -> str:
    L = []
    if fmt != "csv":
        unsafe = [r for r in rules if not export_safe(r)]
        rules = [r for r in rules if export_safe(r)]
        L += [f"# skipped unsafe rule from line {r['line']} (whitespace, quotes, ; {{ }} or control characters)" for r in unsafe]
        if fmt in ("vercel", "next"):
            L = []  # comments are added as JS/JSON notes below
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(["Origin", "Target", "Type", "Format"])
        for r in rules:
            w.writerow([_slash(r["origin"]) if r["format"] == "plain" else r["origin"], _slash(r["target"]), r["type"],
                        "regex" if r["format"] == "regex" else "plain"])
        return buf.getvalue()
    if fmt in ("apache", "htaccess"):
        for r in rules:
            if r["format"] == "pattern":
                L.append(f"# skipped (framework pattern, convert by hand): {r['origin']} -> {r['target']}")
            elif r["format"] == "regex":
                L.append(f"RedirectMatch {r['type']} {r['origin']}" + (f" {r['target']}" if r["type"] not in NO_TARGET else ""))
            elif r["type"] in NO_TARGET:
                L.append(f'Redirect {r["type"]} "{_slash(r["origin"])}"')
            else:
                L.append(f'Redirect {r["type"]} "{_slash(r["origin"])}" "{_slash(r["target"])}"')
        if fmt == "htaccess":
            L = ["# BEGIN SUPER-SEO REDIRECTS", "<IfModule mod_alias.c>"] + L + ["</IfModule>", "# END SUPER-SEO REDIRECTS"]
        return "\n".join(L) + "\n"
    if fmt == "nginx":
        for r in rules:
            if r["format"] == "pattern":
                L.append(f"# skipped (framework pattern, convert by hand): {r['origin']} -> {r['target']}")
                continue
            loc = f"location ~ {r['origin']}" if r["format"] == "regex" else f"location = {_slash(r['origin'])}"
            ret = f"return {r['type']};" if r["type"] in NO_TARGET else f"return {r['type']} {_slash(r['target'])};"
            L.append(f'{loc} {{ add_header X-Redirect-By "super-seo"; {ret} }}')
        return "\n".join(L) + "\n"
    if fmt == "netlify":
        for r in rules:
            if r["format"] == "regex":
                L.append(f"# skipped (regex not supported by Netlify): {r['origin']}")
            elif r["type"] in NO_TARGET:
                L.append(f"{_slash(r['origin'])}  /404.html  {r['type']}!")
            else:
                L.append(f"{_slash(r['origin'])}  {_slash(r['target'])}  {r['type']}")
        return "\n".join(L) + "\n"
    if fmt in ("vercel", "next"):
        items, notes = [], []
        for r in rules:
            if r["format"] == "regex" or r["type"] in NO_TARGET:
                notes.append(f"{r['origin']} ({r['type']}{', regex' if r['format'] == 'regex' else ''}) needs middleware")
                continue
            it = {"source": _slash(r["origin"]), "destination": _slash(r["target"])}
            if r["type"] in (301, 308):
                it["permanent"] = True
            elif r["type"] == 307:
                it["permanent"] = False
            else:
                it["statusCode"] = r["type"]
            items.append(it)
        if fmt == "vercel":
            return json.dumps({"redirects": items}, indent=2) + "\n" + "".join(f"// not exported: {n}\n" for n in notes)
        body = ",\n".join("      " + json.dumps(i).replace('"source"', "source").replace('"destination"', "destination")
                          .replace('"permanent"', "permanent").replace('"statusCode"', "statusCode") for i in items)
        out = "// next.config.js\n  async redirects() {\n    return [\n" + body + "\n    ];\n  },\n"
        return out + "".join(f"// not exported: {n}\n" for n in notes)
    raise ValueError(fmt)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="redirect map file")
    ap.add_argument("--format", choices=["csv", "apache", "nginx", "netlify", "vercel", "next", "json"], default=None,
                    help="input format (default: detect from name/content)")
    ap.add_argument("--base", default=None, help="site origin, e.g. https://example.com (same-host absolute URLs become paths)")
    ap.add_argument("--check-targets", action="store_true", help="HEAD each target (needs --base for relative targets)")
    ap.add_argument("--flatten", action="store_true", help="rewrite chains to their final target and drop loops/self redirects")
    ap.add_argument("--export", choices=["csv", "apache", "htaccess", "nginx", "netlify", "vercel", "next"], default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-private", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    rules = detect_and_parse(Path(a.file), a.format)
    findings = validate(rules, a.base)
    for r in rules:
        if not export_safe(r) and r["format"] != "pattern":
            findings.append(finding("error", "unsafe_characters", r,
                                    "Origin/target contains whitespace, quotes, ';', braces or control characters; "
                                    "it is never exported to server config (percent-encode it, e.g. %20)."))
    if a.check_targets:
        findings += check_targets(rules, a.base, a.allow_private)
    out_rules = flatten(rules, a.base) if a.flatten else rules
    if a.export:
        if any(f["code"] == "control_chars" for f in findings):
            print("refusing to export: the map contains control characters (see the findings without --export)", file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(export(out_rules, a.export))
        errs = [f for f in findings if f["severity"] == "error"]
        if errs:
            print(f"{len(errs)} error(s) in the source map; run without --export to see them.", file=sys.stderr)
        return
    res = {"file": a.file, "rules": len(rules), "errors": sum(f["severity"] == "error" for f in findings),
           "warnings": sum(f["severity"] == "warning" for f in findings), "findings": findings}
    if a.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    print(f"# Redirect check: {a.file} — {len(rules)} rule(s), {res['errors']} error(s), {res['warnings']} warning(s)\n")
    for f in findings:
        print(f"- **{f['severity']}** `{f['code']}` line {f['line']}: {f['origin']} → {f['target'] or '(none)'} — {f['message']}")
    if not findings:
        print("No problems found.")
    sys.exit(1 if res["errors"] else 0)


if __name__ == "__main__":
    main()
