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
