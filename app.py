"""Resume Tailor - free, private JD-based tailoring for LaTeX resumes.

Run locally:  streamlit run app.py
"""
import re

import streamlit as st

from tailor import LLM, tailor
from tailor.compile import available as latex_available, compile_tex, render_pages
from tailor.convert import convert
from tailor.embed import backend
from tailor.hybrid import plan
from tailor.llm import DEFAULT_BASE_URL, DEFAULT_MODELS

st.set_page_config(page_title="Resume Tailor", page_icon="📄", layout="wide")


@st.cache_resource(show_spinner="Loading the matching model (first run only)…")
def _warm_model() -> str:
    return backend()


st.title("📄 Resume Tailor")
st.caption("Tailors your LaTeX resume to a job description. Free, no API key, and your resume "
           "never leaves this server. Only bullet text and skill lines change. The template stays identical.")

with st.sidebar:
    st.header("What to change")
    use_variants = st.toggle("Pick best wording from my bullet bank", True,
                             help="Add '% ALT: other wording' lines under any \\resumeItem.")
    use_wording = st.toggle("Match JD spelling & expand abbreviations", True)
    reorder_skills = st.toggle("Put JD skills first", True)
    reorder_bullets = st.toggle("Put most relevant bullets first", True)
    hide_weak = st.toggle("Hide a project's least relevant bullet", False,
                          help="Comments it out (stays in your .tex). Never hides bullets with numbers.")
    mode = _warm_model()
    st.caption("Matching engine: " + ("🧠 semantic embeddings (MiniLM)" if mode == "embeddings"
                                       else "🔤 keyword similarity (embedding model unavailable)"))
    with st.expander("💡 How to write a bullet bank"):
        st.code("\\resumeItem{Made a chatbot that answers questions from PDFs}\n"
                "% ALT: Built a RAG pipeline with LangChain and ChromaDB over textbook PDFs\n"
                "% ALT: Developed an NLP study assistant that answers exam questions",
                language="latex")
        st.caption("LaTeX ignores % lines, so your resume compiles exactly as before.")

@st.cache_data(show_spinner=False, max_entries=30)
def _build_pdf(tex: str) -> dict:
    """Compile once per exact .tex and render preview images (cached, so ticking
    and unticking changes doesn't recompile the same version twice)."""
    res = compile_tex(tex)
    if res["ok"]:
        res["images"] = render_pages(res["pdf"])
    return res


@st.cache_data(show_spinner="Converting your resume to LaTeX…", max_entries=20)
def _convert(data: bytes, name: str):
    return convert(data, name)


c1, c2 = st.columns(2)
with c1:
    up = st.file_uploader("Your resume (.tex, .pdf or .docx)", type=["tex", "pdf", "docx", "doc"])
    tex = ""
    if up and up.name.lower().endswith(".tex"):
        tex = up.read().decode("utf-8", errors="replace")
    elif up:
        try:
            tex, conv_warnings = _convert(up.getvalue(), up.name)
            st.success("Converted to LaTeX (Jake's template, ATS-friendly). Check it once in Overleaf, "
                       "then use this .tex as your master from now on.")
            for w in conv_warnings:
                st.warning(w)
            st.download_button("⬇️ Download converted .tex", tex,
                               up.name.rsplit(".", 1)[0] + ".tex", "text/x-tex")
            with st.expander("Preview converted .tex"):
                st.code(tex, language="latex")
        except Exception as e:
            st.error(f"Couldn't convert this file: {e}")
    else:
        tex = st.text_area("…or paste your .tex", height=260)
with c2:
    jd = st.text_area("Job description", height=330, placeholder="Paste the full JD here")

if st.button("✨ Tailor my resume", type="primary", disabled=not (tex and jd)):
    try:
        st.session_state.r = plan(tex, jd, reorder_bullets, reorder_skills, hide_weak,
                                  use_variants, use_wording)
        st.session_state.pop("ai", None)
        st.session_state.pop("show_preview", None)
    except Exception as e:
        st.error(f"{type(e).__name__}: {e}")

r = st.session_state.get("r")
if not r:
    st.stop()

st.divider()
m1, m2, m3 = st.columns(3)
m1.metric("JD keyword match (before)", f"{r.before['score']}%")
m2.metric("JD keyword match (after)", f"{r.after['score']}%", f"{r.after['score'] - r.before['score']:+d}%")
m3.metric("Suggested changes", len(r.changes))
with st.expander("Keywords from the JD"):
    st.markdown("**On your resume:** " + (", ".join(r.after["matched"]) or "—"))
    st.markdown("**Missing:** " + (", ".join(r.after["missing"]) or "—"))
    st.caption("If you genuinely have a missing skill, add it to your resume or as an ALT wording. "
               "This tool never invents anything.")

ICON = {"variant": "🔁 Your alternate wording", "wording": "✏️ JD wording",
        "skills-order": "🧰 Skills order", "bullet-order": "↕️ Bullet order", "hide": "🙈 Hide bullet"}
st.subheader("Review changes")
if not r.changes:
    st.info("Your resume already lines up well with this JD. Add ALT wordings to give the tool more to work with.")
accepted = set()
for c in r.changes:
    with st.container(border=True):
        st.markdown(f"**{ICON.get(c.kind, c.kind)}** · {c.where}")
        a, b = st.columns(2)
        a.caption("Before"); a.code(c.before, language="latex", wrap_lines=True)
        b.caption("After"); b.code(c.after, language="latex", wrap_lines=True)
        st.caption("Why: " + c.why)
        if st.checkbox("Use this change", c.kind != "hide" or hide_weak, key=f"ok_{c.key}"):
            accepted.add(c.key)

final_tex = r.build(accepted)

st.subheader("Download")
tag = re.sub(r"\W+", "_", st.text_input("File name tag (e.g. company)", "tailored")).strip("_") or "tailored"
d1, d2 = st.columns(2)
d1.download_button("⬇️ Download .tex", final_tex, f"resume_{tag}.tex", "text/x-tex")
if latex_available():
    if d2.button("👁️ Preview & make PDF", type="primary"):
        st.session_state.show_preview = True
else:
    d2.caption("PDF preview needs LaTeX on the server. Paste the .tex into Overleaf instead.")

if st.session_state.get("show_preview") and latex_available():
    with st.spinner("Building PDF…"):
        after_c, before_c = _build_pdf(final_tex), _build_pdf(r.tex)   # cached per exact .tex
    if not after_c["ok"]:
        st.error("LaTeX couldn't compile this file:\n\n" + after_c["error"])
    else:
        same = after_c["pages"] == before_c.get("pages")
        (st.success if same else st.warning)(
            f"PDF ready: {after_c['pages']} page(s)" + ("" if same else
            f". Your original was {before_c.get('pages')} page(s), so untick a few longer changes."))
        if after_c.get("warnings"):
            with st.expander(f"⚠️ LaTeX reported {len(after_c['warnings'])} issue(s) in this .tex. "
                             "The PDF was still made (Overleaf does the same), but check these spots."):
                for w in after_c["warnings"]:
                    st.code(w, language=None, wrap_lines=True)
        st.download_button("⬇️ Download PDF", after_c["pdf"], f"resume_{tag}.pdf", "application/pdf",
                           type="primary")
        view = st.radio("Preview", ["Tailored", "Side by side with original"], horizontal=True,
                        label_visibility="collapsed")
        if view == "Tailored":
            for img in after_c["images"]:
                st.image(img, width="stretch")
        else:
            left, right = st.columns(2)
            left.caption("Original")
            right.caption("Tailored")
            for img in before_c.get("images", []):
                left.image(img, width="stretch")
            for img in after_c["images"]:
                right.image(img, width="stretch")

# ---------------- optional AI polish (user's own key) ----------------
with st.expander("🤖 Optional: AI rewrite with your own API key"):
    st.caption("Sends your bullets and the JD to the AI provider you choose. Off by default. "
               "The same guardrails apply: no invented numbers, tools or skills.")
    k1, k2, k3 = st.columns(3)
    provider = k1.selectbox("Provider", ["gemini", "anthropic", "openai"])
    key = k2.text_input("API key", type="password")
    model = k3.text_input("Model", DEFAULT_MODELS[provider])
    base_url = st.text_input("Base URL", DEFAULT_BASE_URL) if provider == "openai" else None
    extra = st.text_input("Extra skills you genuinely have (comma-separated)")
    if st.button("Run AI rewrite", disabled=not key):
        try:
            with st.spinner("Asking the model…"):
                st.session_state.ai = tailor(final_tex, jd, LLM(provider, key, model, base_url),
                                             extra.split(","))
        except Exception as e:
            st.error(f"{type(e).__name__}: {e}")
    ai = st.session_state.get("ai")
    if ai:
        st.metric("JD keyword match after AI", f"{ai.after['score']}%")
        for s in ai.segments:
            if s.new_text:
                st.markdown(f"- ~~{s.text}~~  \n  **{s.new_text}**")
            elif s.warnings:
                st.markdown(f"- 🛡️ blocked: {'; '.join(s.warnings)}")
        st.download_button("⬇️ Download AI-polished .tex", ai.tailored_tex, f"resume_{tag}_ai.tex")

st.caption("Nothing you upload is stored. It's processed in memory and discarded.")
