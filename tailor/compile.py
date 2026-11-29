"""Optional: compile .tex with pdflatex to confirm it builds and count pages."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def available() -> bool:
    return shutil.which("pdflatex") is not None


FMT_DIR = Path(tempfile.gettempdir()) / "resume-tailor-fmt"


def _own_format() -> Path | None:
    """Some hosts (e.g. Streamlit Community Cloud) install TeX Live via apt but never build
    pdflatex.fmt, so pdflatex fails with "I can't find the format file". Build it once
    into a writable temp folder and point pdflatex at it."""
    fmt = FMT_DIR / "pdflatex.fmt"
    if fmt.exists():
        return fmt
    FMT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["pdflatex", "-ini", "-interaction=nonstopmode", "-jobname=pdflatex",
                        "-progname=pdflatex", "-etex", "pdflatex.ini"],
                       cwd=FMT_DIR, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    return fmt if fmt.exists() else None


def _run(d: str, timeout: int, fmt: Path | None):
    # No -halt-on-error: like Overleaf, keep going past recoverable errors and still
    # produce the PDF; the errors are reported back as warnings.
    cmd = ["pdflatex", "-interaction=nonstopmode", "-no-shell-escape"]
    if fmt:
        cmd.append(f"-fmt={fmt.with_suffix('')}")
    return subprocess.run(cmd + ["resume.tex"], cwd=d, capture_output=True, text=True, timeout=timeout)


def compile_tex(tex: str, timeout: int = 60) -> dict:
    """Returns {"ok", "pages", "pdf", "error", "warnings"}. ok=True whenever a PDF was produced,
    even if LaTeX reported recoverable errors (those go in "warnings")."""
    if not available():
        return {"ok": False, "pages": None, "pdf": None, "error": "pdflatex not installed"}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "resume.tex"
        p.write_text(tex, encoding="utf-8")
        try:
            fmt = FMT_DIR / "pdflatex.fmt"
            proc = _run(d, timeout, fmt if fmt.exists() else None)
            if "find the format file" in proc.stdout + proc.stderr:
                own = _own_format()
                if own is None:
                    return {"ok": False, "pages": None, "pdf": None,
                            "error": "LaTeX is installed but its pdflatex format is missing and "
                                     "couldn't be rebuilt on this server."}
                proc = _run(d, timeout, own)
        except subprocess.TimeoutExpired:
            return {"ok": False, "pages": None, "pdf": None, "error": "pdflatex timed out"}
        log = proc.stdout
        m = re.search(r"Output written on .*?\((\d+) pages?", log)
        pdf = Path(d) / "resume.pdf"
        if not pdf.exists() or not m:
            return {"ok": False, "pages": None, "pdf": None, "error": explain_error(log, tex),
                    "warnings": []}
        return {"ok": True, "pages": int(m.group(1)), "pdf": pdf.read_bytes(), "error": "",
                "warnings": all_errors(log, tex) if proc.returncode != 0 else []}


def all_errors(log: str, tex: str, limit: int = 5) -> list[str]:
    """Every distinct recoverable error, each explained with its .tex line."""
    out, seen = [], set()
    chunks = re.split(r"(?m)^(?=! )", log)
    for ch in chunks[1:]:
        if "Fatal error" in ch.splitlines()[0]:
            continue
        text = explain_error(ch, tex)
        if text in seen:                     # same error on the same line: list once
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def explain_error(log: str, tex: str) -> str:
    """First LaTeX error + the .tex line it happened on, so it's easy to find and fix."""
    lines = log.splitlines()
    msg = next((l for l in lines if l.startswith("!") and "Fatal error" not in l), "")
    m = re.search(r"^l\.(\d+)", log, re.M)
    if not msg:
        return log[-800:]
    out = msg
    if m:
        n = int(m.group(1))
        src = tex.splitlines()
        ctx = "\n".join(f"{i + 1:>4} | {src[i]}" for i in range(max(0, n - 3), min(len(src), n + 1)))
        out += f"\n\nAround line {n} of the .tex:\n{ctx}"
    hints = {
        "missing \\item": "A list started without an item - usually a heading list with only bullets inside.",
        "Undefined control sequence": "A command isn't defined - check spelling or a missing \\usepackage.",
        "Missing $ inserted": "A special character like _ or ^ needs a backslash (\\_).",
        "File `": "The template uses a LaTeX package that isn't installed on this server.",
    }
    for k, v in hints.items():
        if k.replace("\\\\", "\\") in msg:
            out += "\n\nHint: " + v
    return out


def render_pages(pdf: bytes, scale: float = 1.6, max_pages: int = 4) -> list[bytes]:
    """Render PDF pages to PNG images for an in-app preview (browsers often block
    embedded PDFs, images always work). Uses pypdfium2, which ships with pdfplumber."""
    import io

    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf)
    images = []
    try:
        for i in range(min(len(doc), max_pages)):
            buf = io.BytesIO()
            doc[i].render(scale=scale).to_pil().save(buf, format="PNG")
            images.append(buf.getvalue())
    finally:
        doc.close()
    return images
