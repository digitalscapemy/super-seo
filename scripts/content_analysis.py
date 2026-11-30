#!/usr/bin/env python3
"""content_analysis.py - Yoast-style keyphrase + readability scoring (Free + Premium rules) for one page.

Re-implements the YoastSEO.js assessment rules documented in references/yoast-analysis-spec.md and
references/yoast-addons-premium.md (clean-room: same thresholds, our own code and word lists), and adds
Malay (ms) and Indonesian (id) language packs, which Yoast does not support for Malay.

Input: a URL, or a local .html / .md / .mdx file. Markdown front matter keys used when present:
title, description, slug, keyphrase (or focus_keyphrase), synonyms, cornerstone, lang.

  python content_analysis.py https://example.com/blog/e-invois --keyphrase "e-invois" --lang ms
  python content_analysis.py content/post.mdx --keyphrase "invoice software" --synonyms "billing software" --json
  python content_analysis.py page.html --keyphrase "running shoes" --mode product --cornerstone
  python content_analysis.py https://shop.example/p/x --keyphrase "x" --related "y,z" --mode product

Modes: post (default) | product | taxonomy | video | location. Scores follow Yoast:
  each check 0-9 (<=4 red, 5-7 orange, >7 green); SEO overall = round(sum*100/(n*9)) (1-40 red, 41-70 orange, 71+ green);
  readability = penalty points (bad 3, ok 2) -> 90 / 60 / 30.
Premium-equivalent checks included: synonyms, word forms (light stemmer), related keyphrases (<=4, scored
separately), keyphrase distribution, title, word complexity (only with --frequency-list), text formality (en).
Insights: prominent words, Flesch (en), reading time. "ai_fix_candidates" lists blocks worth rewriting.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

LANG_DIR = HERE / "lang"
_LANG_CACHE: dict[str, dict] = {}


def load_lang(code: str) -> dict:
    code = (code or "en").lower().split("-")[0].split("_")[0]
    if code not in ("en", "ms", "id"):
        code = "en" if code not in ("my", "zsm") else "ms"
    if code not in _LANG_CACHE:
        d = json.loads((LANG_DIR / f"{code}.json").read_text(encoding="utf-8"))
        d["_fw"] = set(d.get("function_words", []))
        d["_tw_single"] = {t for t in d.get("transition_words", []) if " " not in t}
        d["_tw_multi"] = [t.split() for t in d.get("transition_words", []) if " " in t]
        d["_abbr"] = set(d.get("abbreviations", []))
        _LANG_CACHE[code] = d
    return _LANG_CACHE[code]


# ---------------------------------------------------------------- HTML -> blocks
SKIP_TAGS = {"blockquote", "code", "pre", "kbd", "samp", "var", "q", "cite", "iframe", "object", "canvas", "svg", "math",
             "script", "style", "noscript", "template", "textarea", "input", "form", "meter", "progress", "title", "select",
             "button", "output", "map", "head"}
PAGE_CHROME = {"header", "nav", "footer", "aside"}
SKIP_CLASSES = ("yoast-table-of-contents", "yoast-reading-time", "breadcrumb", "toc", "table-of-contents")
BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "figcaption", "td", "th", "dt", "dd", "caption"}
VOID = {"br", "img", "hr", "meta", "link", "input", "source", "area", "base", "col", "embed", "param", "track", "wbr"}


class PageExtract(HTMLParser):
    """Collects head metadata and content blocks; content = first <article>, else <main>, else <body>."""

    def __init__(self, content_scope: str = "auto"):
        super().__init__(convert_charrefs=True)
        self.scope_pref = content_scope
        self.title = ""
        self.meta: dict[str, str] = {}
        self.canonical = ""
        self.html_lang = ""
        self.jsonld: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._buf_jsonld: list[str] = []
        self.stack: list[tuple[str, bool]] = []  # (tag, skip)
        self.skip_depth = 0
        self.blocks: list[dict] = []
        self.cur: dict | None = None
        self.implicit: dict | None = None
        self.links: list[dict] = []
        self.images: list[dict] = []
        self.cur_link: dict | None = None
        self.list_depth = 0
        self.table_depth = 0
        self.scopes = {"article": 0, "main": 0}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").lower()
        if tag == "html":
            self.html_lang = a.get("lang", "") or ""
        if tag == "title" and not self.title:
            self._in_title = True
        if tag == "meta":
            k = (a.get("name") or a.get("property") or "").lower()
            if k:
                self.meta.setdefault(k, a.get("content", "") or "")
        if tag == "link" and "canonical" in (a.get("rel") or "").lower():
            self.canonical = a.get("href", "") or ""
        if tag == "script" and "ld+json" in (a.get("type") or "").lower():
            self._in_jsonld = True
            self._buf_jsonld = []
        if tag in VOID:
            if tag == "img" and not self.skip_depth:
                self.images.append({"src": a.get("src") or a.get("data-src") or "", "alt": a.get("alt"),
                                    "id": a.get("id") or "", "scope": self._scopes_now()})
            if tag == "br" and self.cur is not None:
                self.cur["text"] += " "
            return
        skip = tag in SKIP_TAGS or tag in PAGE_CHROME and self.scopes["article"] == 0 or any(c in cls for c in SKIP_CLASSES)
        if tag in ("article", "main"):
            self.scopes[tag] += 1
        self.stack.append((tag, skip))
        if skip:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag in ("ul", "ol"):
            self.list_depth += 1
        if tag == "table":
            self.table_depth += 1
        if tag == "a":
            self.cur_link = {"href": a.get("href") or "", "rel": (a.get("rel") or "").lower(), "text": "",
                             "scope": self._scopes_now()}
        if tag in BLOCK_TAGS:
            self._close_implicit()
            self._close_block()
            self.cur = {"type": "h" if tag[0] == "h" and tag[1:].isdigit() else ("li" if tag == "li" else
                        ("caption" if tag in ("figcaption", "caption") else "p")),
                        "tag": tag, "level": int(tag[1]) if tag[0] == "h" and tag[1:].isdigit() else 0,
                        "text": "", "classes": cls, "in_list": self.list_depth > 0, "in_table": self.table_depth > 0,
                        "scope": self._scopes_now()}

    def _scopes_now(self) -> tuple:
        return (self.scopes["article"] > 0, self.scopes["main"] > 0)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        # pop to the matching tag
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for t, sk in self.stack[i:][::-1]:
                    if sk:
                        self.skip_depth -= 1
                    if t in ("article", "main"):
                        self.scopes[t] -= 1
                    if not sk and not self.skip_depth:
                        if t in ("ul", "ol"):
                            self.list_depth = max(0, self.list_depth - 1)
                        if t == "table":
                            self.table_depth = max(0, self.table_depth - 1)
                del self.stack[i:]
                break
        if tag == "title":
            self._in_title = False
        if tag == "script" and self._in_jsonld:
            self._in_jsonld = False
            self.jsonld.append("".join(self._buf_jsonld))
        if self.skip_depth:
            return
        if tag == "a" and self.cur_link is not None:
            self.cur_link["text"] = re.sub(r"\s+", " ", self.cur_link["text"]).strip()
            self.links.append(self.cur_link)
            self.cur_link = None
        if tag in BLOCK_TAGS:
            self._close_block()
        if tag in ("div", "section", "article", "main", "body", "td"):
            self._close_implicit()

    def handle_data(self, d):
        if self._in_title:
            self.title += d
        if self._in_jsonld:
            self._buf_jsonld.append(d)
            return
        if self.skip_depth or not self.stack:
            return
        if self.cur_link is not None:
            self.cur_link["text"] += d
        if self.cur is not None:
            self.cur["text"] += d
        elif d.strip() and any(t == "body" for t, _ in self.stack):
            if self.implicit is None:
                self.implicit = {"type": "p", "tag": "p", "level": 0, "text": "", "classes": "", "implicit": True,
                                 "in_list": self.list_depth > 0, "in_table": self.table_depth > 0, "scope": self._scopes_now()}
            self.implicit["text"] += d

    def _close_block(self):
        if self.cur is not None:
            self.cur["text"] = re.sub(r"\s+", " ", self.cur["text"]).strip()
            if self.cur["text"]:
                self.blocks.append(self.cur)
            self.cur = None

    def _close_implicit(self):
        if self.implicit is not None:
            self.implicit["text"] = re.sub(r"\s+", " ", self.implicit["text"]).strip()
            if self.implicit["text"]:
                self.blocks.append(self.implicit)
            self.implicit = None

    def close(self):
        super().close()
        self._close_block()
        self._close_implicit()
        self.title = re.sub(r"\s+", " ", self.title).strip()


def pick_scope(items: list[dict]) -> list[dict]:
    """Keep items inside <article> if any exist, else inside <main>, else everything."""
    if any(i["scope"][0] for i in items):
        return [i for i in items if i["scope"][0]]
    if any(i["scope"][1] for i in items):
        return [i for i in items if i["scope"][1]]
    return items


# ---------------------------------------------------------------- Markdown -> HTML (small subset)
FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def parse_front_matter(text: str) -> tuple[dict, str]:
    m = FM_RE.match(text)
    if not m:
        return {}, text
    fm = {}
    for line in m.group(1).splitlines():
        mm = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if mm:
            v = mm.group(2).strip().strip('"').strip("'")
            fm[mm.group(1).lower()] = v
    return fm, text[m.end():]


def md_to_html(md: str) -> str:
    md = re.sub(r"```.*?```", "", md, flags=re.S)
    md = re.sub(r"^\s*(import|export)\s.*$", "", md, flags=re.M)
    md = re.sub(r"<([A-Z][\w.]*)[^>]*/>", "", md)
    md = re.sub(r"</?[A-Z][\w.]*[^>]*>", "", md)
    out, para, in_list = [], [], None

    def inline(s: str) -> str:
        s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)[^)]*\)", lambda m: f'<img alt="{m.group(1)}" src="{m.group(2)}">', s)
        s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)", lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        return re.sub(r"[*_]{1,3}([^*_]+)[*_]{1,3}", r"\1", s)

    def flush():
        nonlocal para
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para = []

    for line in md.splitlines():
        s = line.strip()
        h = re.match(r"^(#{1,6})\s+(.*)$", s)
        li = re.match(r"^([-*+]|\d+[.)])\s+(.*)$", s)
        if not s:
            flush()
            if in_list:
                out.append(f"</{in_list}>")
                in_list = None
            continue
        if s.startswith(">"):
            flush()
            continue
        if s.startswith("|"):
            flush()
            cells = [c.strip() for c in s.strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            out.append("<table><tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr></table>")
            continue
        if h:
            flush()
            n = len(h.group(1))
            out.append(f"<h{n}>{inline(h.group(2))}</h{n}>")
        elif li:
            flush()
            kind = "ol" if li.group(1)[0].isdigit() else "ul"
            if in_list != kind:
                if in_list:
                    out.append(f"</{in_list}>")
                out.append(f"<{kind}>")
                in_list = kind
            out.append(f"<li>{inline(li.group(2))}</li>")
        else:
            para.append(s)
    flush()
    if in_list:
        out.append(f"</{in_list}>")
    return "<html><body><article>" + "\n".join(out) + "</article></body></html>"


# ---------------------------------------------------------------- text primitives
QUOTES = "\"“”„‟〝〞〟＂"
BOUNDARY_CHARS = "  —۔؟،؛\n\r\t.,()”“〝〞〟‟„\"+;!¡?¿:/»«‹›<>[]{}*&%#@=|~^`'‘’‛…"


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def tokens(text: str, lang: dict) -> list[str]:
    """Lowercase match tokens. Hyphen is a boundary for en, not for ms/id (kanak-kanak = one word)."""
    seps = BOUNDARY_CHARS + ("-–" if lang.get("hyphen_is_boundary", True) else "–")
    t = text.lower().replace("’", "'")
    out, cur = [], []
    for ch in t:
        if ch in seps or ch.isspace():
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return [x.strip("-'") for x in out if x.strip("-'")]


def words(text: str) -> list[str]:
    """Yoast getWords: split on whitespace, strip punctuation, drop empties."""
    out = []
    for p in text.split():
        p = p.strip(".,;:!?()[]{}\"'“”‘’«»…—–-*/\\|<>")
        if p and re.search(r"\w", p):
            out.append(p)
    return out


SENT_END = re.compile(r"([.!?…؟۔]+[\"”’»)]*)(\s+)(?=[\"“‘«(\[]?[A-Z0-9À-ÖØ-Þ])")


def sentences(text: str, lang: dict) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts, last = [], 0
    for m in SENT_END.finditer(text):
        before = text[last:m.start()].split()
        prev = before[-1].lower().rstrip(".") if before else ""
        if m.group(1) == "." and (prev in lang["_abbr"] or (len(prev) == 1 and prev.isalpha())):
            continue
        parts.append(text[last:m.end(1)].strip())
        last = m.end()
    tail = text[last:].strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


# ---------------------------------------------------------------- stemmers (light, our own)
EN_SUFFIXES = ("ational", "fulness", "iveness", "ization", "ations", "ation", "ments", "ment", "ness", "ings", "ing",
               "ies", "ied", "ers", "est", "ful", "ly", "ed", "er", "es", "s")
MS_PREFIXES = ("memper", "pemper", "diper", "menge", "penge", "meng", "meny", "peng", "peny", "mem", "men", "pem", "pen",
               "ber", "ter", "per", "me", "pe", "be", "te", "di", "ke", "se")
MS_SUFFIXES = ("kannya", "annya", "inya", "kan", "an", "i")
MS_PARTICLES = ("lah", "kah", "tah", "pun")
MS_POSSESSIVE = ("nya", "ku", "mu")
MEN_RESTORE = {"meny": "s", "peny": "s", "mem": "p", "pem": "p", "men": "t", "pen": "t", "meng": "k", "peng": "k"}


def stem(word: str, lang: dict) -> str:
    w = word.lower()
    if lang.get("stemmer") == "en":
        if len(w) <= 4:
            return w
        for suf in EN_SUFFIXES:
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                if suf in ("ies", "ied"):
                    w += "y"
                elif suf in ("ing", "ed", "er", "est") and len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                    w = w[:-1]
                break
        if len(w) > 4 and w.endswith("e"):
            w = w[:-1]
        return w
    if lang.get("stemmer") == "malay":
        if "-" in w:  # reduplication: buku-buku -> buku
            a, _, b = w.partition("-")
            if a == b or b.startswith(a[:3]):
                w = a
        for p in MS_PARTICLES:
            if w.endswith(p) and len(w) - len(p) >= 4:
                w = w[: -len(p)]
                break
        for p in MS_POSSESSIVE:
            if w.endswith(p) and len(w) - len(p) >= 4:
                w = w[: -len(p)]
                break
        for p in MS_PREFIXES:
            if w.startswith(p) and len(w) - len(p) >= 3:
                rest = w[len(p):]
                if p in MEN_RESTORE and rest and rest[0] in "aeiou":
                    rest = MEN_RESTORE[p] + rest
                w = rest
                break
        for s in MS_SUFFIXES:
            if w.endswith(s) and len(w) - len(s) >= 4:
                w = w[: -len(s)]
                break
        return w
    return w


# ---------------------------------------------------------------- topics (keyphrase / synonyms)
def make_topic(phrase: str, lang: dict, text_tokens: list[str], use_forms: bool) -> dict | None:
    raw = phrase.strip()
    if not raw:
        return None
    exact = len(raw) >= 2 and raw[0] in QUOTES and raw[-1] in QUOTES
    core = raw.strip(QUOTES).strip().lower()
    toks = tokens(core, lang)
    if not toks:
        return None
    if exact:
        return {"phrase": core, "exact": True, "seq": toks, "words": [core], "forms": [{core}], "all_function": False,
                "raw_tokens": toks}
    content = [t for t in toks if t not in lang["_fw"]]
    all_function = not content
    if all_function:
        content = toks
    by_stem: dict[str, set] = {}
    if use_forms:
        for t in text_tokens:
            by_stem.setdefault(stem(t, lang), set()).add(t)
    forms = []
    for t in content:
        f = {t, fold(t)}
        if use_forms:
            f |= by_stem.get(stem(t, lang), set())
        forms.append(f)
    return {"phrase": core, "exact": False, "seq": toks, "words": content, "forms": forms, "all_function": all_function,
            "raw_tokens": toks}


def seq_count(seq: list[str], toks: list[str]) -> int:
    n, k = 0, len(seq)
    i = 0
    while i + k <= len(toks):
        if toks[i:i + k] == seq:
            n += 1
            i += k
        else:
            i += 1
    return n


def topic_percent(topic: dict, toks: list[str]) -> int:
    if topic["exact"]:
        return 100 if seq_count(topic["seq"], toks) else 0
    folded = {fold(t) for t in toks} | set(toks)
    found = sum(1 for f in topic["forms"] if f & folded)
    return round(found / len(topic["forms"]) * 100)


def best_percent(topics: list[dict], toks: list[str]) -> int:
    best = 0
    for i, t in enumerate(topics):
        p = topic_percent(t, toks)
        if i == 0 and p == 100:
            return 100
        best = max(best, p)
    return best


def sentence_count(topic: dict, toks: list[str]) -> int:
    """Yoast keywordCount for one sentence: all content words present -> min count over words."""
    if topic["exact"]:
        return seq_count(topic["seq"], toks)
    counts = [sum(1 for t in toks if t in f or fold(t) in f) for f in topic["forms"]]
    return min(counts) if counts and all(counts) else 0


# ---------------------------------------------------------------- Arial 20px width
_ARIAL = {" ": 569, "!": 569, '"': 727, "#": 1139, "$": 1139, "%": 1821, "&": 1366, "'": 391, "(": 682, ")": 682, "*": 797,
          "+": 1196, ",": 569, "-": 682, ".": 569, "/": 569, ":": 569, ";": 569, "<": 1196, "=": 1196, ">": 1196, "?": 1139,
          "@": 2079, "[": 569, "\\": 569, "]": 569, "^": 961, "_": 1139, "`": 682, "{": 684, "|": 532, "}": 684, "~": 1196,
          "A": 1366, "B": 1366, "C": 1479, "D": 1479, "E": 1366, "F": 1251, "G": 1593, "H": 1479, "I": 569, "J": 1024,
          "K": 1366, "L": 1139, "M": 1706, "N": 1479, "O": 1593, "P": 1366, "Q": 1593, "R": 1479, "S": 1366, "T": 1251,
          "U": 1479, "V": 1366, "W": 1933, "X": 1366, "Y": 1366, "Z": 1251, "a": 1139, "b": 1139, "c": 1024, "d": 1139,
          "e": 1139, "f": 569, "g": 1139, "h": 1139, "i": 455, "j": 455, "k": 1024, "l": 455, "m": 1706, "n": 1139,
          "o": 1139, "p": 1139, "q": 1139, "r": 682, "s": 1024, "t": 569, "u": 1139, "v": 1024, "w": 1479, "x": 1024,
          "y": 1024, "z": 1024, "–": 1139, "—": 2048, "|": 532, "·": 682, "•": 717, "’": 455, "‘": 455, "“": 682, "”": 682}
for _d in "0123456789":
    _ARIAL[_d] = 1139


def title_width_px(title: str) -> float:
    """Approximate rendered width of a title in Arial 20px (what Yoast's snippet editor measures)."""
    total = 0
    for ch in title:
        if ch in _ARIAL:
            total += _ARIAL[ch]
        else:
            base = fold(ch)
            total += _ARIAL.get(base[:1], 1139) if base else 1139
    return round(total / 2048 * 20, 1)


# ---------------------------------------------------------------- helpers
def rating(score) -> str:
    if score is None:
        return "n/a"
    if score == 0:
        return "feedback"
    if score <= 4:
        return "bad"
    if score <= 7:
        return "ok"
    return "good"


def result(rid: str, score, text: str, **extra) -> dict:
    return {"id": rid, "score": score, "rating": rating(score), "text": text, **extra}


def syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


INFORMAL_PRON = ["I", "you", "me", "my", "mine", "your", "yours", "myself", "yourself", "yourselves"]
FORMAL_PRON = ["we", "they", "their", "theirs", "themselves", "us", "our", "ours", "ourselves", "it", "its", "itself"]


def text_formality(sents: list[str]) -> str | None:
    """Premium text-formality decision tree (English). Case-sensitive pronoun matching, as in Yoast."""
    text = " ".join(sents)
    if len(text) < 50 or not sents:
        return None
    ws = text.split()
    ws = [x.strip(".,;:!?()\"'") for x in ws]
    n = len(ws) or 1
    cps = sum(len(s) for s in sents) / len(sents)
    wps = n / len(sents)
    inf = sum(1 for x in ws if x in INFORMAL_PRON) / n
    fml = sum(1 for x in ws if x in FORMAL_PRON) / n
    if inf <= 0.01805790513753891:
        if cps <= 90.87325286865234:
            if cps <= 73.79549026489258:
                return "informal"
            return "formal" if cps <= 86.5999984741211 else "informal"
        return "formal" if (cps <= 172.26373291015625 and fml <= 0.05696944147348404) else "informal"
    if inf <= 0.04157066158950329:
        if wps <= 24.832167625427246:
            return "informal"
        return "formal" if fml <= 0.0007042253273539245 else "informal"
    if inf <= 0.06274875998497009:
        return "informal" if inf <= 0.06258514896035194 else "formal"
    return "informal"


NUM_PUNCT = re.compile(r"^[0-9‘’“”\"'.…?!:;,¿¡«»&*@#±^%$|~=+§`\[\](){}⟨⟩<>/\\–\-—×\s]+$")


def prominent_words(toks_body: list[str], lang: dict, attribute_toks: list[str] | None = None, min_occ: int = 5,
                    limit: int = 20) -> list[dict]:
    """Prominent words: function words dropped, merged on stem; attribute words (title, meta, headings, keyphrase) x3."""
    counts: dict[str, int] = {}
    shown: dict[str, dict[str, int]] = {}

    def add(t, w):
        if t in lang["_fw"] or NUM_PUNCT.match(t) or len(t) < 2:
            return
        s = stem(t, lang)
        counts[s] = counts.get(s, 0) + w
        shown.setdefault(s, {})
        shown[s][t] = shown[s].get(t, 0) + w

    for t in toks_body:
        add(t, 1)
    for t in attribute_toks or []:
        add(t, 3)
    rows = [{"stem": s, "word": (s if s in shown[s] else max(shown[s], key=shown[s].get)), "occurrences": c}
            for s, c in counts.items() if c >= min_occ]
    rows.sort(key=lambda r: (-r["occurrences"], r["stem"]))
    return rows[:limit]


# ---------------------------------------------------------------- the paper
class Paper:
    def __init__(self, html: str, lang_code: str | None = None, url: str = "", overrides: dict | None = None,
                 content_scope: str = "auto"):
        ov = overrides or {}
        px = PageExtract(content_scope)
        px.feed(html)
        px.close()
        self.url = url
        self.title = ov.get("title") or px.meta.get("og:title_seo") or px.title
        self.description = ov.get("description") if ov.get("description") is not None else px.meta.get("description", "")
        self.html_lang = px.html_lang
        self.lang = load_lang(ov.get("lang") or px.html_lang or "en")
        self.canonical = px.canonical
        self.meta = px.meta
        self.jsonld = px.jsonld
        self.blocks = pick_scope(px.blocks)
        self.links = pick_scope(px.links)
        self.images = pick_scope(px.images)
        path = urlparse(ov.get("slug_url") or url or self.canonical or "").path
        self.is_front = ov.get("slug") is None and path in ("", "/")
        self.slug = ov.get("slug") if ov.get("slug") is not None else (path.rstrip("/").rsplit("/", 1)[-1] if path else "")
        self.permalink_host = urlparse(url or self.canonical or "").hostname or ""
        h1s = [b["text"] for b in self.blocks if b["type"] == "h" and b["level"] == 1]
        self.text_title = ov.get("post_title") or (h1s[0] if h1s else "")
        self.date = ov.get("date") or ""
        for b in self.blocks:
            b["sentences"] = sentences(b["text"], self.lang)
            b["tokens"] = tokens(b["text"], self.lang)
            b["words"] = words(b["text"])
        self.all_tokens = [t for b in self.blocks for t in b["tokens"]]
        self.word_count = sum(len(b["words"]) for b in self.blocks)
        self.plain = " ".join(b["text"] for b in self.blocks)

    def sentence_list(self, exclude_lists_tables: bool = False) -> list[dict]:
        out = []
        for b in self.blocks:
            if exclude_lists_tables and (b["in_list"] or b["in_table"]):
                continue
            for s in b["sentences"]:
                out.append({"text": s, "block": b})
        return out


# ---------------------------------------------------------------- assessments: SEO
def a_introduction(p: Paper, topics) -> dict:
    if not topics or not p.blocks:
        return result("introductionKeyword", 3, "No keyphrase or text: add both so the introduction can be checked.")
    first = next((b for b in p.blocks if b["type"] == "p" and not re.match(r"^\[(caption|gallery|embed|playlist)", b["text"])), None)
    if not first:
        return result("introductionKeyword", 3, "No introduction paragraph found.")
    for s in first["sentences"]:
        if best_percent(topics, tokens(s, p.lang)) == 100:
            return result("introductionKeyword", 9, "Keyphrase in introduction: well done.")
    if best_percent(topics, first["tokens"]) == 100:
        return result("introductionKeyword", 6, "Keyphrase words are in the first paragraph but not in one sentence. Put them together.")
    return result("introductionKeyword", 3, "Your keyphrase (or a synonym) does not appear in the first paragraph. Mention the topic right away.")


def a_kp_length(kp: dict | None, lang: dict, product: bool) -> dict:
    if not kp:
        return result("keyphraseLength", -999, "No focus keyphrase set. Add one to get an SEO score.")
    L = 1 if kp["exact"] else len(kp["words"])
    has_fw = bool(lang["_fw"])
    if product:
        if 4 <= L <= 6:
            s = 9
        elif L < 3 or L >= 9:
            s = 3
        else:
            s = 6
        return result("keyphraseLength", s, f"Keyphrase length: {L} content word(s); 4-6 is recommended for product pages.", length=L)
    if has_fw:
        s = 9 if L <= 4 else (6 if L <= 8 else 3)
    else:
        s = 9 if L <= 6 else (6 if L <= 9 else 3)
    return result("keyphraseLength", s, f"Keyphrase length: {L} content word(s)." + ("" if s == 9 else " Shorter keyphrases match more searches."), length=L)


def a_density(p: Paper, kp: dict | None, use_forms: bool) -> dict:
    W = p.word_count
    if not kp or not W:
        return result("keyphraseDensity", -50, "No keyphrase or text.")
    count = sum(sentence_count(kp, tokens(s["text"], p.lang)) for s in p.sentence_list())
    L = 1 if kp["exact"] else len(kp["words"])
    f = 0.7 + L / 3
    density = count / W * 100
    kd = density * f
    mx = 3.5 if use_forms else 3.0
    rec_min = max(2, math.ceil(0.5 * W / (100 * f)))
    rec_max = max(2, math.floor(mx * W / (100 * f)))
    extra = {"count": count, "words": W, "density": round(density, 2), "adjusted_density": round(kd, 2),
             "recommended_min": rec_min, "recommended_max": rec_max}
    if W < 100:
        lo, hi = 1, (2 if W > 50 else 1)
        if count == 0:
            s = 4
        elif lo <= count <= hi:
            s = 9
        elif count == hi + 1:
            s = -10
        else:
            s = -50
        return result("keyphraseDensity", s, f"Keyphrase found {count} time(s) in a short text (aim for {lo}-{hi}).", **extra)
    if count == 0:
        return result("keyphraseDensity", 4, f"Keyphrase not found in the text. Use it {rec_min}-{rec_max} times.", **extra)
    if kd < 0.5 or count == 1:
        return result("keyphraseDensity", 4, f"Keyphrase found {count} time(s); that is below the minimum of {rec_min}.", **extra)
    if kd <= mx or (count == 2 and rec_min <= 2):
        return result("keyphraseDensity", 9, f"Keyphrase density: found {count} time(s). Good.", **extra)
    if kd <= 4:
        return result("keyphraseDensity", -10, f"Keyphrase found {count} time(s), above the maximum of {rec_max}. Don't over-optimise.", **extra)
    return result("keyphraseDensity", -50, f"Keyphrase found {count} time(s), far above the maximum of {rec_max}. This reads as stuffing.", **extra)


def a_meta_kw(p: Paper, topics) -> dict:
    if not topics or not p.description:
        return result("metaDescriptionKeyword", 3, "No keyphrase or meta description.")
    total = 0
    for s in sentences(p.description, p.lang) or [p.description]:
        toks = tokens(s, p.lang)
        for t in topics:
            c = sentence_count(t, toks)
            if c:
                total += c
                used = set().union(*t["forms"]) if not t["exact"] else set(t["seq"])
                toks = [x for x in toks if x not in used]
    if total in (1, 2):
        return result("metaDescriptionKeyword", 9, "Keyphrase in meta description: good.", count=total)
    if total >= 3:
        return result("metaDescriptionKeyword", 3, f"Keyphrase appears {total} times in the meta description; 2 is the advised maximum.", count=total)
    return result("metaDescriptionKeyword", 3, "The meta description does not contain the keyphrase. Add it.", count=0)


def a_meta_len(p: Paper, cornerstone: bool) -> dict:
    L = len(p.description or "")
    if L and p.date:
        L += len(p.date) + 3
    if L == 0:
        return result("metaDescriptionLength", 1, "No meta description. Write one (121-156 characters); otherwise the search engine picks text itself.", length=0)
    if L <= 120:
        return result("metaDescriptionLength", 3 if cornerstone else 6, f"Meta description is {L} characters; use up to 156.", length=L)
    if L <= 156:
        return result("metaDescriptionLength", 9, f"Meta description length: {L} characters. Good.", length=L)
    return result("metaDescriptionLength", 3 if cornerstone else 6, f"Meta description is {L} characters; over 156 may be cut off.", length=L)


def a_subheadings_kw(p: Paper, topics, cornerstone: bool) -> dict:
    if not topics or not p.blocks:
        return result("subheadingsKeyword", 1, "No keyphrase or text.")
    heads = [b for b in p.blocks if b["type"] == "h" and b["level"] in (2, 3) and b["text"]]
    n = len(heads)
    limit = 250 if cornerstone else 300
    if n == 0:
        if p.word_count >= limit:
            return result("subheadingsKeyword", 2, "No H2/H3 subheadings. Add some and use the keyphrase in a few.")
        return result("subheadingsKeyword", 9, "Text is short enough not to need subheadings.")
    need = 50 if p.lang["_fw"] else 99.999
    m = sum(1 for h in heads if best_percent(topics, h["tokens"]) > need)
    lo, hi = math.ceil(0.3 * n), math.floor(0.75 * n)
    if 0 < m < lo:
        s, txt = 3, f"{m} of {n} subheadings reflect the topic; aim for at least {lo}."
    elif n > 1 and m > hi:
        s, txt = 3, f"{m} of {n} subheadings reflect the topic; that looks over-optimised (max {hi})."
    elif (n == 1 and m == 1) or (lo <= m <= hi and m > 0):
        s, txt = 9, f"Keyphrase in subheadings: {m} of {n}. Good."
    else:
        s, txt = 3, "None of your H2/H3 subheadings reflect the topic. Use the keyphrase or a synonym in some."
    return result("subheadingsKeyword", s, txt, headings=n, matching=m)


def _link_is_self(href: str, p: Paper) -> bool:
    if href.startswith("#"):
        return True
    return bool(p.url) and href.split("#")[0].rstrip("/") == p.url.split("#")[0].rstrip("/")


def a_competing_links(p: Paper, topics) -> dict:
    bad = []
    for ln in p.links:
        if not topics or _link_is_self(ln["href"], p) or not ln["text"]:
            continue
        at = tokens(ln["text"], p.lang)
        for t in topics:
            if topic_percent(t, at) != 100:
                continue
            content = [x for x in at if x not in p.lang["_fw"]] or at
            if t["exact"]:
                ok = all(x in t["seq"] for x in content)
            else:
                ok = all(any(x in f or fold(x) in f for f in t["forms"]) for x in content)
            if ok:
                bad.append(ln["href"])
                break
    if bad:
        return result("textCompetingLinks", 2, f"{len(bad)} link(s) use your keyphrase as anchor text. You compete with yourself: link with other words.", links=bad[:10])
    return result("textCompetingLinks", 8, "No links use your keyphrase as anchor text. Good.")


def a_images(p: Paper, product: bool) -> dict:
    n = len(p.images)
    if n == 0:
        return result("images", 3, "No images in the content. Add at least one relevant image.", count=0)
    if product and n < 4:
        return result("images", 6, f"{n} image(s); at least 4 are recommended on product pages.", count=n)
    return result("images", 9, f"Images: {n}. Good.", count=n)


def a_alt_family(p: Paper, kp_topics) -> list[dict]:
    out = []
    lang = p.lang
    alts = [(i, (i["alt"] or "").strip()) for i in p.images if i.get("alt") is not None and (i["alt"] or "").strip()]
    lens = [a for _, a in alts if len(a) <= 10 or len(a) >= 200]
    if lens:
        out.append(result("altTextLength", 6, f"{len(lens)} alt text(s) are very short (<=10) or very long (>=200 characters).", examples=lens[:5]))
    seen: dict[str, set] = {}
    for i, a in alts:
        seen.setdefault(a.lower(), set()).add(i["id"] or i["src"])
    dups = [a for a, ids in seen.items() if len(ids) > 1]
    if dups:
        out.append(result("duplicateAltText", 6, f"{len(dups)} alt text(s) are used on different images. Describe each image.", examples=dups[:5]))
    red = []
    for _, a in alts:
        first = (sentences(a, lang) or [a])[0].lower()
        if any(re.search(r"(^|\W)" + re.escape(ph) + r"(\W|$)", first) for ph in lang.get("redundant_alt_phrases", [])):
            red.append(a)
    if red:
        out.append(result("redundantPhraseInAltText", 6, "Alt text starts with phrases like 'image of'. Screen readers already say it is an image.", examples=red[:5]))
    nd = []
    names = set(lang.get("non_descriptive_alt", []))
    for i, a in alts:
        al = a.lower()
        fname = Path(urlparse(i["src"]).path).stem.lower() if i["src"] else ""
        fname_base = re.sub(r"-\d+x\d+$", "", fname)
        if (al in names or re.fullmatch(r"[\d\W_]+", al) or re.search(r"\.(jpe?g|png|gif|webp|avif|svg)$", al)
                or re.fullmatch(r"(img|image|dsc|dcim|pxl|photo|screenshot|whatsapp image)[\s_-]*[\d\s_.:-]*", al)
                or (fname_base and al.replace(" ", "-") in (fname, fname_base))):
            nd.append(a)
    if nd:
        out.append(result("nonDescriptiveAltText", 3, "Some alt texts are placeholders or file names. Describe what the image shows.", examples=nd[:5]))
    if kp_topics:
        over, twice = [], []
        for _, a in alts:
            c = 0
            for s in sentences(a, lang) or [a]:
                toks = tokens(s, lang)
                for t in kp_topics:
                    k = sentence_count(t, toks)
                    c += k
            limit = 1 if kp_topics[0]["exact"] else 2
            if c > limit:
                over.append(a)
            elif c == 2:
                twice.append(a)
        if over:
            out.append(result("keyphraseStuffingInAltText", 3, "Keyphrase is stuffed into alt text. Use it at most once per image.", examples=over[:5]))
        elif twice:
            out.append(result("keyphraseStuffingInAltText", 6, "Keyphrase appears twice in one alt text. Once is enough.", examples=twice[:5]))
    return out


TEXT_LENGTH = {  # (recMin->9, slightly->6, below->3, far->-10, else -20)
    "post": (300, 250, 200, 100), "cornerstone": (900, 400, None, None),
    "product": (200, 150, 100, 50), "product_cornerstone": (400, 300, None, None), "taxonomy": (30, 10, 1, None),
}


def a_text_length(p: Paper, profile: str) -> dict:
    W = p.word_count
    rec, slight, below, far = TEXT_LENGTH[profile]
    if W >= rec:
        s = 9
    elif W >= slight:
        s = 6
    elif below is not None and W >= below:
        s = 3
    elif far is not None and W >= far:
        s = -10
    else:
        s = -20
    txt = f"Text length: {W} words." + ("" if s == 9 else f" Recommended minimum is {rec} words.")
    return result("textLength", s, txt, words=W, recommended=rec)


def a_links(p: Paper) -> list[dict]:
    internal, external = [], []
    for ln in p.links:
        href = ln["href"].strip()
        if not href or href.startswith("#") or re.match(r"^(mailto|tel|javascript|sms|data):", href, re.I):
            continue
        host = urlparse(href).hostname
        nofollow = "nofollow" in ln["rel"].split()
        if href.startswith("/") and not href.startswith("//") or not host or host == p.permalink_host or (
                p.permalink_host and host.endswith("." + p.permalink_host.removeprefix("www."))):
            internal.append(nofollow)
        else:
            external.append(nofollow)

    def score(lst, kind):
        rid = "internalLinks" if kind == "internal" else "externalLinks"
        if not lst:
            return result(rid, 3, f"No {kind} links. " + ("Link to related pages on your site." if kind == "internal" else "Link to a useful source."), count=0)
        if all(lst):
            return result(rid, 7, f"All {kind} links are nofollow.", count=len(lst))
        if any(lst):
            return result(rid, 8, f"{kind.capitalize()} links: {len(lst)} (some nofollow).", count=len(lst))
        return result(rid, 9, f"{kind.capitalize()} links: {len(lst)}. Good.", count=len(lst))

    return [score(external, "outbound"), score(internal, "internal")]


def a_kp_in_title(p: Paper, kp: dict | None) -> dict:
    if not kp or not p.title:
        return result("keyphraseInSEOTitle", 2, "No keyphrase or SEO title.")
    tt = tokens(p.title, p.lang)
    seq = kp["seq"] if kp["exact"] else kp["raw_tokens"]
    pos = None
    for i in range(len(tt) - len(seq) + 1):
        if tt[i:i + len(seq)] == seq or [fold(x) for x in tt[i:i + len(seq)]] == [fold(x) for x in seq]:
            pos = i
            break
    if pos is not None:
        if pos == 0 or all(x in p.lang["_fw"] for x in tt[:pos]):
            return result("keyphraseInSEOTitle", 9, "The exact keyphrase starts the SEO title. Good.")
        return result("keyphraseInSEOTitle", 6, "The exact keyphrase is in the SEO title but not at the start. Move it to the front.")
    if kp["exact"]:
        return result("keyphraseInSEOTitle", 2, "The exact (quoted) keyphrase is not in the SEO title.")
    if topic_percent(kp, tt) == 100:
        return result("keyphraseInSEOTitle", 6, "All keyphrase words are in the SEO title, but not as the exact phrase.")
    return result("keyphraseInSEOTitle", 2, "The SEO title does not contain the keyphrase. Add it, near the start.")


def a_title_width(p: Paper) -> dict:
    w = title_width_px(p.title or "")
    if w <= 1:
        return result("titleWidth", 1, "No SEO title. Write one.", width_px=w)
    if w <= 600:
        return result("titleWidth", 9, f"SEO title width {w:.0f}px (limit ~600px). Good.", width_px=w)
    return result("titleWidth", 3, f"SEO title is {w:.0f}px wide; over ~600px gets cut off in search results.", width_px=w)


def a_slug(p: Paper, kp: dict | None, cornerstone: bool) -> dict | None:
    if p.is_front:
        return None
    if not kp or not p.slug:
        return result("slugKeyword", 3, "No keyphrase or slug.")
    st = tokens(p.slug.replace("_", " ").replace("-", " "), load_lang("en"))
    kp_h = dict(kp)
    if not kp["exact"]:
        forms = []
        for f in kp["forms"]:
            ext = set(f)
            for x in f:
                ext |= set(x.replace("-", " ").split())
            forms.append(ext)
        kp_h["forms"] = forms
    else:
        kp_h = {**kp, "exact": False, "forms": [{x} for x in tokens(kp["phrase"].replace("-", " "), load_lang("en"))]}
    pct = topic_percent(kp_h, st)
    L = len(kp_h["forms"])
    good = pct == 100 if L <= 2 else pct > 50
    if good:
        return result("slugKeyword", 9, "Keyphrase in slug: good.")
    return result("slugKeyword", 3 if cornerstone else 6, "The slug does not (fully) contain the keyphrase. Change it before publishing.")


def a_function_words(kp: dict | None) -> dict | None:
    if kp and not kp["exact"] and kp["all_function"]:
        return result("functionWordsInKeyphrase", 0, "The keyphrase contains only function words. Pick a keyphrase with real content words.")
    return None


def a_single_h1(p: Paper) -> dict:
    n = sum(1 for b in p.blocks if b["type"] == "h" and b["level"] == 1 and b["text"])
    if n >= 2:
        return result("singleH1", 1, f"{n} H1 headings in the content. Use one H1 (the main title).", count=n)
    return result("singleH1", 8, "Single H1: good.", count=n)


def a_distribution(p: Paper, topics) -> dict:
    sents = []
    prev_li_open = False
    for s in p.sentence_list():
        if s["block"]["type"] == "li" and "schema-how-to-step" not in s["block"]["classes"]:
            if prev_li_open and sents:
                sents[-1] += " " + s["text"]
            else:
                sents.append(s["text"])
            prev_li_open = not re.search(r"[.!?…]$", s["text"])
        else:
            sents.append(s["text"])
            prev_li_open = False
    if not topics or not sents:
        return result("keyphraseDistribution", 1, "Add a keyphrase and text to check distribution.")
    hits = []
    for s in sents:
        toks = tokens(s, p.lang)
        ok = False
        for t in topics:
            need = 100 if (not p.lang["_fw"] or t["exact"] or len(t["forms"]) < 4) else 50
            if topic_percent(t, toks) >= need:
                ok = True
                break
        hits.append(ok)
    N = len(sents)
    if not any(hits):
        dist = 100.0
    elif N < 15:
        dist = 10.0
    else:
        idx = [-1] + [i for i, h in enumerate(hits) if h] + [N]
        dist = max(idx[i] - idx[i - 1] - 1 for i in range(1, len(idx))) / N * 100
    extra = {"distraction_pct": round(dist, 1), "sentences": N}
    if dist >= 100 or dist > 50:
        return result("keyphraseDistribution", 1, "Very uneven: large parts of the text don't mention the keyphrase or its synonyms.", **extra)
    if dist > 30:
        return result("keyphraseDistribution", 6, "Uneven: some parts of the text don't mention the keyphrase or its synonyms.", **extra)
    return result("keyphraseDistribution", 9, "Keyphrase distribution: good.", **extra)


def a_text_title(p: Paper) -> dict:
    if re.sub(r"\s+", " ", p.text_title or "").strip():
        return result("textTitle", 9, "The page has a title (H1). Good.")
    return result("textTitle", -10000, "The page has no title (H1). Add one.")


# product / video / location extras
def jsonld_nodes(p: Paper) -> list[dict]:
    out = []

    def walk(o):
        if isinstance(o, dict):
            out.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    for raw in p.jsonld:
        try:
            walk(json.loads(raw))
        except ValueError:
            continue
    return out


def _types(n: dict) -> list[str]:
    t = n.get("@type", [])
    return [t] if isinstance(t, str) else [x for x in t if isinstance(x, str)]


def a_product_extras(p: Paper, short_description: str | None) -> list[dict]:
    out = []
    prods = [n for n in jsonld_nodes(p) if any(t in ("Product", "ProductGroup") for t in _types(n))]
    sd = short_description
    if sd is None and prods:
        sd = prods[0].get("description") if isinstance(prods[0].get("description"), str) else None
    if sd is not None:
        n = len(words(re.sub(r"<[^>]+>", " ", sd)))
        if n == 0:
            s = 1
        elif n < 20 or n > 50:
            s = 5
        else:
            s = 9
        out.append(result("productDescription", s, f"Short description: {n} words (20-50 recommended).", words=n))
    imgs = p.images
    if not imgs:
        out.append(result("imageAltTags", 3, "No product images."))
    else:
        missing = sum(1 for i in imgs if not (i.get("alt") or "").strip())
        out.append(result("imageAltTags", 9 if missing == 0 else 3,
                          "All product images have alt text." if missing == 0 else f"{missing} of {len(imgs)} images have no alt text."))
    if prods:
        def has(n, keys):
            return any(str(n.get(k) or "").strip() for k in keys)
        variants = [v for pr in prods for v in (pr.get("hasVariant") or []) if isinstance(v, dict)]
        targets = variants or prods
        sku_ok = all(has(t, ["sku"]) for t in targets)
        gid = ["gtin", "gtin8", "gtin12", "gtin13", "gtin14", "isbn", "mpn"]
        id_ok = all(has(t, gid) for t in targets)
        out.append(result("productSKU", 9 if sku_ok else 6, "SKU present." if sku_ok else "SKU missing on the product or a variant."))
        out.append(result("productIdentifier", 9 if id_ok else 6,
                          "Product identifier (GTIN/MPN/ISBN) present." if id_ok else "No GTIN/MPN/ISBN on the product or a variant. Add one if it exists."))
    return out


def a_lists(p: Paper) -> dict:
    ok = any(b["type"] == "li" and b["text"] for b in p.blocks)
    return result("listsPresence", 9 if ok else 3, "The text has a list. Good." if ok else "Add a list (features, specs) to make the page scannable.")


def a_video_extras(p: Paper) -> list[dict]:
    vw = p.lang.get("video_words", ["video"])
    tt = tokens(p.title or "", p.lang)
    has = any(w in tt for w in vw)
    out = [result("videoTitle", 9 if has else 6, "The title says this is a video. Good." if has else "Consider adding the word 'video' to the title.")]
    W = p.word_count
    if W <= 150:
        out.append(result("videoBody", 6, f"Only {W} words around the video. Add a summary or transcript so search engines understand it."))
    elif W < 400:
        out.append(result("videoBody", 9, f"{W} words around the video: good length."))
    else:
        out.append(result("videoBody", 6, f"{W} words: make sure the video stays the main asset on the page."))
    return out


def a_location_extras(p: Paper, city: str | None, street: str | None, postal: str | None) -> list[dict]:
    out = []
    if not city:
        for n in jsonld_nodes(p):
            addr = n.get("address")
            if isinstance(addr, dict) and addr.get("addressLocality"):
                city = city or addr.get("addressLocality")
                street = street or addr.get("streetAddress")
                postal = postal or addr.get("postalCode")
                break
    if not city:
        return [result("localCity", 0, "City unknown: pass --city or add a PostalAddress to the page schema.")]
    c = fold(city).lower()
    in_title = c in fold(p.title or "").lower()
    if in_title:
        out.append(result("localTitle", 9, f"The title contains the city ({city}). Good."))
    else:
        heads = " ".join(b["text"] for b in p.blocks if b["type"] == "h" and b["level"] in (1, 2))
        if c in fold(heads).lower():
            out.append(result("localTitle", 9, f"An H1/H2 contains the city ({city})."))
        else:
            out.append(result("localTitle", 4, f"Neither the title nor H1/H2 contain the city ({city}). Add it."))
    if not p.is_front:
        cs = re.sub(r"\s+", "-", re.sub(r"['’]", "", c))
        ok = cs in (p.slug or "").lower()
        out.append(result("localSlug", 9 if ok else 4, "The URL contains the city." if ok else f"The URL does not contain the city ('{cs}')."))
    if street or postal:
        txt = fold(p.plain).lower()
        ok = all(fold(x).lower() in txt for x in (street, postal) if x)
        out.append(result("localAddress", 9 if ok else 4,
                          "The full address is visible on the page." if ok else "The address in the schema is not visible on the page. Show it in the content."))
    return out


# ---------------------------------------------------------------- assessments: readability
def r_subheading_distribution(p: Paper, cornerstone: bool) -> dict:
    rec, slight, far = (250, 250, 300) if cornerstone else (300, 300, 350)
    sections, cur, has_head = [], 0, False
    for b in p.blocks:
        if b["type"] == "h":
            sections.append(cur)
            cur = 0
            has_head = True
        else:
            cur += len(b["words"])
    sections.append(cur)
    T = p.word_count
    intro = sections[0]
    too_long = sum(1 for s in sections if s > rec)
    longest = max(sections) if sections else 0
    if T <= rec:
        return result("subheadingsTooLong", 9, "Text is short; no subheadings needed.")
    if not has_head:
        return result("subheadingsTooLong", 2, f"{T} words and no subheadings. Break the text up with H2/H3 headings.")
    if too_long < 2 and slight < intro <= far:
        return result("subheadingsTooLong", 6, f"The text before the first subheading is {intro} words. Add a subheading earlier.")
    if too_long < 2 and intro > far:
        return result("subheadingsTooLong", 3, f"The text before the first subheading is {intro} words. Add a subheading earlier.")
    if longest <= slight:
        return result("subheadingsTooLong", 9, "Subheading distribution: good.")
    if longest <= far:
        return result("subheadingsTooLong", 6, f"{too_long} section(s) exceed {rec} words. Add subheadings.", longest=longest)
    return result("subheadingsTooLong", 3, f"{too_long} section(s) exceed {rec} words (longest {longest}). Add subheadings.", longest=longest)


def r_paragraph(p: Paper, product: bool) -> tuple[dict, list[str]]:
    rec, mx = (70, 100) if product else (150, 200)
    paras = [(len(words(b["text"])), b["text"]) for b in p.blocks if b["type"] == "p" and b["text"]]
    paras = [x for x in paras if x[0]]
    if not paras:
        return result("textParagraphTooLong", 9, "No long paragraphs."), []
    longest = max(n for n, _ in paras)
    over = [t for n, t in paras if n > rec]
    if longest <= rec:
        return result("textParagraphTooLong", 9, "Paragraph length: good."), []
    s = 6 if longest <= mx else 3
    return result("textParagraphTooLong", s, f"{len(over)} paragraph(s) are longer than {rec} words (longest {longest}). Shorten them.", longest=longest), over


def r_sentence_length(p: Paper, profile: str) -> tuple[dict, list[str]]:
    lim = p.lang.get("sentence_length", 20)
    bands = {"post": (25, 30), "cornerstone": (20, 25), "product": (20, 25), "product_cornerstone": (15, 20)}.get(profile, (25, 30))
    sl = p.sentence_list()
    if not sl:
        return result("textSentenceLength", 9, "No sentences."), []
    long_ = [s["text"] for s in sl if len(words(s["text"])) > lim]
    pct = len(long_) / len(sl) * 100
    if pct <= bands[0]:
        return result("textSentenceLength", 9, f"Sentence length: {pct:.1f}% are over {lim} words. Good.", pct=round(pct, 1)), []
    s = 6 if pct <= bands[1] else 3
    return result("textSentenceLength", s, f"{pct:.1f}% of sentences have more than {lim} words; keep it under {bands[0]}%. Shorten some.", pct=round(pct, 1)), long_


def _has_transition(toks: list[str], lang: dict) -> bool:
    if any(t in lang["_tw_single"] for t in toks):
        return True
    joined = " " + " ".join(toks) + " "
    for mw in lang["_tw_multi"]:
        if " " + " ".join(mw) + " " in joined:
            return True
    for a, b in lang.get("two_part_transition_words", []):
        ia = joined.find(" " + a + " ")
        if ia >= 0 and joined.find(" " + b + " ", ia + len(a) + 1) >= 0:
            return True
    return False


def r_transitions(p: Paper) -> dict:
    sl = p.sentence_list()
    if p.word_count < 200:
        return result("textTransitionWords", 9, "Text is short; transition words are not scored yet.")
    if not sl:
        return result("textTransitionWords", 3, "No sentences.")
    n = sum(1 for s in sl if _has_transition(tokens(s["text"], p.lang), p.lang))
    pct = n / len(sl) * 100
    if pct < 20:
        s = 3
    elif pct < 30:
        s = 6
    else:
        s = 9
    return result("textTransitionWords", s, f"{pct:.1f}% of sentences contain a transition word" + ("" if s == 9 else "; aim for at least 30%."), pct=round(pct, 1))


def is_passive(sentence: str, lang: dict) -> bool:
    cfg = lang.get("passive") or {}
    toks = tokens(sentence, lang)
    if cfg.get("type") == "di_prefix":
        npv = set(cfg.get("non_passive", []))
        blocked = set(cfg.get("blocked_by_previous", []))
        for i, t in enumerate(toks):
            if len(t) >= cfg.get("min_length", 5) and t.startswith("di") and t not in npv and stem(t, lang) not in npv:
                if i and toks[i - 1] in blocked:
                    continue
                return True
        return False
    if cfg.get("type") == "periphrastic":
        aux = set(cfg["auxiliaries"])
        skip = set(cfg.get("skip_between", []))
        irr = set(cfg.get("irregular_participles", []))
        nonp = set(cfg.get("non_participles", []))
        adj = set(cfg.get("adjective_after", []))
        rx = re.compile(cfg.get("participle_regex", "^$"))
        for i, t in enumerate(toks):
            if t not in aux:
                continue
            j = i + 1
            while j < len(toks) and (toks[j] in skip or toks[j].endswith("ly")) and j - i <= 3:
                j += 1
            if j < len(toks):
                w = toks[j]
                if w in nonp or w in adj:
                    continue
                if w in irr or rx.match(w):
                    return True
        return False
    return False


def r_passive(p: Paper) -> dict | None:
    if not p.lang.get("passive"):
        return None
    sl = p.sentence_list()
    if not sl:
        return None
    n = sum(1 for s in sl if is_passive(s["text"], p.lang))
    pct = n / len(sl) * 100
    s = 9 if pct <= 10 else (6 if pct <= 15 else 3)
    return result("passiveVoice", s, f"{pct:.1f}% of sentences use passive voice" + ("." if s == 9 else "; keep it at or under 10%."), pct=round(pct, 1))


def r_sentence_beginnings(p: Paper) -> dict:
    fwe = set(p.lang.get("first_word_exceptions", []))
    swe = set(p.lang.get("second_word_exceptions", []))
    begs = []
    for s in p.sentence_list(exclude_lists_tables=True):
        t = tokens(s["text"], p.lang)
        if not t:
            continue
        b = t[0]
        if b in fwe and len(t) > 1:
            b += " " + t[1]
            if t[1] in swe and len(t) > 2:
                b += " " + t[2]
        begs.append(b)
    worst, run, prev, which = 0, 0, None, ""
    for b in begs:
        run = run + 1 if b == prev else 1
        prev = b
        if run > worst:
            worst, which = run, b
    if worst > 2:
        return result("sentenceBeginnings", 3, f"{worst} consecutive sentences start with '{which}'. Mix it up.", run=worst, word=which)
    return result("sentenceBeginnings", 9, "No repetitive sentence beginnings. Good.")


def r_text_presence(p: Paper) -> dict | None:
    if len(p.plain.strip()) < 50:
        return result("textPresence", 3, "Not enough content to analyse. Add some text.")
    return None


def r_word_complexity(p: Paper, freq: set | None, kp: dict | None, cornerstone: bool) -> dict | None:
    if not freq or p.lang["code"] != "en":
        return None
    kpf = set().union(*kp["forms"]) if kp and not kp["exact"] else set()
    all_words = [w for b in p.blocks for w in b["words"]]
    if not all_words:
        return None
    complex_ = 0
    for w in all_words:
        lw = w.lower()
        if lw in kpf or lw in p.lang["_fw"] or len(w) <= 7 or w[0].isupper():
            continue
        sing = re.sub(r"(ies)$", "y", lw)
        sing = re.sub(r"(es|s)$", "", sing) if sing == lw else sing
        if lw in freq or sing in freq:
            continue
        complex_ += 1
    pct = round(complex_ / len(all_words) * 100, 2)
    if pct < 10:
        return result("wordComplexity", 9, f"Word complexity: {pct}% complex words. Good.", pct=pct)
    return result("wordComplexity", 3 if cornerstone else 6, f"{pct}% of words are complex. Use simpler words where you can.", pct=pct)


def r_alignment(p: Paper) -> dict | None:
    n = sum(1 for b in p.blocks if b["type"] in ("p", "h") and "has-text-align-center" in b["classes"] and len(b["text"]) > 50)
    if n:
        return result("textAlignment", 2, f"{n} long centre-aligned block(s). Left-align long text for readability.")
    return None


# ---------------------------------------------------------------- aggregation
def seo_overall(results: list[dict]) -> int | None:
    scored = [r["score"] for r in results if r["score"] is not None]
    if not scored:
        return None
    return round(sum(scored) * 100 / (len(scored) * 9))


def seo_rank(score) -> str:
    if score is None:
        return "n/a"
    if score <= 0:
        return "bad"
    if score <= 40:
        return "bad"
    if score <= 70:
        return "ok"
    return "good"


def readability_overall(results: list[dict]) -> int:
    penalty = 0
    valid = [r for r in results if r["score"] is not None and r["score"] != 0]
    if len(valid) <= 1:
        return 30
    for r in valid:
        if r["rating"] == "bad":
            penalty += 3
        elif r["rating"] == "ok":
            penalty += 2
    if penalty > 6:
        return 30
    if penalty > 4:
        return 60
    return 90


# ---------------------------------------------------------------- orchestration
def analyze(paper: Paper, keyphrase: str = "", synonyms: str = "", related: list[str] | None = None, mode: str = "post",
            cornerstone: bool = False, use_forms: bool = True, freq: set | None = None, short_description: str | None = None,
            city: str | None = None, street: str | None = None, postal: str | None = None) -> dict:
    p = paper
    product = mode == "product"
    taxonomy = mode == "taxonomy"
    if taxonomy:
        profile = "taxonomy"
    elif product:
        profile = "product_cornerstone" if cornerstone else "product"
    else:
        profile = "cornerstone" if cornerstone else "post"
    kp = make_topic(keyphrase, p.lang, p.all_tokens, use_forms) if keyphrase else None
    syns = [t for t in (make_topic(s, p.lang, p.all_tokens, use_forms) for s in (synonyms or "").split(",")) if t]
    topics = ([kp] + syns) if kp else []

    seo: list[dict] = []
    seo.append(a_introduction(p, topics))
    seo.append(a_kp_length(kp, p.lang, product))
    seo.append(a_density(p, kp, use_forms))
    seo.append(a_meta_kw(p, topics))
    seo.append(a_meta_len(p, cornerstone))
    if not taxonomy:
        seo.append(a_subheadings_kw(p, topics, cornerstone))
        seo.append(a_competing_links(p, topics))
        seo.append(a_images(p, product))
        seo.extend(a_alt_family(p, topics))
    seo.append(a_text_length(p, profile))
    if not taxonomy and not product:
        seo.extend(a_links(p))
    seo.append(a_kp_in_title(p, kp))
    seo.append(a_title_width(p))
    r = a_slug(p, kp, cornerstone)
    if r:
        seo.append(r)
    r = a_function_words(kp)
    if r:
        seo.append(r)
    seo.append(a_single_h1(p))
    if not taxonomy:
        seo.append(a_distribution(p, topics))
        seo.append(a_text_title(p))
    if product:
        seo.extend(a_product_extras(p, short_description))
    if mode == "video":
        seo.extend(a_video_extras(p))
    if mode == "location":
        seo.extend(a_location_extras(p, city, street, postal))

    read: list[dict] = []
    long_paras, long_sents = [], []
    read.append(r_subheading_distribution(p, cornerstone))
    rp, long_paras = r_paragraph(p, product)
    read.append(rp)
    rs, long_sents = r_sentence_length(p, profile if profile != "taxonomy" else "post")
    read.append(rs)
    read.append(r_transitions(p))
    for fn in (r_passive, r_text_presence, r_alignment):
        x = fn(p)
        if x:
            read.append(x)
    if not product:
        read.append(r_sentence_beginnings(p))
    wc = r_word_complexity(p, freq, kp, cornerstone)
    if wc:
        read.append(wc)
    if product:
        read.append(a_lists(p))

    rel_out = []
    for rk in (related or [])[:4]:
        rt = make_topic(rk, p.lang, p.all_tokens, use_forms)
        if not rt:
            continue
        rres = [a_introduction(p, [rt]), a_kp_length(rt, p.lang, product), a_density(p, rt, use_forms), a_meta_kw(p, [rt]),
                a_competing_links(p, [rt])]
        fw = a_function_words(rt)
        if fw:
            rres.append(fw)
        rres.extend(x for x in a_alt_family(p, [rt]) if x["id"] == "keyphraseStuffingInAltText")
        sc = seo_overall(rres)
        rel_out.append({"keyphrase": rk, "score": sc, "rank": seo_rank(sc), "results": rres})

    overall = seo_overall(seo) if kp else None
    readability = readability_overall(read)

    # insights
    attrs = tokens(" ".join([keyphrase or "", synonyms or "", p.title or "", p.description or ""]
                            + [b["text"] for b in p.blocks if b["type"] == "h" and b["level"] in (2, 3)]), p.lang)
    body_toks = [t for b in p.blocks if b["type"] != "h" for t in b["tokens"]]
    insights = {
        "words": p.word_count,
        "reading_time_min": max(1, round(p.word_count / 238)) if p.word_count else 0,
        "prominent_words": prominent_words(body_toks, p.lang, None, 5, 20),
        "title_width_px": title_width_px(p.title or ""),
    }
    if p.lang.get("flesch"):
        sl = p.sentence_list()
        ws = [w for b in p.blocks for w in b["words"] if not re.fullmatch(r"[\d.,]+", w)]
        if sl and len(ws) > 10:
            sy = sum(syllables(w) for w in ws)
            fl = 206.835 - 1.015 * (len(ws) / len(sl)) - 84.6 * (sy / len(ws))
            insights["flesch_reading_ease"] = round(min(100, max(0, fl)), 1)
    if p.lang.get("formality"):
        insights["text_formality"] = text_formality([s["text"] for s in p.sentence_list()])
    if attrs:
        insights["linking_words"] = prominent_words(body_toks, p.lang, attrs, 4 if use_forms else 2, 20) if p.word_count >= 100 else []

    # AI-fix candidates (same triggers Yoast uses for "Optimize with AI"), budget ~2000 tokens (chars/4)
    cand = []
    by_id = {x["id"]: x for x in seo + read}

    def add_c(cid, blocks_):
        txt = [b for b in blocks_ if b]
        est = round(sum(len(b) for b in txt) / 4)
        cand.append({"check": cid, "blocks": [b[:400] for b in txt[:10]], "token_estimate": est, "within_budget": 0 < est <= 2000})
    if kp:
        if by_id.get("introductionKeyword", {}).get("score", 9) < 9:
            first = next((b["text"] for b in p.blocks if b["type"] == "p"), "")
            add_c("introductionKeyword", [first])
        if by_id.get("keyphraseDensity", {}).get("score") == 4:
            add_c("keyphraseDensity", [p.plain])
        if by_id.get("keyphraseDistribution", {}).get("score", 9) < 9:
            add_c("keyphraseDistribution", [p.plain])
        if by_id.get("subheadingsKeyword", {}).get("score", 9) < 9:
            add_c("subheadingsKeyword", [b["text"] for b in p.blocks if b["type"] == "h" and b["level"] in (2, 3)])
    if by_id.get("textSentenceLength", {}).get("score", 9) < 9:
        add_c("textSentenceLength", long_sents)
    if long_paras:
        add_c("textParagraphTooLong", long_paras)

    return {
        "url": p.url, "lang": p.lang["code"], "mode": mode, "cornerstone": cornerstone, "keyphrase": keyphrase or None,
        "synonyms": [s.strip() for s in (synonyms or "").split(",") if s.strip()],
        "title": p.title, "description": p.description, "slug": p.slug,
        "seo": {"score": overall, "rank": seo_rank(overall) if kp else "n/a (no focus keyphrase)", "results": seo},
        "readability": {"score": readability, "rank": {90: "good", 60: "ok", 30: "bad"}[readability], "results": read},
        "related_keyphrases": rel_out,
        "insights": insights,
        "ai_fix_candidates": cand,
        "notes": ([] if p.lang["code"] != "ms" else ["Malay pack: Yoast has no Malay support; lists are super-seo's own."])
                 + ([] if freq or p.lang["code"] != "en" else ["Word complexity skipped: pass --frequency-list to enable."]),
    }


LIGHT = {"good": "🟢", "ok": "🟠", "bad": "🔴", "feedback": "⚪", "n/a": "⚪"}


def render(res: dict) -> str:
    out = [f"# Content analysis — {res['url'] or res['title']}",
           f"lang `{res['lang']}` · mode `{res['mode']}`{' · cornerstone' if res['cornerstone'] else ''} · keyphrase: **{res['keyphrase'] or '—'}**", "",
           f"**SEO score:** {res['seo']['score'] if res['seo']['score'] is not None else 'n/a'} ({res['seo']['rank']})  ",
           f"**Readability:** {res['readability']['score']} ({res['readability']['rank']})", ""]
    for name, key in (("SEO", "seo"), ("Readability", "readability")):
        out.append(f"## {name}")
        for r in sorted(res[key]["results"], key=lambda r: (r["score"] if r["score"] is not None else 99)):
            out.append(f"- {LIGHT.get(r['rating'], '⚪')} `{r['id']}` ({r['score']}): {r['text']}")
        out.append("")
    for rk in res["related_keyphrases"]:
        out.append(f"## Related keyphrase: {rk['keyphrase']} — {rk['score']} ({rk['rank']})")
        for r in rk["results"]:
            out.append(f"- {LIGHT.get(r['rating'], '⚪')} `{r['id']}` ({r['score']}): {r['text']}")
        out.append("")
    ins = res["insights"]
    out.append("## Insights")
    out.append(f"- {ins['words']} words · ~{ins['reading_time_min']} min read · title {ins['title_width_px']:.0f}px")
    if "flesch_reading_ease" in ins:
        out.append(f"- Flesch reading ease: {ins['flesch_reading_ease']}")
    if ins.get("text_formality"):
        out.append(f"- Text formality: {ins['text_formality']}")
    if ins["prominent_words"]:
        out.append("- Prominent words: " + ", ".join(f"{w['word']} ({w['occurrences']})" for w in ins["prominent_words"][:12]))
    if res["ai_fix_candidates"]:
        out.append("\n## Rewrite candidates")
        for c in res["ai_fix_candidates"]:
            out.append(f"- `{c['check']}`: {len(c['blocks'])} block(s), ~{c['token_estimate']} tokens")
    for n in res["notes"]:
        out.append(f"\n> {n}")
    return "\n".join(out)


def load_source(src: str, allow_private: bool = False) -> tuple[str, str, dict]:
    """Return (html, url, front_matter)."""
    if re.match(r"https?://", src):
        from crawl_audit import fetch, UA_DEFAULT, set_network_mode
        set_network_mode(urlparse(src).hostname, allow_private)
        r = fetch(src, UA_DEFAULT)
        if r["status"] != 200:
            raise SystemExit(f"fetch failed: {r['status']} {r.get('error') or ''}")
        body = r["body"]
        return (body.decode("utf-8", "replace") if isinstance(body, bytes) else body), r.get("final_url") or src, {}
    raw = Path(src).read_text(encoding="utf-8", errors="replace")
    if src.lower().endswith((".html", ".htm")):
        return raw, "", {}
    fm, body = parse_front_matter(raw)
    html = md_to_html(body)
    if fm.get("title") and not re.search(r"^#\s", body, re.M):
        html = html.replace("<article>", f"<article><h1>{fm['title']}</h1>", 1)
    return html, "", fm


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="URL or local .html/.md/.mdx file")
    ap.add_argument("--keyphrase", "-k", default=None, help='focus keyphrase; wrap in double quotes for exact match')
    ap.add_argument("--synonyms", default=None, help="comma-separated synonyms")
    ap.add_argument("--related", default=None, help="up to 4 related keyphrases, comma-separated (scored separately)")
    ap.add_argument("--mode", choices=["post", "product", "taxonomy", "video", "location"], default="post")
    ap.add_argument("--cornerstone", action="store_true", help="stricter cornerstone thresholds")
    ap.add_argument("--lang", default=None, help="en | ms | id (default: <html lang> or front matter)")
    ap.add_argument("--title", default=None, help="SEO title override")
    ap.add_argument("--description", default=None, help="meta description override")
    ap.add_argument("--slug", default=None, help="slug override")
    ap.add_argument("--date", default=None, help="date shown in the search snippet (adds to meta description length)")
    ap.add_argument("--no-forms", action="store_true", help="exact word forms only (Yoast Free behaviour)")
    ap.add_argument("--frequency-list", default=None, help="file with one common word per line (enables word complexity, en)")
    ap.add_argument("--short-description", default=None, help="product short description (product mode)")
    ap.add_argument("--city", default=None)
    ap.add_argument("--street", default=None)
    ap.add_argument("--postal-code", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-private", action="store_true", help="allow private/internal addresses for a non-localhost URL")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    html, url, fm = load_source(a.source, a.allow_private)
    ov = {"title": a.title or fm.get("seo_title") or fm.get("title"), "description": a.description if a.description is not None else fm.get("description"),
          "slug": a.slug if a.slug is not None else fm.get("slug"), "lang": a.lang or fm.get("lang"), "date": a.date,
          "post_title": fm.get("title")}
    if not url and ov["slug"] is None and not a.source.lower().endswith((".html", ".htm")):
        ov["slug"] = Path(a.source).stem
    paper = Paper(html, ov["lang"], url, {k: v for k, v in ov.items() if v is not None})
    freq = None
    if a.frequency_list:
        freq = {x.strip().lower() for x in Path(a.frequency_list).read_text(encoding="utf-8").splitlines() if x.strip()}
    res = analyze(paper, a.keyphrase or fm.get("keyphrase") or fm.get("focus_keyphrase") or "", a.synonyms or fm.get("synonyms") or "",
                  [x.strip() for x in (a.related or "").split(",") if x.strip()], a.mode,
                  a.cornerstone or str(fm.get("cornerstone", "")).lower() in ("true", "yes", "1"), not a.no_forms, freq,
                  a.short_description, a.city, a.street, a.postal_code)
    print(json.dumps(res, indent=2, ensure_ascii=False) if a.json else render(res))


if __name__ == "__main__":
    main()
