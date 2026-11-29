"""Convert a PDF or Word (.docx) resume into a LaTeX resume (Jake's template),
so it can be tailored like any .tex. Free, local, no AI.

Pipeline:  file -> Lines (text + bold/italic/size/indent + right column)
                -> Resume structure (header, sections, entries, bullets, skills)
                -> .tex
Conversion is best-effort: always review the result (e.g. in Overleaf) once.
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
class Line:
    text: str
    right: str = ""          # right-aligned part (dates, locations)
    bold: bool = False
    italic: bool = False
    size: float = 10.0
    x0: float = 0.0
    bullet: bool = False
    heading: bool = False    # explicit heading style (docx)
    x1: float | None = None  # right edge of the text (PDF only; used to detect wrapped lines)


@dataclass
class Entry:
    heads: list[tuple[str, str, bool, bool]] = field(default_factory=list)  # (left, right, bold, italic)
    bullets: list[str] = field(default_factory=list)


@dataclass
class Section:
    title: str
    entries: list[Entry] = field(default_factory=list)
    skills: list[tuple[str, str]] = field(default_factory=list)
    paragraphs: list[str] = field(default_factory=list)


@dataclass
class Resume:
    name: str = ""
    contact: list[str] = field(default_factory=list)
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
}
SKILL_SECTIONS = ("skill", "competenc")
BULLET_CHARS = "•●▪■◦‣∙·○◆♦►▶➢✓✔-–—*"
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE_RE = re.compile(
    rf"((?:{MONTH}\s*)?(?:19|20)\d{{2}}\s*(?:[-–—]+|to)\s*(?:(?:{MONTH}\s*)?(?:19|20)\d{{2}}|Present|Current|Now|Ongoing|Till Date)"
    rf"|(?:Expected\s+)?(?:{MONTH}\s*)?(?:19|20)\d{{2}}|Present)\s*$", re.I)


def _is_section(text: str) -> bool:
    t = re.sub(r"[^a-z& ]", "", text.lower()).strip()
    return t in SECTION_WORDS


# ---------------------------------------------------------------- text cleanup

_MAP = {"–": "--", "—": "---", "‘": "`", "’": "'", "“": "``", "”": "''", "…": "...",
        "•": "", "→": "$\\rightarrow$", "×": "$\\times$", "≈": "$\\approx$", "₹": "Rs.", "€": "EUR"}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", "".join(ch for ch in text if ch == "\t" or unicodedata.category(ch)[0] != "C"
                                       and not ("" <= ch <= ""))).strip()


def tex_escape(text: str) -> str:
    text = text.replace("\\", "\\textbackslash{}")
    text = re.sub(r"([&%$#_{}])", r"\\\1", text)
    text = text.replace("~", "\\textasciitilde{}").replace("^", "\\textasciicircum{}")
    text = text.replace("\\textbackslash\\{\\}", "\\textbackslash{}")
    for k, v in _MAP.items():
        text = text.replace(k, v)
    # drop anything pdflatex can't typeset (icons, emoji, CJK) - keep Latin-1
    return "".join(ch for ch in text if ord(ch) < 256)


def linkify(text: str) -> str:
    """Escape a contact item and turn emails / URLs into \\href links."""
    t = text.strip()
    if re.fullmatch(r"[\w.+-]+@[\w-]+\.[\w.]+", t):
        return f"\\href{{mailto:{t}}}{{\\underline{{{tex_escape(t)}}}}}"
    if re.fullmatch(r"(https?://)?(www\.)?[\w-]+\.[a-z]{2,}(/\S*)?", t, re.I) and not re.fullmatch(r"[\d.]+", t):
        url = t if t.startswith("http") else "https://" + t
        safe_url = url.replace("%", "\\%").replace("#", "\\#")   # no backslashes inside f-string {} (Py<3.12)
        return f"\\href{{{safe_url}}}{{\\underline{{{tex_escape(t)}}}}}"
    return tex_escape(t)


# ---------------------------------------------------------------- PDF reading

def _is_bold(font: str) -> bool:
    f = font.lower()
    return any(k in f for k in ("bold", "black", "heavy", "semibold", "demi", "cmbx"))


def _is_italic(font: str) -> bool:
    f = font.lower()
    return any(k in f for k in ("italic", "oblique", "cmti", "cmbxti", "-it", ",i"))


def read_pdf(data: bytes) -> list[Line]:
    import pdfplumber
    lines: list[Line] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            words = page.extract_words(extra_attrs=["fontname", "size"], keep_blank_chars=False)
            if not words:
                continue
            words.sort(key=lambda w: (round(w["top"]), w["x0"]))
            rows: list[list[dict]] = []
            for w in words:                       # group into rows (bullets sit ~2pt off baseline)
                if rows and abs(w["top"] - rows[-1][0]["top"]) <= 3.5:
                    rows[-1].append(w)
                else:
                    rows.append([w])
            width = page.width
            for row in rows:
                row.sort(key=lambda w: w["x0"])
                left, right, prev = [], [], None
                for w in row:                     # a big gap means a right-aligned column
                    if prev and w["x0"] - prev["x1"] > max(25, width * 0.06) and w["x0"] > width * 0.45:
                        right.append(w)
                    elif right:
                        right.append(w)
                    else:
                        left.append(w)
                    prev = w
                bullet = False
                first = left[0]["text"] if left else ""
                is_glyph = len(first) == 1 and (first in BULLET_CHARS or "\ue000" <= first <= "\uf8ff"
                                                 or "symbol" in left[0]["fontname"].lower()
                                                 or "wingding" in left[0]["fontname"].lower())
                if left and is_glyph and len(left) > 1:
                    bullet = True
                    left = left[1:]
                elif left and left[0]["text"][0] in "•●▪■◦‣∙○◆♦►▶➢✓✔" :
                    bullet = True
                    left[0] = {**left[0], "text": left[0]["text"][1:]}
                body = [w for w in left if w["text"]] or left
                chars = body + right
                size = statistics.median(w["size"] for w in chars) if chars else 10
                bold = sum(_is_bold(w["fontname"]) for w in body) > len(body) / 2 if body else False
                italic = sum(_is_italic(w["fontname"]) for w in body) > len(body) / 2 if body else False
                lines.append(Line(clean(" ".join(w["text"] for w in body)), clean(" ".join(w["text"] for w in right)),
                                  bold, italic, size, body[0]["x0"] if body else 0, bullet,
                                  x1=body[-1]["x1"] if body else None))
    return [l for l in lines if l.text or l.right]


# ---------------------------------------------------------------- DOCX reading

def read_docx(data: bytes) -> list[Line]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(io.BytesIO(data))

    def para_line(p) -> Line | None:
        raw = p.text
        if not raw.strip():
            return None
        style = (p.style.name or "").lower() if p.style is not None else ""
        runs = [r for r in p.runs if r.text.strip()]
        bold = bool(runs) and sum(len(r.text) for r in runs if r.bold or (r.style and r.style.font.bold)) \
            > 0.6 * sum(len(r.text) for r in runs)
        if not runs and p.style is not None and p.style.font.bold:
            bold = True
        italic = bool(runs) and all(r.italic for r in runs)
        numbered = p._p.pPr is not None and p._p.pPr.numPr is not None
        bullet = numbered or "list" in style
        text = raw
        if text.strip()[:1] in "•●▪■◦‣∙·○◆♦►▶➢✓✔-–*" and len(text.strip()) > 2:
            bullet, text = True, text.strip()[1:]
        left, _, right = text.partition("\t")
        right = right.replace("\t", " ")
        sizes = [r.font.size.pt for r in runs if r.font.size]
        size = statistics.median(sizes) if sizes else (14 if "title" in style else 11)
        return Line(clean(left), clean(right), bold, italic, size, 0, bullet,
                    heading=style.startswith("heading"))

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
                    texts = [clean(c.text) for c in cells]
                    first = cells[0].paragraphs[0] if cells[0].paragraphs else None
                    l = para_line(first) if first is not None else None
                    if l is None and not any(texts):
                        continue
                    l = l or Line("")
                    l.text, l.right = texts[0], " ".join(t for t in texts[1:] if t)
                    out.append(l)
                else:
                    for c in cells:
                        for p in c.paragraphs:
                            if (l := para_line(p)):
                                out.append(l)
    return out


# ---------------------------------------------------------------- structure

def structure(lines: list[Line]) -> Resume:
    r = Resume()
    if not lines:
        r.warnings.append("No text found. Is this a scanned image PDF? Export it as a text PDF or .docx.")
        return r
    body = statistics.median([l.size for l in lines]) if lines else 10
    # split off a right column that is really part of the text on short-row PDFs
    for l in lines:
        if not l.right and not l.bullet and (m := DATE_RE.search(l.text)) and m.start() > 3:
            l.text, l.right = l.text[: m.start()].rstrip(" ,|-–"), m.group(1)

    def is_heading(l: Line) -> bool:
        if l.bullet:
            return False
        words = len(l.text.split())
        if _is_section(l.text) and not l.right:
            return True
        return l.heading and words <= 5 and not l.right or (
            words <= 4 and not l.right and l.text.isupper() and (l.bold or l.size > body * 1.08))

    edges = sorted(l.x1 for l in lines if l.x1 is not None and not l.right)
    margin = edges[int(len(edges) * 0.95)] if edges else None

    def wrapped(l: Line | None) -> bool:     # line ran to the right margin -> text continues below
        return bool(l and margin and l.x1 is not None and not l.right and l.x1 >= margin * 0.93)

    i = 0
    # header: everything before the first section heading
    head: list[Line] = []
    # the first line (your name) never counts as a section, even if it's big, bold and CAPS
    while i < len(lines) and (i == 0 or not is_heading(lines[i])) and not (_is_section(lines[i].text) and i > 0):
        head.append(lines[i]); i += 1
    if head:
        biggest = max(head, key=lambda l: l.size)
        r.name = biggest.text
        for l in head:
            if l is biggest:
                continue
            for part in re.split(r"\s*[|•·◦]\s*|\s{2,}|\t", " ".join([l.text, l.right])):
                if part.strip():
                    r.contact.append(part.strip())
    else:
        r.warnings.append("Couldn't find your name/contact header - add it in the .tex.")

    sec: Section | None = None
    prev: Line | None = None
    for l in lines[i:]:
        last, prev = prev, l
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
                lab, it = sec.skills[-1]               # wrapped continuation
                sec.skills[-1] = (lab, f"{it} {t}".strip())
            else:
                sec.skills.append(("", t.strip()))
            continue
        entry = sec.entries[-1] if sec.entries else None
        if l.bullet:
            if entry is None:
                entry = Entry(); sec.entries.append(entry)
            entry.bullets.append(l.text)
            continue
        plain = not l.bold and not l.right and not l.italic
        # wrapped continuation of the previous bullet / paragraph line
        if plain and (wrapped(last) or l.text[:1].islower()):
            if entry and entry.bullets and (not entry.heads or last is not None and not last.bold):
                entry.bullets[-1] += " " + l.text
                continue
            if sec.paragraphs and not sec.entries:
                sec.paragraphs[-1] += " " + l.text
                continue
        long_line = len(l.text.split()) > 6
        if plain and long_line and entry is not None and entry.heads:
            entry.bullets.append(l.text)       # bullet list without visible bullet glyphs
            continue
        if plain and long_line:                # summary / objective paragraph
            if not sec.entries:
                sec.paragraphs.append(l.text)
            else:
                sec.entries.append(Entry(bullets=[l.text]))
            continue
        # entry heading line
        if entry is None or entry.bullets or len(entry.heads) >= 2:
            entry = Entry(); sec.entries.append(entry)
        entry.heads.append((l.text, l.right, l.bold, l.italic))
    if not r.sections:
        r.warnings.append("No section headings recognised (Education, Projects, Skills...). "
                          "Check the converted .tex carefully.")
    return r


# ---------------------------------------------------------------- render

TEMPLATE = (Path(__file__).parent / "data" / "jake_preamble.tex")


def _fmt_head(text: str, bold: bool, italic: bool) -> str:
    if "|" in text:                                  # "DataPilot | Python, Pandas"
        a, _, b = text.partition("|")
        return f"\\textbf{{{tex_escape(a.strip())}}} $|$ \\emph{{{tex_escape(b.strip())}}}"
    t = tex_escape(text)
    return f"\\textbf{{{t}}}" if bold else (f"\\emph{{{t}}}" if italic else t)


def render(r: Resume) -> str:
    out = [TEMPLATE.read_text(encoding="utf-8").rstrip(), "", "\\begin{document}", "",
           "\\begin{center}",
           f"    \\textbf{{\\Huge \\scshape {tex_escape(r.name or 'Your Name')}}} \\\\ \\vspace{{1pt}}"]
    if r.contact:
        out.append("    \\small " + " $|$\n    ".join(linkify(c) for c in r.contact))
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
                    f"    \\resumeItem{{{tex_escape(p)}}}", " \\end{itemize}"]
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
                            f"      {{{tex_escape(h[0][0])}}}{{{tex_escape(h[0][1])}}}",
                            f"      {{{tex_escape(h[1][0])}}}{{{tex_escape(h[1][1])}}}"]
                elif len(h) == 1:
                    out.append(f"    \\resumeProjectHeading{{{_fmt_head(h[0][0], h[0][2], h[0][3])}}}"
                               f"{{{tex_escape(h[0][1])}}}")
                if e.bullets:
                    out.append("      \\resumeItemListStart" if h else "    \\resumeItemListStart")
                    out += [f"        \\resumeItem{{{tex_escape(b)}}}" for b in e.bullets]
                    out.append("      \\resumeItemListEnd")
            if open_sub:
                out.append("  \\resumeSubHeadingListEnd")
        out.append("")
    out.append("\\end{document}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- entry point

def convert(data: bytes, filename: str) -> tuple[str, list[str]]:
    """Return (tex, warnings) for a .pdf or .docx resume."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        lines = read_pdf(data)
    elif ext == ".docx":
        lines = read_docx(data)
    elif ext == ".doc":
        raise ValueError("Old .doc files aren't supported. In Word: File → Save As → .docx, then upload that.")
    else:
        raise ValueError(f"Unsupported file type: {ext}")
    r = structure(lines)
    return render(r), r.warnings
