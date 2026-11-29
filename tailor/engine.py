"""Tailor a LaTeX resume to a JD, with guardrails that keep the template intact
and stop the model from inventing skills, numbers or experience."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .ats import TOOL_TERMS, _has, coverage, extract_keywords
from .latex_parser import Segment, extract_segments, match_brace, rebuild, to_plain

SYSTEM_PROMPT = r"""You tailor resume bullet points and skill lines to a job description.

You receive editable text fragments taken from a LaTeX resume. Return the SAME fragments,
rewritten so they align with the job description, as JSON:
{"segments": [{"id": "...", "text": "..."}], "notes": "one or two lines on what you changed"}

Hard rules:
1. Never invent anything. No new tools, technologies, employers, metrics, numbers, dates,
   titles or responsibilities that are not already in that fragment or listed under
   CANDIDATE'S EXTRA SKILLS. You may only rephrase, reorder, emphasise, or trim.
2. Mirror the JD's exact wording for things the candidate genuinely did
   (e.g. resume says "built APIs with Flask", JD says "RESTful APIs" -> "built RESTful APIs with Flask").
3. Keep each fragment about the same length or shorter (max ~10% longer) so the page count does not change.
4. Output valid LaTeX text: escape & % # _ as \& \% \# \_ . Keep any LaTeX commands already
   present (\textbf{...}, \href{...}{...}, $...$). You may wrap key JD terms in \textbf{...}
   only if the original fragment already uses \textbf. No Markdown.
5. Skills fragments ("kind": "skills") are comma-separated lists: reorder so JD-relevant items
   come first; you may drop irrelevant items; you may add an item ONLY from CANDIDATE'S EXTRA SKILLS.
6. Start bullets with strong action verbs. Keep tense consistent with the original.
7. Return every id you were given, exactly once. If a fragment is already ideal, return it unchanged.
Return only the JSON object."""

ALLOWED_EXTRA_CMDS = {"textbf", "emph", "textit", "underline"}


@dataclass
class TailorResult:
    original_tex: str
    segments: list[Segment]
    keywords: list[str]
    before: dict
    after: dict
    notes: str = ""
    tailored_tex: str = ""
    rejected: int = 0
    log: list[str] = field(default_factory=list)

    def build(self, accepted: set[str] | None = None) -> str:
        return rebuild(self.original_tex, self.segments, accepted)


# ---------- helpers ----------------------------------------------------------

def _parse_json(raw: str) -> dict:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    a, b = raw.find("{"), raw.rfind("}")
    if a == -1 or b == -1:
        raise ValueError("Model did not return JSON:\n" + raw[:400])
    return json.loads(raw[a:b + 1])


def sanitize(text: str) -> str:
    """Fix the LaTeX mistakes LLMs commonly make, outside math mode."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", text)        # markdown bold
    parts = re.split(r"(\$[^$]*\$)", text)                          # keep $...$ untouched
    for i in range(0, len(parts), 2):
        p = parts[i]
        p = re.sub(r"(?<!\\)([&%#_])", r"\\\1", p)
        p = p.replace("\u2013", "--").replace("\u2014", "---").replace("\u2019", "'")
        parts[i] = p
    return "".join(parts).strip()


def _balanced(text: str) -> bool:
    try:
        i = 0
        while i < len(text):
            if text[i] == "\\":
                i += 2
                continue
            if text[i] == "{":
                i = match_brace(text, i)
            elif text[i] == "}":
                return False
            i += 1
        return True
    except (ValueError, AssertionError):
        return False


def _cmds(text: str) -> set[str]:
    return set(re.findall(r"\\([a-zA-Z]+)", text))


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", to_plain(text)))


def _items(skills_text: str) -> list[str]:
    return [i.strip().lower() for i in re.split(r",|;", to_plain(skills_text)) if i.strip()]


def check(seg: Segment, new: str, resume_plain: str, extra_skills: list[str],
          keywords: list[str], max_growth: float, strict: bool,
          notes: list[str] | None = None) -> list[str]:
    """Return a list of problems; empty means the rewrite is safe to use."""
    problems = []
    notes = notes if notes is not None else []
    if not _balanced(new):
        problems.append("unbalanced braces")
    bad_cmds = _cmds(new) - _cmds(seg.text) - ALLOWED_EXTRA_CMDS
    if bad_cmds:
        problems.append("new LaTeX commands: " + ", ".join(sorted(bad_cmds)))
    extra_text = " ".join(extra_skills)
    new_nums = _numbers(new) - _numbers(seg.text) - _numbers(extra_text)
    if new_nums:
        problems.append("new numbers not in original: " + ", ".join(sorted(new_nums)))
    old_len, new_len = len(to_plain(seg.text)), len(to_plain(new))
    if old_len and new_len > old_len * max_growth + 8:
        problems.append(f"too long ({new_len} vs {old_len} chars) - could push to 2 pages")
    allowed = {s.lower() for s in extra_skills}
    if seg.kind == "skills":
        added = [i for i in _items(new) if i not in _items(seg.text) and i not in allowed]
        if added:
            problems.append("added skills you didn't list: " + ", ".join(added))
    else:
        rp, np_ = resume_plain.lower(), to_plain(new).lower()
        old_seg = to_plain(seg.text).lower()
        new_terms = [k for k in set(keywords) | TOOL_TERMS
                     if _has(k, np_) and not _has(k, old_seg) and k not in allowed]
        tools = [k for k in new_terms if k in TOOL_TERMS and (strict or not _has(k, rp))]
        # In strict mode a tool must already be in THIS bullet or its project heading.
        tools = [k for k in tools if not _has(k, seg.context.lower())]
        if tools:
            problems.append("claims tools not in this bullet/project: " + ", ".join(sorted(tools))
                            + " (add to 'extra skills' if true)")
        concepts = [k for k in new_terms if k not in TOOL_TERMS and not _has(k, rp)]
        if concepts:
            notes.append("new JD phrasing: " + ", ".join(sorted(concepts)) + " - check it's accurate")
    return problems


# ---------- main entry point -------------------------------------------------

def tailor(tex: str, jd: str, llm, extra_skills: list[str] | None = None,
           max_growth: float = 1.12, strict: bool = True) -> TailorResult:
    extra_skills = [s.strip() for s in (extra_skills or []) if s.strip()]
    segments = extract_segments(tex)
    if not segments:
        raise ValueError("Couldn't find any \\resumeItem / \\item bullets or skill lines to tailor.")
    resume_plain = to_plain(tex[tex.find("\\begin{document}"):])
    keywords = extract_keywords(jd)
    before = coverage(resume_plain, keywords)

    payload = {
        "JOB DESCRIPTION": jd.strip(),
        "CANDIDATE'S EXTRA SKILLS (true, may be used)": extra_skills,
        "JD KEYWORDS MISSING FROM RESUME (only use if truly supported)": before["missing"],
        "FULL RESUME (plain text, for context only)": resume_plain,
        "FRAGMENTS TO REWRITE": [
            {"id": s.id, "kind": s.kind, "section": s.section, "under": s.context,
             "label": s.label, "text": s.text} for s in segments
        ],
    }
    data = _parse_json(llm.complete(SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False, indent=1)))
    by_id = {str(d.get("id")): d.get("text", "") for d in data.get("segments", [])}

    result = TailorResult(tex, segments, keywords, before, before, notes=str(data.get("notes", "")))
    for seg in segments:
        raw = by_id.get(seg.id)
        if not raw:
            result.log.append(f"{seg.id}: model skipped it, kept original")
            continue
        new = sanitize(raw)
        if new == seg.text:
            continue
        seg.notes = []
        problems = check(seg, new, resume_plain, extra_skills, keywords, max_growth, strict,
                         seg.notes)
        if problems:
            seg.warnings = problems
            result.rejected += 1
            result.log.append(f"{seg.id}: rejected ({'; '.join(problems)})")
            seg.new_text = None
            seg.rejected_text = new
        else:
            seg.new_text = new

    result.tailored_tex = result.build()
    result.after = coverage(to_plain(result.tailored_tex[result.tailored_tex.find("\\begin{document}"):]),
                            keywords)
    return result


# ---------------- AI-generated bullet bank (written once, then tailoring is free) ----------

BANK_PROMPT = r"""You write alternative wordings for resume bullet points (a "bullet bank").
For every bullet, write 2-3 alternatives, each aimed at a different target role from the list given,
so the right one can be picked automatically for each job description later.

Return JSON: {"bullets": [{"id": "...", "alts": ["...", "..."]}]}

Hard rules:
1. Same facts only. Never add tools, technologies, numbers, metrics, employers or claims that are
   not in that bullet. Rephrase, reorder and change emphasis only.
2. Keep each alternative about the same length as the original (at most ~20% longer).
3. Valid LaTeX text on one line: escape & % # _ as \& \% \# \_ . Keep \textbf{...} and
   \href{...}{...} commands that the original has. No Markdown.
4. Start with a strong action verb. Return every id exactly once."""


def generate_bank(tex: str, llm, roles: str, jd: str = "") -> tuple[dict[str, list[str]], list[str]]:
    """Ask the model for alternatives per bullet; keep only those that pass the guardrails.
    Returns (bank, log)."""
    segs = [s for s in extract_segments(tex) if s.kind == "bullet"]
    resume_plain = to_plain(tex[tex.find("\\begin{document}"):])
    payload = {"TARGET ROLES": roles, "OPTIONAL JOB DESCRIPTION": jd.strip(),
               "BULLETS": [{"id": s.id, "under": s.context, "text": s.text} for s in segs]}
    data = _parse_json(llm.complete(BANK_PROMPT, json.dumps(payload, ensure_ascii=False, indent=1)))
    by_id = {str(b.get("id")): b.get("alts", []) for b in data.get("bullets", [])}
    bank, log = {}, []
    for s in segs:
        keep = []
        for alt in by_id.get(s.id, [])[:3]:
            alt = sanitize(str(alt))
            if not alt or alt == s.text:
                continue
            problems = check(s, alt, resume_plain, [], [], 1.25, True)
            if problems:
                log.append(f"{s.id}: dropped a suggestion ({'; '.join(problems)})")
            else:
                keep.append(alt)
        if keep:
            bank[s.id] = keep
    return bank, log


@dataclass
class AIView:
    """AI rewrite results in the same shape the review/preview screens use."""
    tex: str
    segments: list[Segment]
    changes: list
    before: dict
    after: dict
    notes: str = ""
    blocked: list = field(default_factory=list)

    def build(self, accepted: set[str] | None = None) -> str:
        ids = None if accepted is None else {k.split(":", 1)[1] for k in accepted if k.startswith("text:")}
        return rebuild(self.tex, self.segments, ids)


def ai_view(result: TailorResult) -> AIView:
    from .hybrid import Change
    changes, blocked = [], []
    for s in result.segments:
        where = " › ".join(x for x in [s.section, s.context[:50], s.label] if x)
        if s.new_text:
            why = "AI rewrite to match the JD" + ("; " + "; ".join(s.notes) if s.notes else "")
            changes.append(Change(f"text:{s.id}", "ai", where, s.text, s.new_text, why))
        elif s.rejected_text:
            blocked.append((where, s.rejected_text, s.warnings))
    return AIView(result.original_tex, result.segments, changes, result.before, result.after,
                  result.notes, blocked)
