#!/usr/bin/env python3
"""Guide writing-standard linter and rewrite safety net.

Usage:
  python3 scripts/guide_lint.py style    guide/*.html          # style metrics per page + totals
  python3 scripts/guide_lint.py snapshot out.json guide/*.html  # record numbers, links, block structure
  python3 scripts/guide_lint.py compare  snap.json guide/*.html # check a rewrite lost nothing

The standard itself lives in guide/CLAUDE.md ("Writing standard").
"""
import html
import json
import re
import sys
from collections import Counter
from html.parser import HTMLParser

# Text inside these tags is prose we lint. Tables, code and nav are excluded.
PROSE_TAGS = {"p", "li", "dd", "dt", "figcaption", "blockquote"}
PROSE_CLASSES = {"def", "d"}   # glossary definitions, index card blurbs
SKIP_TAGS = {"table", "nav", "script", "style", "head", "header", "footer"}
BLOCK_CLASSES = ["eyebrow", "summary", "example", "mythfact", "formula", "actions",
                 "modelit", "references", "pager", "disclaimer", "ages", "terms",
                 "glossary-list", "chapter-list", "part"]

BANNED_WORDS = [
    # humanize-ai-writing surface tells
    "delve", "tapestry", "testament", "realm", "landscape", "navigate", "navigating",
    "underscore", "underscores", "pivotal", "crucial", "vital", "vibrant", "bustling",
    "meticulous", "meticulously", "nestled", "boasts", "seamless", "seamlessly",
    "robust", "leverage", "leverages", "utilize", "utilizes", "foster", "fosters",
    "intricate", "multifaceted", "resonate", "resonates", "beacon", "cornerstone",
    "treasure trove", "moreover", "furthermore", "additionally", "ultimately",
    "game-changer", "unlock", "unlocks", "supercharge", "empower", "empowers",
    # STE: use the simple word
    "in order to", "prior to", "in the event that", "facilitate", "commence",
    "approximately", "subsequently", "numerous", "a number of", "at this point in time",
]
BANNED_PHRASES = [
    r"not (just|only|merely) [^.]{1,60}?,? but\b", r"it'?s not about\b",
    r"it is important to note", r"it'?s (important|worth) (to note|noting|mentioning)",
    r"\bin today'?s\b", r"\bat the end of the day\b", r"\bin conclusion\b",
    r"\bwhether you'?re\b", r"\bthe (good|bad) news is\b", r"\bhere'?s the (thing|kicker)\b",
]
CONTRACTION = re.compile(r"\b(\w+n't|\w+'re|\w+'ve|\w+'ll|I'm|\w+'d|it's|that's|there's|here's|what's|who's|let's|you're)\b", re.I)
PASSIVE = re.compile(r"\b(is|are|was|were|be|been|being)\s+(\w+ly\s+)?(\w+ed|paid|taxed|held|made|set|kept|given|taken|withheld|known|seen|shown|built|sold|spent|told|done|written|drawn|lost|found)\b", re.I)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []          # (tag, classes)
        self.prose_flags = []
        self.skip = 0
        self.prose_depth = 0
        self.buf = []
        self.paras = []          # prose blocks (one per p/li)
        self.alltext = []        # every text node outside head/script (for numbers)
        self.hrefs = []
        self.blocks = []
        self.counts = Counter()
        self.in_head = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag in ("br", "img", "meta", "link", "hr", "input", "wbr"):
            return
        self.stack.append((tag, cls))
        if tag in ("head", "script", "style"):
            self.in_head += 1
        if tag in SKIP_TAGS:
            self.skip += 1
        if tag == "a" and a.get("href"):
            self.hrefs.append(a["href"])
        for c in cls:
            if c in BLOCK_CLASSES:
                self.blocks.append(c)
        if tag in ("table", "tr"):
            self.counts[tag] += 1
        if tag in ("td", "th") and "n" in cls:
            self.counts["num-cell"] += 1
        is_prose = tag in PROSE_TAGS or bool(PROSE_CLASSES & set(cls))
        self.prose_flags.append(is_prose)
        if is_prose and not self.skip:
            if self.prose_depth == 0:
                self.buf = []
            self.prose_depth += 1

    def handle_endtag(self, tag):
        # pop to matching tag (tolerant of unclosed tags)
        was_prose = False
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                was_prose = self.prose_flags[i]
                del self.stack[i:]
                del self.prose_flags[i:]
                break
        if tag in ("head", "script", "style"):
            self.in_head = max(0, self.in_head - 1)
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        if was_prose and self.prose_depth:
            self.prose_depth -= 1
            if self.prose_depth == 0:
                t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
                if t:
                    self.paras.append(t)

    def handle_data(self, data):
        if not self.in_head:
            self.alltext.append(data)
        if self.prose_depth and not self.skip:
            self.buf.append(data)


def parse(path):
    p = Page()
    with open(path, encoding="utf-8") as f:
        src = f.read()
    m = re.search(r"<main\b.*?</main>", src, re.S)
    p.feed(m.group(0) if m else src)
    return p


ABBR = re.compile(r"\b(e\.g|i\.e|vs|etc|Rev|Proc|No|Ch|App|St|Dr|Mr|Mrs|Ms|Jr|Inc|U\.S|approx|cf|mo|yr|ca)\.$", re.I)


def sentences(text):
    parts = re.split(r"(?<=[.!?])[\"”’)]?\s+(?=[A-Z0-9$“\"(])", text)
    out, cur = [], ""
    for part in parts:
        cur = (cur + " " + part).strip() if cur else part
        if ABBR.search(cur):
            continue
        out.append(cur)
        cur = ""
    if cur:
        out.append(cur)
    return [s for s in out if re.search(r"[A-Za-z]", s)]


def words(s):
    return re.findall(r"[A-Za-z0-9$%][\w$%,.'’/-]*", s)


def style(paths):
    tot = Counter()
    rows = []
    for path in paths:
        p = parse(path)
        c = Counter()
        lens = []
        long_examples = []
        for para in p.paras:
            c["emdash"] += para.count("—")
            low = para.lower()
            for w in BANNED_WORDS:
                c["banned"] += len(re.findall(r"\b" + re.escape(w) + r"\b", low))
            for ph in BANNED_PHRASES:
                c["banned"] += len(re.findall(ph, low))
            c["contractions"] += len(CONTRACTION.findall(para.replace("’", "'")))
            for s in sentences(para):
                n = len(words(s))
                lens.append(n)
                c["passive"] += 1 if PASSIVE.search(s) else 0
                if n > 25:
                    c["over25"] += 1
                    if len(long_examples) < 3:
                        long_examples.append(f"({n}) {s[:140]}")
                if n > 35:
                    c["over35"] += 1
        c["sentences"] = len(lens)
        c["words"] = sum(lens)
        tot.update(c)
        avg = (sum(lens) / len(lens)) if lens else 0
        rows.append((path, c, avg, long_examples))
    print(f"{'file':42} {'sent':>5} {'avg':>5} {'>25':>5} {'>35':>4} {'pass%':>5} {'—':>4} {'cont':>4} {'ban':>4}")
    for path, c, avg, ex in rows:
        ps = 100 * c["passive"] / c["sentences"] if c["sentences"] else 0
        print(f"{path.split('/')[-1][:42]:42} {c['sentences']:5} {avg:5.1f} {c['over25']:5} {c['over35']:4} {ps:5.0f} {c['emdash']:4} {c['contractions']:4} {c['banned']:4}")
        if "-v" in sys.argv:
            for e in ex:
                print("      ", e)
    avg = tot["words"] / tot["sentences"] if tot["sentences"] else 0
    ps = 100 * tot["passive"] / tot["sentences"] if tot["sentences"] else 0
    print(f"{'TOTAL':42} {tot['sentences']:5} {avg:5.1f} {tot['over25']:5} {tot['over35']:4} {ps:5.0f} {tot['emdash']:4} {tot['contractions']:4} {tot['banned']:4}")


NUM = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?")


def numbers(p):
    text = html.unescape(" ".join(p.alltext))
    out = Counter()
    for m in NUM.findall(text):
        m = m.rstrip(",.")
        if not m or m in {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9"}:
            continue  # single digits are too often spelled out or reworded
        out[m] += 1
    return out


def snapshot(out, paths):
    data = {}
    for path in paths:
        p = parse(path)
        data[path.split("/")[-1]] = {
            "numbers": numbers(p),
            "hrefs": sorted(set(p.hrefs)),
            "blocks": p.blocks,
            "counts": dict(p.counts),
        }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=0)
    print(f"snapshot of {len(paths)} files -> {out}")


def compare(snap, paths):
    with open(snap, encoding="utf-8") as f:
        data = json.load(f)
    bad = 0
    for path in paths:
        name = path.split("/")[-1]
        if name not in data:
            print(f"{name}: not in snapshot")
            continue
        old = data[name]
        p = parse(path)
        issues = []
        missing = Counter(old["numbers"]) - numbers(p)
        if missing:
            issues.append("numbers lost: " + ", ".join(f"{k}×{v}" if v > 1 else k for k, v in sorted(missing.items())))
        oh, nh = set(old["hrefs"]), set(p.hrefs)
        if oh - nh:
            issues.append("links lost: " + ", ".join(sorted(oh - nh)))
        if nh - oh:
            issues.append("links added: " + ", ".join(sorted(nh - oh)))
        if old["blocks"] != p.blocks:
            issues.append(f"block order changed: {old['blocks']} -> {p.blocks}")
        for k, v in old["counts"].items():
            if p.counts.get(k, 0) != v:
                issues.append(f"{k}: {v} -> {p.counts.get(k, 0)}")
        if issues:
            bad += 1
            print(f"{name}:")
            for i in issues:
                print("   ", i)
    print(f"compare: {len(paths)} files, {bad} with differences")


if __name__ == "__main__":
    cmd = sys.argv[1]
    args = [a for a in sys.argv[2:] if a != "-v"]
    if cmd == "style":
        style(args)
    elif cmd == "snapshot":
        snapshot(args[0], args[1:])
    elif cmd == "compare":
        compare(args[0], args[1:])
    else:
        sys.exit(__doc__)
