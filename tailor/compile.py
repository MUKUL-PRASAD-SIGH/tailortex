"""Optional: compile .tex with pdflatex to confirm it builds and count pages."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def available() -> bool:
    return shutil.which("pdflatex") is not None


def compile_tex(tex: str, timeout: int = 60) -> dict:
    """Returns {"ok": bool, "pages": int|None, "pdf": bytes|None, "error": str}."""
    if not available():
        return {"ok": False, "pages": None, "pdf": None, "error": "pdflatex not installed"}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "resume.tex"
        p.write_text(tex, encoding="utf-8")
        try:
            proc = subprocess.run(
                ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape",
                 "resume.tex"], cwd=d, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "pages": None, "pdf": None, "error": "pdflatex timed out"}
        log = proc.stdout
        m = re.search(r"Output written on .*?\((\d+) pages?", log)
        pdf = Path(d) / "resume.pdf"
        if proc.returncode != 0 or not pdf.exists():
            err = "\n".join(l for l in log.splitlines() if l.startswith("!"))[:800]
            return {"ok": False, "pages": None, "pdf": None, "error": err or log[-800:]}
        return {"ok": True, "pages": int(m.group(1)) if m else None,
                "pdf": pdf.read_bytes(), "error": ""}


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
