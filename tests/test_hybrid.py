from pathlib import Path

from tailor.compile import available, compile_tex
from tailor.hybrid import apply_rules, load_rules, plan
from tailor.latex_parser import extract_segments, to_plain

TEX = (Path(__file__).parent.parent / "samples" / "resume.tex").read_text()
JD = """AI/ML Engineer Intern
- Build Retrieval-Augmented Generation pipelines using LangChain and vector databases.
- Develop RESTful APIs in FastAPI and services in Node.js.
- Strong Python, SQL and Machine Learning fundamentals. Docker is a plus.
- Write unit tests and deploy with Docker."""


def test_no_api_and_all_changes_are_local():
    r = plan(TEX, JD)
    kinds = {c.kind for c in r.changes}
    assert {"variant", "skills-order", "wording"} <= kinds, kinds
    out = r.build()
    assert out.count("\\resumeItem{") == TEX.count("\\resumeItem{")
    assert out[: out.find("\\begin{document}")] == TEX[: TEX.find("\\begin{document}")]  # preamble identical


def test_bullet_bank_picks_rag_variant():
    r = plan(TEX, JD)
    out = r.build()
    assert "\\resumeItem{Built a RAG pipeline with LangChain and ChromaDB" in out


def test_wording_rules():
    rules = load_rules()
    t, why = apply_rules("REST API endpoints with NodeJS and ML \\href{https://ml.io}{ML}", JD,
                         "", rules, set())
    assert "RESTful API endpoints" in t and "Node.js" in t
    assert t.count("Machine Learning (ML)") == 1          # first occurrence only
    assert "\\href{https://ml.io}" in t                    # URLs untouched
    t2, _ = apply_rules("Used React and Reactive streams", "We use React.js", "", rules, set())
    assert t2 == "Used React.js and Reactive streams"


def test_skills_jd_first():
    r = plan(TEX, JD)
    langs = next(s for s in r.segments if s.label == "Languages")
    assert langs.new_text.startswith("Python, SQL")


def test_accept_reject_and_hide():
    r = plan(TEX, JD, hide_weak=True)
    assert r.build(set()) == TEX                           # reject everything -> identical
    for c in r.changes:
        out = r.build({c.key})
        assert len(extract_segments(out)) >= len(r.segments) - 1


def test_reorder_moves_lines_with_alts():
    r = plan(TEX, JD)
    out = r.build()
    for s in extract_segments(out):                        # ALT lines still parse under their bullet
        for v in s.variants:
            assert v


def test_compiles_one_page():
    if not available():
        return
    r = plan(TEX, JD, hide_weak=True)
    c = compile_tex(r.build())
    assert c["ok"] and c["pages"] == 1, c["error"]


def test_original_wording_kept_in_bank_and_metrics_never_hidden():
    r = plan(TEX, JD, hide_weak=True)
    out = r.build()
    assert "% ALT: Made a chatbot that answers exam questions" in out
    assert not any(c.kind == "hide" and "60" in c.before for c in r.changes)


def test_preview_images():
    if not available():
        return
    from tailor.compile import render_pages
    imgs = render_pages(compile_tex(plan(TEX, JD).build())["pdf"])
    assert len(imgs) == 1 and imgs[0][:8] == b"\x89PNG\r\n\x1a\n"


def test_recoverable_latex_errors_still_give_pdf():
    """Overleaf-style: a misplaced list still produces a PDF, with the issue reported."""
    if not available():
        return
    i = TEX.index("\\begin{document}")
    bad = TEX[:i] + TEX[i:].replace(
        "\\section{Projects}\n    \\resumeSubHeadingListStart",
        "\\section{Projects}\n    \\resumeSubHeadingListStart\n"
        "    \\resumeItemListStart \\resumeItem{Certifications: AWS} \\resumeItemListEnd", 1)
    c = compile_tex(bad)
    assert c["ok"] and c["pages"] == 1
    assert len(c["warnings"]) == 1 and "missing \\item" in c["warnings"][0] and "line 64" in c["warnings"][0]
    assert not compile_tex(TEX[:i] + "\\begin{document}\n\\begin{itemize}")["ok"]   # truly broken


def test_bullet_bank_write_and_ai_generation():
    import json
    from tailor.engine import generate_bank
    from tailor.latex_parser import with_bank

    segs = extract_segments(TEX)
    out = with_bank(TEX, {segs[0].id: ["Alt one", "Alt two"], segs[3].id: []})
    after = extract_segments(out)
    assert after[0].variants == ["Alt one", "Alt two"] and after[3].variants == []
    assert out[: out.index("\\begin{document}")] == TEX[: TEX.index("\\begin{document}")]

    class Fake:
        def complete(self, system, user):
            b = json.loads(user)["BULLETS"]
            return json.dumps({"bullets": [{"id": x["id"], "alts": [
                x["text"] + " for ML teams",                                   # ok
                "Deployed on Kubernetes " + x["text"],                          # invented tool
                "Improved results by 99\\%"]} for x in b]})                     # invented number
    bank, log = generate_bank(TEX, Fake(), "SDE, ML Engineer")
    assert all(len(v) == 1 and v[0].endswith("for ML teams") for v in bank.values())
    assert any("kubernetes" in l for l in log) and any("99" in l for l in log)
