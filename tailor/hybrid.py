"""Zero-cost tailoring engine: rules + local embeddings + your own bullet bank.

No external API is called. Every change is one of:
  variant       - picked one of YOUR "% ALT:" wordings for a bullet (bullet bank)
  wording       - switched a term to the JD's spelling / expanded an abbreviation
  skills-order  - moved skills the JD mentions to the front of that skills line
  bullet-order  - put a project's most JD-relevant bullets first
  hide          - commented out a project's least relevant bullet (optional)
Nothing outside those spots is modified, so the template stays identical.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .ats import _has, coverage, extract_keywords
from .embed import backend, similarity_matrix
from .latex_parser import Segment, extract_segments, line_block, to_plain

RULES_PATH = Path(__file__).parent / "data" / "synonyms.json"


@dataclass
class Change:
    key: str            # "text:s3" | "order:g1" | "hide:s4"  (used for accept/reject)
    kind: str
    where: str
    before: str
    after: str
    why: str


@dataclass
class HybridResult:
    tex: str
    segments: list[Segment]
    groups: dict[str, list[str]]
    new_order: dict[str, list[str]]
    scores: dict[str, float]
    changes: list[Change]
    keywords: list[str]
    before: dict
    after: dict = field(default_factory=dict)
    backend: str = ""

    def build(self, accepted: set[str] | None = None) -> str:
        return build(self, accepted)


# ---------------- text helpers ----------------

def _protected(text: str) -> list[tuple[int, int]]:
    """Regions rules must never edit: command names, \\href URLs, math."""
    spans = [m.span() for m in re.finditer(r"\\[a-zA-Z]+\*?", text)]
    spans += [m.span() for m in re.finditer(r"\\href\s*\{[^}]*\}", text)]
    spans += [m.span() for m in re.finditer(r"\$[^$]*\$", text)]
    return spans


def _term_re(term: str) -> re.Pattern:
    flags = 0 if len(term) <= 3 else re.IGNORECASE
    return re.compile(r"(?<![\w.+#/-])" + re.escape(term) + r"(?![\w+#]|\.\w)", flags)


def _sub_safe(pattern: re.Pattern, repl: str, text: str, count: int = 0) -> tuple[str, int]:
    prot = _protected(text)
    n = 0

    def f(m):
        nonlocal n
        if any(a < m.end() and m.start() < b for a, b in prot) or (count and n >= count):
            return m.group(0)
        n += 1
        return repl
    return pattern.sub(f, text), n


def _split_items(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        depth += ch == "{"
        depth -= ch == "}"
        if ch == "," and depth == 0:
            out.append(cur.strip()); cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def load_rules(path: Path = RULES_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def apply_rules(text: str, jd: str, resume_plain: str, rules: dict, expanded: set[str]):
    """Return (new_text, reasons)."""
    reasons = []
    for group in rules.get("same", []):
        jd_form = next((t for t in sorted(group, key=len, reverse=True) if _term_re(t).search(jd)), None)
        if not jd_form:
            continue
        for t in group:
            if t.lower() == jd_form.lower():
                continue
            target = jd_form
            lower_group = {g.lower() for g in group}
            if (jd_form.endswith("s") and not t.endswith("s")
                    and jd_form[:-1].lower() in lower_group):
                target = jd_form[:-1]          # keep singular: "REST API" -> "RESTful API"
            if t.lower() == target.lower():
                continue
            text, n = _sub_safe(_term_re(t), target, text)
            if n:
                reasons.append(f"“{t}” → “{target}” (JD's spelling)")
    for abbr, full in rules.get("expand", {}).items():
        if abbr in expanded or not re.search(re.escape(full), jd, re.I):
            continue
        if re.search(re.escape(full), resume_plain, re.I):
            continue
        text, n = _sub_safe(_term_re(abbr), f"{full} ({abbr})", text, count=1)
        if n:
            expanded.add(abbr)
            reasons.append(f"expanded {abbr} → {full} ({abbr}) - JD uses the full term")
    return text, reasons


def _jd_chunks(jd: str) -> list[str]:
    parts = re.split(r"[\n\r]+|(?<=[.;!?])\s+|\s+[•\-\*]\s+", jd)
    chunks = [p.strip(" •-*\t") for p in parts if len(p.strip()) >= 25]
    return chunks or [jd]


def score_texts(texts: list[str], jd: str, keywords: list[str]) -> list[float]:
    chunks = _jd_chunks(jd)
    plains = [to_plain(t) for t in texts]
    sims = similarity_matrix(plains, chunks + [jd])
    out = []
    for p, row in zip(plains, sims):
        sem = 0.7 * max(row[:-1]) + 0.3 * row[-1]
        hits = sum(_has(k, p.lower()) for k in keywords)
        out.append(round(sem + 0.04 * hits, 4))
    return out


# ---------------- planning ----------------

def plan(tex: str, jd: str, reorder_bullets: bool = True, reorder_skills: bool = True,
         hide_weak: bool = False, use_variants: bool = True, use_wording: bool = True,
         max_growth: float = 1.2, rules: dict | None = None) -> HybridResult:
    rules = rules or load_rules()
    segs = extract_segments(tex)
    if not segs:
        raise ValueError("Couldn't find any \\resumeItem / \\item bullets or skill lines to tailor.")
    body = tex[tex.find("\\begin{document}"):]
    resume_plain = to_plain(body)
    keywords = extract_keywords(jd)
    jd_lower = jd.lower()
    changes: list[Change] = []
    expanded: set[str] = set()

    def where(s: Segment) -> str:
        return " › ".join(x for x in [s.section, s.context[:50], s.label] if x)

    # 1) bullet bank: pick the best of your own wordings
    for s in segs:
        new, why = s.text, []
        if use_variants and s.kind == "bullet" and s.variants:
            cands = [s.text] + s.variants
            # score each wording as it would read after the wording rules
            normed = [apply_rules(c, jd, resume_plain, rules, set())[0] if use_wording else c
                      for c in cands]
            sc = score_texts(normed, jd, keywords)
            best = max(range(len(cands)), key=lambda i: sc[i])
            if best and sc[best] > sc[0] + 0.01:
                new = cands[best]
                why.append(f"picked your variant #{best} (fit {sc[best]:.2f} vs {sc[0]:.2f})")
                if len(to_plain(new)) > len(to_plain(s.text)) * 1.15:
                    why.append("⚠ variant is longer than the original - check page count")

        # 2) skills: JD-mentioned items first (original order otherwise)
        if reorder_skills and s.kind == "skills":
            items = _split_items(new)
            def in_jd(item: str) -> bool:
                p = to_plain(item).lower()
                return bool(p) and (_has(p, jd_lower) or any(_has(k, p) for k in keywords))
            hits = [i for i in items if in_jd(i)]
            reordered = hits + [i for i in items if i not in hits]
            if reordered != items:
                new = ", ".join(reordered)
                why.append("moved JD skills first: " + ", ".join(to_plain(h) for h in hits))

        # 3) wording rules
        if use_wording:
            worded, reasons = apply_rules(new, jd, resume_plain, rules, expanded)
            if reasons and len(to_plain(worded)) <= len(to_plain(s.text)) * max_growth + 8:
                new = worded
                why += reasons

        if new != s.text:
            s.new_text = new
            changes.append(Change(f"text:{s.id}", "variant" if s.variants and "variant" in why[0]
                                  else ("skills-order" if s.kind == "skills" else "wording"),
                                  where(s), s.text, new, "; ".join(why)))

    # 4) score bullets & group them by project
    bullets = [s for s in segs if s.kind == "bullet"]
    scores = dict(zip([b.id for b in bullets],
                      score_texts([b.new_text or b.text for b in bullets], jd, keywords)))
    groups: dict[str, list[str]] = {}
    prev = None
    for b in bullets:
        key = (b.section, b.context)
        if key != prev:
            groups[f"g{len(groups)}"] = []
            prev = key
        groups[f"g{len(groups) - 1}"].append(b.id)
    by_id = {s.id: s for s in segs}
    new_order: dict[str, list[str]] = {}

    for gid, ids in groups.items():
        if len(ids) < 2 or not _reorderable(tex, [by_id[i] for i in ids]):
            continue
        if reorder_bullets:
            order = sorted(ids, key=lambda i: -scores[i])
            # only move a bullet if it beats the one above by a real margin
            if order != ids and scores[order[0]] > scores[ids[0]] + 0.03:
                new_order[gid] = order
                first = by_id[order[0]]
                changes.append(Change(f"order:{gid}", "bullet-order", where(first),
                                      "\n".join(to_plain(by_id[i].text)[:70] for i in ids),
                                      "\n".join(to_plain(by_id[i].text)[:70] for i in order),
                                      "most JD-relevant bullet first"))
        if hide_weak and len(ids) >= 3:
            low = min(ids, key=lambda i: scores[i])
            p = to_plain(by_id[low].new_text or by_id[low].text).lower()
            has_metric = bool(re.search(r"\d", p))          # never hide a bullet with numbers
            if (not has_metric and scores[low] < 0.6 * max(scores[i] for i in ids)
                    and not any(_has(k, p) for k in keywords)):
                changes.append(Change(f"hide:{low}", "hide", where(by_id[low]),
                                      by_id[low].text, "(commented out - still in your .tex)",
                                      f"least relevant bullet here (fit {scores[low]:.2f})"))

    r = HybridResult(tex, segs, groups, new_order, scores, changes, keywords,
                     coverage(resume_plain, keywords), backend=backend())
    out = r.build()
    r.after = coverage(to_plain(out[out.find("\\begin{document}"):]), keywords)
    return r


def _reorderable(tex: str, segs: list[Segment]) -> bool:
    blocks = [line_block(tex, s) for s in segs]
    return all(blocks) and all(blocks[i][1] == blocks[i + 1][0] for i in range(len(blocks) - 1))


# ---------------- rebuilding ----------------

def _block_text(tex: str, s: Segment, final: str, hidden: bool) -> str:
    b0, b1 = line_block(tex, s)
    chunk = tex[b0:b1]
    orig = tex[s.start:s.end]
    lead = orig[: len(orig) - len(orig.lstrip())]
    trail = orig[len(orig.rstrip()):]
    tail = chunk[s.end - b0:]
    if final != s.text and final in s.variants:
        # bullet bank: the chosen ALT line now holds your original wording instead
        tail = re.sub(r"(%[ \t]*ALT:[ \t]*)" + re.escape(final) + r"[ \t]*$",
                      lambda m: m.group(1) + s.text, tail, count=1, flags=re.M)
    chunk = chunk[: s.start - b0] + lead + final + trail + tail
    if hidden:
        chunk = "".join(("% " + ln if ln.strip() else ln) for ln in chunk.splitlines(keepends=True))
    return chunk if chunk.endswith("\n") else chunk + "\n"


def build(r: HybridResult, accepted: set[str] | None = None) -> str:
    ok = (lambda k: True) if accepted is None else (lambda k: k in accepted)
    tex = r.tex
    by_id = {s.id: s for s in r.segments}
    hide_keys = {c.key for c in r.changes if c.kind == "hide"}
    final = {s.id: (s.new_text if s.new_text is not None and ok(f"text:{s.id}") else s.text)
             for s in r.segments}
    hidden = {k.split(":")[1] for k in hide_keys if ok(k)}
    edits: list[tuple[int, int, str]] = []
    done: set[str] = set()

    for gid, order in r.new_order.items():
        if not ok(f"order:{gid}"):
            continue
        ids = r.groups[gid]
        start = line_block(tex, by_id[ids[0]])[0]
        end = line_block(tex, by_id[ids[-1]])[1]
        text = "".join(_block_text(tex, by_id[i], final[i], i in hidden) for i in order)
        if not tex[start:end].endswith("\n"):
            text = text.rstrip("\n")
        edits.append((start, end, text))
        done.update(ids)

    for s in r.segments:
        if s.id in done:
            continue
        if s.id in hidden and line_block(tex, s):
            b0, b1 = line_block(tex, s)
            t = _block_text(tex, s, final[s.id], True)
            edits.append((b0, b1, t if tex[b0:b1].endswith("\n") else t.rstrip("\n")))
        elif final[s.id] != s.text and final[s.id] in s.variants and line_block(tex, s):
            b0, b1 = line_block(tex, s)
            t = _block_text(tex, s, final[s.id], False)
            edits.append((b0, b1, t if tex[b0:b1].endswith("\n") else t.rstrip("\n")))
        elif final[s.id] != s.text:
            orig = tex[s.start:s.end]
            lead = orig[: len(orig) - len(orig.lstrip())]
            trail = orig[len(orig.rstrip()):]
            edits.append((s.start, s.end, lead + final[s.id] + trail))

    for a, b, t in sorted(edits, key=lambda e: e[0], reverse=True):
        tex = tex[:a] + t + tex[b:]
    return tex
