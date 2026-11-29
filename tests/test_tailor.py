import json
from pathlib import Path

from tailor import extract_segments, tailor, to_plain
from tailor.compile import available, compile_tex
from tailor.engine import sanitize

TEX = (Path(__file__).parent.parent / "samples" / "resume.tex").read_text()
JD = """We are hiring an AI/ML Engineer Intern. You will build RESTful APIs with FastAPI,
work on retrieval augmented generation (RAG) pipelines with LangChain and vector databases,
and use Python, SQL and Docker. Experience with Kubernetes and AWS is a plus.
Strong Python and machine learning fundamentals required. Python, RAG, FastAPI."""


class FakeLLM:
    """Returns a mix of good rewrites and deliberately bad ones."""
    def __init__(self, rewrites):
        self.rewrites = rewrites

    def complete(self, system, user):
        frags = json.loads(user)["FRAGMENTS TO REWRITE"]
        out = [{"id": f["id"], "text": self.rewrites.get(f["id"], f["text"])} for f in frags]
        return "```json\n" + json.dumps({"segments": out, "notes": "test"}) + "\n```"


def test_structure_untouched_outside_segments():
    segs = extract_segments(TEX)
    r = tailor(TEX, JD, FakeLLM({s.id: s.text + " ok" for s in segs if s.kind == "bullet"}))
    # Remove every segment region from both versions -> the rest must be byte-identical.
    def skeleton(tex, segments):
        out, last = [], 0
        for s in sorted(segments, key=lambda s: s.start):
            out.append(tex[last:s.start]); last = s.end
        out.append(tex[last:])
        return "".join(out)
    new_segs = extract_segments(r.tailored_tex)
    assert len(new_segs) == len(segs)
    assert skeleton(TEX, segs) == skeleton(r.tailored_tex, new_segs)


def test_guardrails():
    r = tailor(TEX, JD, FakeLLM({
        "s0": "Built a Python web app for natural-language Q&A over CSV data",      # fine
        "s1": "Used an LLM to cut analysis time by 85\\%",                           # new number
        "s2": "Deployed on Kubernetes and AWS",                                      # invented JD terms
        "s4": "Built RESTful APIs with FastAPI for upload, indexing & QA",           # fine, & needs escape
        "s3": "Made a chatbot \\includegraphics{x}",                                 # new command
        "s7": "Docker, Git, Kubernetes, Linux",                                      # invented skill
        "s5": "Python, SQL, Java, C, JavaScript, HTML/CSS",                          # reorder: fine
        "s8": "Pandas, NumPy {unbalanced",                                           # broken braces
    }))
    by = {s.id: s for s in r.segments}
    assert by["s0"].new_text and by["s5"].new_text
    assert by["s4"].new_text.endswith("indexing \\& QA")
    for bad in ["s1", "s2", "s3", "s7", "s8"]:
        assert by[bad].new_text is None and by[bad].warnings, bad
    assert r.rejected == 5


def test_extra_skills_unlock_terms():
    r = tailor(TEX, JD, FakeLLM({"s7": "Docker, Kubernetes, Git, Linux"}), extra_skills=["Kubernetes"])
    assert {s.id: s for s in r.segments}["s7"].new_text == "Docker, Kubernetes, Git, Linux"
    assert r.after["score"] > r.before["score"]


def test_sanitize():
    assert sanitize("**RAG** & 50% of C# in $O(n_1)$") == "\\textbf{RAG} \\& 50\\% of C\\# in $O(n_1)$"


def test_accept_subset():
    r = tailor(TEX, JD, FakeLLM({"s0": "Built a Python app for CSV Q&A", "s4": "Built RESTful APIs with FastAPI"}))
    only_s4 = r.build({"s4"})
    assert "Built RESTful APIs with FastAPI" in only_s4 and "CSV Q\\&A" not in only_s4


def test_compiles():
    if not available():
        return
    r = tailor(TEX, JD, FakeLLM({"s4": "Built RESTful APIs with FastAPI for upload, indexing & QA"}))
    c = compile_tex(r.tailored_tex)
    assert c["ok"] and c["pages"] == 1, c["error"]
