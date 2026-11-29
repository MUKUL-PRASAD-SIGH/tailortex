"""Convert a PDF or Word (.docx) resume into a LaTeX resume (Jake's template),
so it can be tailored like any .tex. Free, local, no AI.

Pipeline:  file -> Lines of styled segments (text + bold/italic/link, right column)
                -> Resume structure (header, sections, entries, bullets, skills)
                -> .tex
Keeps inline bold/italic, clickable links (from the PDF's link layer or Word hyperlinks),
joins wrapped and hyphenated lines, and drops icon-font glyphs.
Conversion is best-effort: if you already have the .tex (e.g. from Overleaf), use that.
"""
from __future__ import annotations

import io
import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- data model


@dataclass
class Seg:
    text: str
    bold: bool = False
    italic: bool = False
    uri: str | None = None
    sp: bool = True            # a space comes before this segment


def plain(segs: list[Seg]) -> str:
    out = ""
    for i, s in enumerate(segs):
        out += (" " if i and s.sp else "") + s.text
    return re.sub(r"\s+", " ", out).strip()


@dataclass
class Line:
    segs: list[Seg]
    rsegs: list[Seg] = field(default_factory=list)   # right-aligned part (dates, awards, links)
    size: float = 10.0
    x0: float = 0.0
    x1: float | None = None    # right edge (PDF only; used to detect wrapped lines)
    bullet: bool = False
    heading: bool = False      # explicit Word heading style

    @property
    def text(self) -> str:
        return plain(self.segs)

    @property
    def right(self) -> str:
        return plain(self.rsegs)

    def _share(self, attr: str) -> bool:
        chars = [(len(s.text), getattr(s, attr)) for s in self.segs if s.text.strip()]
        total = sum(n for n, _ in chars)
        return bool(total) and sum(n for n, v in chars if v) > 0.6 * total

    @property
    def bold(self) -> bool:
        return self._share("bold")

    @property
    def italic(self) -> bool:
        return self._share("italic")


@dataclass
class Entry:
    heads: list[Line] = field(default_factory=list)
    bullets: list[Line] = field(default_factory=list)


@dataclass
class Section:
    title: str
    entries: list[Entry] = field(default_factory=list)
    skills: list[tuple[str, str]] = field(default_factory=list)
    paragraphs: list[Line] = field(default_factory=list)


@dataclass
class Resume:
    name: str = ""
    contact: list[list[Seg]] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


SECTION_WORDS = {
    "education", "experience", "work experience", "professional experience", "internships",
    "internship", "projects", "academic projects", "personal projects", "skills", "technical skills",
    "skills & interests", "certifications", "certificates", "achievements", "awards",
    "honors and awards", "publications", "research", "extracurricular", "extracurricular activities",
    "activities", "leadership", "positions of responsibility", "volunteering", "summary",
    "professional summary", "objective", "career objective", "profile", "about me", "coursework",
    "relevant coursework", "languages", "interests", "hobbies", "hackathons", "competitions",
    "training", "workshops", "references", "declaration", "key skills", "core competencies",
    "achievements & awards", "awards & achievements", "research experience", "work history",
}
SKILL_SECTIONS = ("skill", "competenc")
BULLET_CHARS = "•●▪■◦‣∙·○◆♦►▶➢✓✔-–—*"
SEPARATORS = {"|", "•", "·", "◦", "/", "–", "—"}
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE_RE = re.compile(
    rf"((?:{MONTH}\s*)?(?:19|20)\d{{2}}\s*(?:[-–—]+|to)\s*(?:(?:{MONTH}\s*)?(?:19|20)\d{{2}}|Present|Current|Now|Ongoing|Till Date)"
    rf"|(?:Expected\s+)?(?:{MONTH}\s*)?(?:19|20)\d{{2}}|Present)\s*$", re.I)


def _is_section(text: str) -> bool:
    t = re.sub(r"[^a-z& ]", "", text.lower()).strip()
    return t in SECTION_WORDS


# ---------------------------------------------------------------- LaTeX output helpers

_MAP = {"–": "--", "—": "---", "‘": "`", "’": "'", "“": "``", "”": "''", "…": "...",
        "•": "", "→": "$\\rightarrow$", "×": "$\\times$", "≈": "$\\approx$", "₹": "Rs.", "€": "EUR",
        "|": "$|$", "<": "$<$", ">": "$>$"}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\(cid:\d+\)", "", text)                    # unmapped icon glyphs
    return "".join(ch for ch in text if ch == "\t" or unicodedata.category(ch)[0] != "C"
                   and not ("\ue000" <= ch <= "\uf8ff"))


def tex_escape(text: str) -> str:
    text = text.replace("\\", "\x00")
    text = re.sub(r"([&%$#_{}])", r"\\\1", text)
    text = text.replace("~", "\\textasciitilde{}").replace("^", "\\textasciicircum{}")
    text = text.replace("\x00", "\\textbackslash{}")
    for k, v in _MAP.items():
        text = text.replace(k, v)
    return "".join(ch for ch in text if ord(ch) < 256)       # pdflatex can't do emoji/CJK


def url_escape(url: str) -> str:
    return re.sub(r"([&%#_])", r"\\\1", url).replace("~", "\\~{}")


_URL_RE = re.compile(r"(https?://)?(www\.)?([\w-]+\.)+[a-z]{2,}(/\S*)?$", re.I)


def linkify(text: str) -> str:
    t = text.strip()
    if re.fullmatch(r"[\w.+-]+@[\w-]+\.[\w.]+", t):
        return f"\\href{{mailto:{t}}}{{\\underline{{{tex_escape(t)}}}}}"
    if _URL_RE.fullmatch(t) and not re.fullmatch(r"[\d.+ -]+", t):
        url = t if t.startswith("http") else "https://" + t
        return f"\\href{{{url_escape(url)}}}{{\\underline{{{tex_escape(t)}}}}}"
    return tex_escape(t)


def rich(segs: list[Seg], bold_ok: bool = True) -> str:
    """Segments -> LaTeX, keeping bold/italic runs and links."""
    out, i = "", 0
    while i < len(segs):
        s = segs[i]
        j, txt = i + 1, s.text
        while j < len(segs) and (segs[j].bold, segs[j].italic, segs[j].uri) == (s.bold, s.italic, s.uri):
            txt += (" " if segs[j].sp else "") + segs[j].text
            j += 1
        t = tex_escape(re.sub(r"\s+", " ", txt))
        if s.bold and bold_ok and t.strip():
            t = f"\\textbf{{{t}}}"
        elif s.italic and t.strip():
            t = f"\\textit{{{t}}}"
        if s.uri:
            t = f"\\href{{{url_escape(s.uri)}}}{{{t}}}"
        out += (" " if out and s.sp else "") + t
        i = j
    return re.sub(r"\s+", " ", out).strip()


# ---------------------------------------------------------------- PDF reading

def _is_bold(font: str) -> bool:
    f = font.lower()
    return any(k in f for k in ("bold", "black", "heavy", "semibold", "demi", "cmbx", "sfbx", "lmbx"))


def _is_italic(font: str) -> bool:
    f = font.lower()
    return any(k in f for k in ("italic", "oblique", "cmti", "sfti", "cmbxti", "lmri", "-it", ",i"))


def _is_icon(w: dict) -> bool:
    f = w["fontname"].lower()
    return any(k in f for k in ("awesome", "icon", "wingding", "dingbat", "academicons")) \
        or re.fullmatch(r"(\(cid:\d+\))+", w["text"]) is not None


def read_pdf(data: bytes) -> list[Line]:
    import pdfplumber
    lines: list[Line] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            # x_tolerance=1.5 keeps tightly-justified words apart; font changes split words too,
            # so real spaces are decided from the actual gap below.
            words = page.extract_words(x_tolerance=1.5, y_tolerance=3, keep_blank_chars=False,
                                       extra_attrs=["fontname", "size"])
            links = [h for h in page.hyperlinks if h.get("uri")]
            if not words:
                continue

            def uri_of(w):
                cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
                for h in links:
                    if h["x0"] - 1 <= cx <= h["x1"] + 1 and h["top"] - 2 <= cy <= h["bottom"] + 2:
                        return h["uri"]
                return None

            words.sort(key=lambda w: (round(w["top"]), w["x0"]))
            rows: list[list[dict]] = []
            for w in words:
                if rows and abs(w["top"] - rows[-1][0]["top"]) <= 3.5:
                    rows[-1].append(w)
                else:
                    rows.append([w])
            width = page.width
            for row in rows:
                row.sort(key=lambda w: w["x0"])
                bullet = False
                first = row[0]["text"]
                glyph = re.fullmatch(r"\(cid:\d+\)", first) is not None   # unnamed bullet glyph
                if len(row) > 1 and (len(first) == 1 or glyph) and (
                        first in BULLET_CHARS or "\ue000" <= first <= "\uf8ff" or glyph
                        or "symbol" in row[0]["fontname"].lower()) and row[1]["x0"] - row[0]["x1"] > 2:
                    bullet, row = True, row[1:]
                elif first[:1] in "•●▪■◦‣∙○◆♦►▶➢✓✔" and len(first) > 1:
                    bullet = True
                    row[0] = {**row[0], "text": first[1:], "x0": row[0]["x0"] + 4}
                # right column: big gap, or a smaller gap where the style changes, on the right half
                split = len(row)
                for k in range(1, len(row)):
                    gap = row[k]["x0"] - row[k - 1]["x1"]
                    if row[k]["x0"] < width * 0.45 or row[k]["text"] in SEPARATORS:
                        continue
                    style_change = (_is_bold(row[k]["fontname"]), _is_italic(row[k]["fontname"])) != \
                                   (_is_bold(row[k - 1]["fontname"]), _is_italic(row[k - 1]["fontname"]))
                    if gap > max(25, width * 0.05) or (gap > 8 and style_change):
                        split = k
                        break

                def segs_of(ws):
                    out, prev = [], None
                    for w in ws:
                        if _is_icon(w):
                            prev = w
                            continue
                        t = clean(w["text"])
                        if not t:
                            continue
                        sp = prev is not None and w["x0"] - prev["x1"] > 1.0
                        out.append(Seg(t, _is_bold(w["fontname"]), _is_italic(w["fontname"]), uri_of(w), sp))
                        prev = w
                    return out

                left, right = row[:split], row[split:]
                segs, rsegs = segs_of(left), segs_of(right)
                if not segs and not rsegs:
                    continue
                if not segs:                      # a row that only has right-side text
                    segs, rsegs = rsegs, []
                body = [w for w in left if not _is_icon(w)] or left
                size = statistics.median(w["size"] for w in body)
                lines.append(Line(segs, rsegs, size, body[0]["x0"], body[-1]["x1"], bullet))
    return lines


# ---------------------------------------------------------------- DOCX reading

def read_docx(data: bytes) -> list[Line]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(io.BytesIO(data))

    def runs_of(p) -> list[Seg]:
        segs = []
        try:
            items = list(p.iter_inner_content())          # python-docx >= 1.0: runs + hyperlinks
        except AttributeError:
            items = list(p.runs)
        for it in items:
            if hasattr(it, "url"):                         # Hyperlink
                url = it.url or None
                for r in it.runs:
                    if r.text:
                        segs.append(Seg(clean(r.text), bool(r.bold), bool(r.italic), url, False))
            elif it.text:
                b = bool(it.bold) or bool(it.style is not None and it.style.font.bold)
                segs.append(Seg(clean(it.text), b, bool(it.italic), None, False))
        return segs

    def split_tab(segs: list[Seg]) -> tuple[list[Seg], list[Seg]]:
        left, right, in_right = [], [], False
        for s in segs:
            if "\t" in s.text and not in_right:
                a, _, b = s.text.partition("\t")
                if a.strip():
                    left.append(Seg(a, s.bold, s.italic, s.uri, False))
                in_right = True
                if b.replace("\t", " ").strip():
                    right.append(Seg(b.replace("\t", " "), s.bold, s.italic, s.uri, False))
            else:
                (right if in_right else left).append(Seg(s.text.replace("\t", " "), s.bold, s.italic, s.uri, False))
        return left, right

    def para_line(p) -> Line | None:
        if not p.text.strip():
            return None
        style = (p.style.name or "").lower() if p.style is not None else ""
        segs = runs_of(p)
        if p.style is not None and p.style.font.bold:
            for s in segs:
                s.bold = True
        numbered = p._p.pPr is not None and p._p.pPr.numPr is not None
        bullet = numbered or "list" in style
        while segs and not segs[0].text.strip():
            segs.pop(0)
        if segs and segs[0].text.lstrip()[:1] in "•●▪■◦‣∙·○◆♦►▶➢✓✔-–*" and len(p.text.strip()) > 2:
            bullet = True
            segs[0].text = segs[0].text.lstrip()[1:]
        left, right = split_tab(segs)
        sizes = [r.font.size.pt for r in p.runs if r.font.size]
        size = statistics.median(sizes) if sizes else (14 if "title" in style else 11)
        return Line(left, right, size, 0, None, bullet, heading=style.startswith("heading"))

    out: list[Line] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            if (l := para_line(Paragraph(child, d))):
                out.append(l)
        elif tag == "tbl":                       # resumes often use tables for left/right layout
            for row in Table(child, d).rows:
                cells = []
                for c in row.cells:
                    if c not in cells:
                        cells.append(c)
                if len(cells) == 1 or all(len(c.paragraphs) == 1 for c in cells):
                    ls = [para_line(c.paragraphs[0]) if c.paragraphs else None for c in cells]
                    ls = [l for l in ls if l]
                    if not ls:
                        continue
                    first = ls[0]
                    for extra in ls[1:]:
                        first.rsegs += ([Seg(" ", sp=False)] if first.rsegs else []) + extra.segs + extra.rsegs
                    out.append(first)
                else:
                    for c in cells:
                        for p in c.paragraphs:
                            if (l := para_line(p)):
                                out.append(l)
    return out


# ---------------------------------------------------------------- structure

def _split_segs_at(segs: list[Seg], char_pos: int) -> tuple[list[Seg], list[Seg]]:
    """Split segments at a character offset of plain(segs) (used to pull a trailing date out)."""
    left, right, pos = [], [], 0
    for i, s in enumerate(segs):
        start = pos + (1 if i and s.sp else 0)
        end = start + len(s.text)
        if end <= char_pos:
            left.append(s)
        elif start >= char_pos:
            right.append(s)
        else:
            k = char_pos - start
            left.append(Seg(s.text[:k], s.bold, s.italic, s.uri, s.sp))
            right.append(Seg(s.text[k:], s.bold, s.italic, s.uri, False))
        pos = end
    while left and left[-1].text.strip() in {"", ",", "|", "-", "–"}:
        left.pop()
    return left, right


def _append(target: Line, extra: Line):
    """Join a wrapped line onto the previous one, mending hyphenation ('accu-' + 'racy')."""
    if not extra.segs:
        return
    last, nxt = target.segs[-1] if target.segs else None, extra.segs[0]
    if last and re.search(r"[a-z]-$", last.text) and nxt.text[:1].islower():
        last.text = last.text[:-1] + nxt.text
        target.segs += extra.segs[1:]
    else:
        target.segs += [Seg(nxt.text, nxt.bold, nxt.italic, nxt.uri, True)] + extra.segs[1:]
    target.x1 = extra.x1


def structure(lines: list[Line]) -> Resume:
    r = Resume()
    if not lines:
        r.warnings.append("No text found. Is this a scanned image PDF? Export it as a text PDF or .docx.")
        return r
    body = statistics.median([l.size for l in lines])
    for l in lines:                                      # pull trailing dates into the right column
        if not l.rsegs and not l.bullet and (m := DATE_RE.search(l.text)) and m.start() > 3:
            l.segs, l.rsegs = _split_segs_at(l.segs, m.start())

    edges = sorted(l.x1 for l in lines if l.x1 is not None and not l.rsegs)
    margin = edges[int(len(edges) * 0.95)] if edges else None

    def wrapped(l: Line | None) -> bool:     # line ran to the right margin -> continues below
        return bool(l and margin and l.x1 is not None and not l.rsegs and l.x1 >= margin * 0.93)

    def is_heading(l: Line) -> bool:
        if l.bullet:
            return False
        words = len(l.text.split())
        if _is_section(l.text) and not l.rsegs:
            return True
        return (l.heading and words <= 5 and not l.rsegs) or (
            words <= 4 and not l.rsegs and l.text.isupper() and (l.bold or l.size > body * 1.08))

    i = 0
    head: list[Line] = []
    while i < len(lines) and (i == 0 or not is_heading(lines[i])) and not (_is_section(lines[i].text) and i > 0):
        head.append(lines[i]); i += 1
    if head:
        biggest = max(head, key=lambda l: l.size)
        r.name = biggest.text
        for l in head:
            if l is biggest:
                continue
            item: list[Seg] = []
            for s in l.segs + l.rsegs:                   # split contact line on | • separators
                parts = re.split(r"\s+[|•·◦]\s+|\s{2,}", s.text) if s.uri is None else [s.text]
                for k, part in enumerate(parts):
                    if k:
                        if item:
                            r.contact.append(item)
                        item = []
                    if part.strip() in SEPARATORS or not part.strip():
                        if part.strip() and item:
                            r.contact.append(item); item = []
                        continue
                    item.append(Seg(part.strip(), s.bold, s.italic, s.uri, s.sp if k == 0 else False))
            if item:
                r.contact.append(item)
    else:
        r.warnings.append("Couldn't find your name/contact header - add it in the .tex.")

    sec: Section | None = None
    prev: Line | None = None
    target: Line | None = None    # the bullet/paragraph that a wrapped line would continue
    for l in lines[i:]:
        last, prev = prev, l
        if target is not None and not l.bullet and not l.rsegs and not is_heading(l) and (
                wrapped(last) or l.text[:1].islower()
                or (target.bullet and abs(l.x0 - target.x0) < 3)):   # same indent as bullet text
            _append(target, l)
            continue
        target = None
        if is_heading(l):
            sec = Section(l.text.strip(":").title() if l.text.isupper() else l.text.strip(":"))
            r.sections.append(sec)
            continue
        if sec is None:
            continue
        if any(k in sec.title.lower() for k in SKILL_SECTIONS):
            t = l.text + (" " + l.right if l.right else "")
            label, sep, items = t.partition(":")
            if sep and len(label.split()) <= 5:
                sec.skills.append((label.strip(), items.strip()))
            elif sec.skills and not l.bullet and not l.bold:
                lab, it = sec.skills[-1]
                sec.skills[-1] = (lab, f"{it} {t}".strip())
            else:
                sec.skills.append(("", t.strip()))
            continue
        entry = sec.entries[-1] if sec.entries else None
        if l.bullet:
            if entry is None:
                entry = Entry(); sec.entries.append(entry)
            entry.bullets.append(l)
            target = l
            continue
        plain_line = not l.bold and not l.rsegs and not l.italic
        long_line = len(l.text.split()) > 6
        if plain_line and long_line and entry is not None and entry.heads:
            entry.bullets.append(l)              # bullet list without visible bullet glyphs
            target = l
            continue
        if plain_line and long_line:
            if not sec.entries:
                sec.paragraphs.append(l)
            else:
                sec.entries.append(Entry(bullets=[l]))
            target = l
            continue
        if entry is None or entry.bullets or len(entry.heads) >= 2:
            entry = Entry(); sec.entries.append(entry)
        entry.heads.append(l)
    if not r.sections:
        r.warnings.append("No section headings recognised (Education, Projects, Skills...). "
                          "Check the converted .tex carefully.")
    return r


# ---------------------------------------------------------------- render

TEMPLATE = (Path(__file__).parent / "data" / "jake_preamble.tex")


def _contact_tex(item: list[Seg]) -> str:
    if any(s.uri for s in item):
        uri = next(s.uri for s in item if s.uri)
        return f"\\href{{{url_escape(uri)}}}{{\\underline{{{tex_escape(plain(item))}}}}}"
    return linkify(plain(item))


# Progressively tighter layouts, used to match the original's page count.
DENSITY = [
    "",
    "\n% compact (auto-fit)\n\\linespread{0.97}",
    "\n% compact (auto-fit)\n\\addtolength{\\topmargin}{-0.15in}\\addtolength{\\textheight}{0.3in}"
    "\n\\addtolength{\\oddsidemargin}{-0.1in}\\addtolength{\\evensidemargin}{-0.1in}"
    "\\addtolength{\\textwidth}{0.2in}\n\\linespread{0.95}",
    "\n% compact (auto-fit)\n\\addtolength{\\topmargin}{-0.2in}\\addtolength{\\textheight}{0.4in}"
    "\n\\addtolength{\\oddsidemargin}{-0.15in}\\addtolength{\\evensidemargin}{-0.15in}"
    "\\addtolength{\\textwidth}{0.3in}\n\\linespread{0.93}",
]


def _preamble(level: int, paper: str) -> str:
    pre = TEMPLATE.read_text(encoding="utf-8").rstrip()
    if level >= 1:
        pre = pre.replace("11pt]{article}", "10pt]{article}")
    pre = pre.replace("letterpaper", paper)
    return pre + DENSITY[min(level, len(DENSITY) - 1)]


def render(r: Resume, level: int = 0, paper: str = "letterpaper") -> str:
    out = [_preamble(level, paper), "", "\\begin{document}", "",
           "\\begin{center}",
           f"    \\textbf{{\\Huge \\scshape {tex_escape(r.name or 'Your Name')}}} \\\\ \\vspace{{1pt}}"]
    if r.contact:
        out.append("    \\small " + " $|$\n    ".join(_contact_tex(c) for c in r.contact))
    out += ["\\end{center}", ""]
    for s in r.sections:
        out.append(f"\\section{{{tex_escape(s.title)}}}")
        if s.skills:
            out += [" \\begin{itemize}[leftmargin=0.15in, label={}]", "    \\small{\\item{"]
            rows = [f"     \\textbf{{{tex_escape(lab or 'Skills')}}}{{: {tex_escape(it)}}}" for lab, it in s.skills]
            out.append(" \\\\\n".join(rows))
            out += ["    }}", " \\end{itemize}", ""]
            continue
        for p in s.paragraphs:
            out += [" \\begin{itemize}[leftmargin=0.15in, label={}]",
                    f"    \\resumeItem{{{rich(p.segs)}}}", " \\end{itemize}"]
        if s.entries:
            open_sub = False      # bullets with no heading must NOT sit inside the heading list,
            for e in s.entries:   # or LaTeX fails with "perhaps a missing \item"
                h = e.heads
                if h and not open_sub:
                    out.append("  \\resumeSubHeadingListStart")
                    open_sub = True
                elif not h and open_sub:
                    out.append("  \\resumeSubHeadingListEnd")
                    open_sub = False
                if len(h) >= 2:
                    out += ["    \\resumeSubheading",
                            f"      {{{rich(h[0].segs, bold_ok=False)}}}{{{rich(h[0].rsegs)}}}",
                            f"      {{{rich(h[1].segs)}}}{{{rich(h[1].rsegs)}}}"]
                elif len(h) == 1:
                    out.append(f"    \\resumeProjectHeading{{{rich(h[0].segs)}}}{{{rich(h[0].rsegs)}}}")
                if e.bullets:
                    start, end = (("      \\resumeItemListStart", "      \\resumeItemListEnd") if h else
                                  ("    \\resumeBulletListStart", "    \\resumeBulletListEnd"))
                    out.append(start)
                    out += [f"        \\resumeItem{{{rich(b.segs)}}}" for b in e.bullets]
                    out.append(end)
            if open_sub:
                out.append("  \\resumeSubHeadingListEnd")
        out.append("")
    out.append("\\end{document}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- entry point

def convert(data: bytes, filename: str) -> tuple[str, list[str]]:
    """Return (tex, warnings) for a .pdf or .docx resume."""
    ext = Path(filename).suffix.lower()
    target_pages, paper = None, "letterpaper"
    if ext == ".pdf":
        lines = read_pdf(data)
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                target_pages = len(pdf.pages)
                w, h = pdf.pages[0].width, pdf.pages[0].height
                paper = "a4paper" if abs(h - 842) < 10 else "letterpaper"
        except Exception:
            pass
    elif ext == ".docx":
        lines = read_docx(data)
    elif ext == ".doc":
        raise ValueError("Old .doc files aren't supported. In Word: File → Save As → .docx, then upload that.")
    else:
        raise ValueError(f"Unsupported file type: {ext}")
    r = structure(lines)
    tex = render(r, 0, paper)
    if target_pages:                       # auto-fit to the original page count when we can compile
        from .compile import available, compile_tex
        if available():
            for level in range(len(DENSITY)):
                tex = render(r, level, paper)
                c = compile_tex(tex)
                if c["ok"] and c["pages"] <= target_pages:
                    break
            else:
                r.warnings.append(f"Couldn't fit the converted resume into {target_pages} page(s) "
                                  "even with a compact layout - trim a bullet or two.")
    return tex, r.warnings
