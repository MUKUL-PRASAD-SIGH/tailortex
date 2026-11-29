from pathlib import Path

import pytest

from tailor.compile import available, compile_tex
from tailor.convert import convert, tex_escape
from tailor.hybrid import plan
from tailor.latex_parser import extract_segments

FIX = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent
JD = "Data Science intern: Python, SQL, ETL pipelines, machine learning models, Docker, AWS."


def _check_word_resume(tex: str):
    assert "\\scshape Priya Sharma" in tex
    assert "\\href{mailto:priya.sharma@gmail.com}" in tex
    for sec in ["Summary", "Education", "Experience", "Projects", "Technical Skills"]:
        assert f"\\section{{{sec}}}" in tex, sec
    assert "{Aug 2023 -- May 2027}" in tex and "{Bengaluru}" in tex
    assert "\\resumeItem{Trained an XGBoost churn model with 87\\% recall; presented results to the product team}" in tex
    assert "\\textbf{Languages}{: Python, C++, SQL, JavaScript}" in tex
    segs = extract_segments(tex)
    assert sum(s.kind == "bullet" for s in segs) == 4 and sum(s.kind == "skills" for s in segs) == 2


def test_docx():
    tex, warns = convert((FIX / "word_resume.docx").read_bytes(), "r.docx")
    assert not warns
    _check_word_resume(tex)


def test_pdf_exported_from_word():
    tex, warns = convert((FIX / "word_resume.pdf").read_bytes(), "r.pdf")
    assert not warns
    _check_word_resume(tex)


def test_latex_pdf_round_trip():
    if not available():
        pytest.skip("pdflatex not installed")
    pdf = compile_tex((ROOT / "samples" / "resume.tex").read_text())["pdf"]
    tex, _ = convert(pdf, "r.pdf")
    assert "\\resumeProjectHeading{\\textbf{DataPilot} $|$ \\emph{Python, Pandas, Streamlit, Gemini API}}{2026}" in tex
    assert "{B.E. in CSE (AI \\& ML), CGPA: 8.5}{2024 -- 2028}" in tex
    assert len(extract_segments(tex)) == 9


def test_convert_then_tailor_then_compile():
    tex, _ = convert((FIX / "word_resume.pdf").read_bytes(), "r.pdf")
    r = plan(tex, JD)
    out = r.build()
    assert r.after["score"] >= r.before["score"]
    if available():
        c = compile_tex(out)
        assert c["ok"] and c["pages"] == 1, c["error"]


def test_escape_and_unsupported():
    assert tex_escape("R&D 50% #1 $5 a_b ~x") == "R\\&D 50\\% \\#1 \\$5 a\\_b \\textasciitilde{}x"
    with pytest.raises(ValueError, match="Save As"):
        convert(b"", "old.doc")


def test_scanned_pdf_warns():
    if not available():
        pytest.skip("pdflatex not installed")
    img_only = compile_tex("\\documentclass{article}\\pagestyle{empty}\\begin{document}"
                           "\\rule{3cm}{3cm}\\end{document}")["pdf"]
    _, warns = convert(img_only, "scan.pdf")
    assert any("scanned" in w for w in warns)


@pytest.mark.parametrize("name", ["word_resume_bullets_only.docx", "word_resume_bullets_only.pdf"])
def test_bullet_only_sections_compile(name):
    """Achievements/Certifications with only bullets used to break LaTeX ('missing \\item')."""
    tex, _ = convert((FIX / name).read_bytes(), name)
    assert "\\section{Achievements}" in tex
    ach = tex[tex.index("\\section{Achievements}"):tex.index("\\section{Certifications}")]
    assert "\\resumeSubHeadingListStart" not in ach and ach.count("\\resumeItem{") == 2
    if available():
        for version in (tex, plan(tex, JD, hide_weak=True).build()):
            c = compile_tex(version)
            assert c["ok"], c["error"]
