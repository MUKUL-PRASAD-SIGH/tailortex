"""Find the parts of a LaTeX resume that are safe to rewrite.

Only the *text* of bullets and skill lines is ever touched. Everything else
(preamble, macros, headings, dates, spacing, section order) is copied through
byte-for-byte, so the template and its ATS-friendliness stay identical.

Supported patterns (covers Jake's Resume / Overleaf templates and most variants):
  * \\resumeItem{ ... }             -> kind "bullet"
  * \\item  ...                     -> kind "bullet"   (plain itemize bullets)
  * \\textbf{Label}{: a, b, c}      -> kind "skills"   (Jake's skills block)
  * \\textbf{Label:} a, b, c \\\\     -> kind "skills"
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Segment:
    id: str
    kind: str            # "bullet" | "skills"
    start: int           # absolute offsets into the original .tex
    end: int
    text: str            # original editable text
    section: str = ""    # e.g. "Projects"
    context: str = ""    # nearest heading, e.g. "DataPilot | Python, Pandas"
    label: str = ""      # skills label, e.g. "Languages"
    outer_start: int = 0  # start of the whole \\resumeItem{...} / \\item ...
    outer_end: int = 0    # end of it (exclusive)
    variants: list[str] = field(default_factory=list)  # bullet bank: "% ALT: ..." lines
    new_text: str | None = None
    rejected_text: str | None = None   # rewrite that failed a guardrail (shown, not used)
    warnings: list[str] = field(default_factory=list)   # why a rewrite was rejected
    notes: list[str] = field(default_factory=list)      # accepted, but worth a look


def match_brace(s: str, open_idx: int) -> int:
    """Given s[open_idx] == '{', return index of the matching '}'."""
    assert s[open_idx] == "{"
    depth, i = 0, open_idx
    while i < len(s):
        c = s[i]
        if c == "\\":          # skip escaped char like \{ or \}
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        elif c == "%":         # comment: skip to end of line
            nl = s.find("\n", i)
            i = len(s) if nl == -1 else nl
            continue
        i += 1
    raise ValueError(f"Unbalanced braces starting at offset {open_idx}")


def _strip_comments(s: str) -> str:
    """Replace comment text with spaces (keeps offsets identical)."""
    out = list(s)
    i = 0
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "%":
            j = s.find("\n", i)
            j = len(s) if j == -1 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        i += 1
    return "".join(out)


def to_plain(tex: str) -> str:
    """Rough detex: used for keyword matching and LLM context only."""
    t = _strip_comments(tex)
    t = re.sub(r"\\(href)\{[^}]*\}", " ", t)
    t = re.sub(r"\\[a-zA-Z@]+\*?(\[[^\]]*\])?", " ", t)
    t = t.replace("\\&", "&").replace("\\%", "%").replace("\\#", "#").replace("\\_", "_")
    t = re.sub(r"[{}$\\|~]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_SECTION_RE = re.compile(r"\\section\*?\{([^}]*)\}")
_HEADING_RE = re.compile(r"\\(resumeSubheading|resumeProjectHeading|resumeSubSubheading)\s*\{")


def _heading_context(s: str, pos: int) -> str:
    sec_start = 0
    for m in _SECTION_RE.finditer(s, 0, pos):
        sec_start = m.end()
    last = None
    for m in _HEADING_RE.finditer(s, sec_start, pos):
        last = m
    if not last:
        return ""
    try:
        end = match_brace(s, last.end() - 1)
    except ValueError:
        return ""
    return to_plain(s[last.end():end])[:120]


def _section_at(s: str, pos: int) -> str:
    name = ""
    for m in _SECTION_RE.finditer(s, 0, pos):
        name = to_plain(m.group(1))
    return name


def extract_segments(tex: str) -> list[Segment]:
    body_start = tex.find("\\begin{document}")
    if body_start == -1:
        raise ValueError("No \\begin{document} found - is this a full .tex resume?")
    body_start += len("\\begin{document}")
    body_end = tex.find("\\end{document}")
    body_end = len(tex) if body_end == -1 else body_end

    scan = _strip_comments(tex)          # same length, comments blanked
    segs: list[tuple[int, int, str, str, int, int]] = []  # start, end, kind, label, outer
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    # 1) \resumeItem{...}
    for m in re.finditer(r"\\resumeItem\s*\{", scan[body_start:body_end]):
        o = body_start + m.end() - 1
        c = match_brace(scan, o)
        segs.append((o + 1, c, "bullet", "", m.start() + body_start, c + 1))
        taken.append((m.start() + body_start, c + 1))

    # 2) skills: \textbf{Label}{: items}
    for m in re.finditer(r"\\textbf\s*\{([^{}]+)\}\s*\{\s*:", scan[body_start:body_end]):
        a = body_start + m.start()
        o = scan.index("{", body_start + m.end(1) + 1)
        c = match_brace(scan, o)
        if free(a, c):
            colon = scan.index(":", o) + 1
            segs.append((colon, c, "skills", to_plain(m.group(1)), a, c + 1))
            taken.append((a, c + 1))

    # 3) skills: \textbf{Label:} items \\
    for m in re.finditer(r"\\textbf\s*\{([^{}]+):\s*\}", scan[body_start:body_end]):
        a = body_start + m.start()
        st = body_start + m.end()
        stop = re.search(r"\\\\|\n\s*\n|\\end\{|\\textbf|\}", scan[st:body_end])
        en = st + (stop.start() if stop else body_end - st)
        if free(a, en) and scan[st:en].strip():
            segs.append((st, en, "skills", to_plain(m.group(1)), a, en))
            taken.append((a, en))

    # 4) plain \item bullets (not \item[...] and not inside already-taken spans)
    for m in re.finditer(r"\\item(?![a-zA-Z\[])", scan[body_start:body_end]):
        a = body_start + m.start()
        st = body_start + m.end()
        if not free(a, st):
            continue
        stop = re.search(r"\\item(?![a-zA-Z])|\\end\{|\\resumeItemListEnd|\n\s*\n",
                         scan[st:body_end])
        en = st + (stop.start() if stop else body_end - st)
        # trim trailing whitespace from the span so we keep original newlines
        while en > st and scan[en - 1].isspace():
            en -= 1
        while st < en and scan[st].isspace():
            st += 1
        if en > st and free(st, en) and len(to_plain(tex[st:en])) > 15:
            segs.append((st, en, "bullet", "", a, en))
            taken.append((a, en))

    segs.sort()
    out = []
    for i, (st, en, kind, label, o_st, o_en) in enumerate(segs):
        text = tex[st:en]
        if not to_plain(text):
            continue
        out.append(Segment(
            id=f"s{i}", kind=kind, start=st, end=en, text=text.strip(),
            section=_section_at(scan, st), context=_heading_context(scan, st), label=label,
            outer_start=o_st, outer_end=o_en,
            variants=_alt_lines(tex, o_en) if kind == "bullet" else [],
        ))
    return out


_ALT_RE = re.compile(r"[ \t]*\n[ \t]*%[ \t]*ALT:[ \t]*(.*)")


def _alt_lines(tex: str, pos: int) -> list[str]:
    """Bullet bank: comment lines '% ALT: ...' right after a bullet are alternative
    wordings. LaTeX ignores them, so the resume still compiles unchanged."""
    out = []
    while (m := _ALT_RE.match(tex, pos)):
        if m.group(1).strip():
            out.append(m.group(1).strip())
        pos = m.end()
    return out


def line_block(tex: str, seg: "Segment") -> tuple[int, int] | None:
    """Span of the full lines holding this bullet + its ALT lines, or None if the
    bullet shares a line with other content (then it can't be moved/hidden safely)."""
    ls = tex.rfind("\n", 0, seg.outer_start) + 1
    if tex[ls:seg.outer_start].strip():
        return None
    pos = seg.outer_end
    while (m := _ALT_RE.match(tex, pos)):
        pos = m.end()
    nl = tex.find("\n", pos)
    nl = len(tex) if nl == -1 else nl
    if tex[pos:nl].strip():
        return None
    return ls, min(nl + 1, len(tex))


def rebuild(tex: str, segments: list[Segment], accepted: set[str] | None = None) -> str:
    """Splice accepted rewrites back into the original tex (structure untouched)."""
    out = tex
    for seg in sorted(segments, key=lambda s: s.start, reverse=True):
        if seg.new_text is None or (accepted is not None and seg.id not in accepted):
            continue
        original = tex[seg.start:seg.end]
        lead = original[: len(original) - len(original.lstrip())]
        trail = original[len(original.rstrip()):]
        out = out[:seg.start] + lead + seg.new_text + trail + out[seg.end:]
    return out


def with_bank(tex: str, banks: dict[str, list[str]]) -> str:
    """Write a bullet bank into the .tex: for each bullet id, replace its '% ALT:' lines with
    the given alternatives (one per line, same indent). Empty list = remove its ALT lines."""
    segs = {s.id: s for s in extract_segments(tex)}
    out = tex
    for sid in sorted(banks, key=lambda i: segs[i].outer_end if i in segs else -1, reverse=True):
        s = segs.get(sid)
        if s is None or s.kind != "bullet":
            continue
        pos = s.outer_end
        while (m := _ALT_RE.match(out, pos)):
            pos = m.end()
        ls = out.rfind("\n", 0, s.outer_start) + 1
        indent = re.match(r"[ \t]*", out[ls:]).group(0)
        alts = [re.sub(r"\s+", " ", a).strip() for a in banks[sid]]
        lines = "".join(f"\n{indent}% ALT: {a}" for a in alts if a and a != s.text)
        out = out[:s.outer_end] + lines + out[pos:]
    return out
