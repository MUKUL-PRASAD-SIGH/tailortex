"""Resume Tailor - tailor a LaTeX / PDF / Word resume to any job description.

Run locally:  streamlit run app.py
"""
import hashlib
import re

import streamlit as st

from tailor import LLM, tailor
from tailor.compile import available as latex_available, compile_tex, render_pages
from tailor.convert import convert
from tailor.embed import backend
from tailor.engine import ai_view, generate_bank
from tailor.hybrid import plan
from tailor.latex_parser import extract_segments, to_plain, with_bank
from tailor.llm import DEFAULT_BASE_URL, DEFAULT_MODELS

st.set_page_config(page_title="Resume Tailor", page_icon="📄", layout="wide")


@st.cache_resource(show_spinner="Loading the matching model (first run only)…")
def _warm_model() -> str:
    return backend()


@st.cache_data(show_spinner=False, max_entries=30)
def _build_pdf(tex: str) -> dict:
    """Compile once per exact .tex and render preview images."""
    res = compile_tex(tex)
    if res["ok"]:
        res["images"] = render_pages(res["pdf"])
    return res


@st.cache_data(show_spinner="Converting your resume to LaTeX…", max_entries=20)
def _convert(data: bytes, name: str):
    return convert(data, name)


def _llm_settings(key_prefix: str):
    """Provider / key / model inputs, shared by the two AI-powered options."""
    k1, k2, k3 = st.columns([1, 2, 1])
    provider = k1.selectbox("Provider", ["gemini", "anthropic", "openai"], key=f"{key_prefix}_prov",
                            format_func={"gemini": "Google Gemini", "anthropic": "Anthropic Claude",
                                         "openai": "OpenAI-compatible (Groq…)"}.get)
    key = k2.text_input("API key", type="password", key=f"{key_prefix}_key",
                        help="Gemini keys are free at aistudio.google.com/apikey. Never stored.")
    model = k3.text_input("Model", DEFAULT_MODELS[provider], key=f"{key_prefix}_model")
    base_url = st.text_input("Base URL", DEFAULT_BASE_URL, key=f"{key_prefix}_url") if provider == "openai" else None
    return (LLM(provider, key, model, base_url) if key else None)


# =============================================================== header & inputs
st.title("📄 Resume Tailor")
st.caption("Upload your resume (.tex, .pdf or .docx), paste a job description, pick how to tailor it, "
           "review every change, and download a tailored .tex or PDF.")

c1, c2 = st.columns(2)
with c1:
    up = st.file_uploader("Your resume (.tex, .pdf or .docx)", type=["tex", "pdf", "docx", "doc"])
    tex = ""
    if up and up.name.lower().endswith(".tex"):
        tex = up.getvalue().decode("utf-8", errors="replace")
    elif up:
        try:
            tex, conv_warnings = _convert(up.getvalue(), up.name)
            st.success("Converted to LaTeX. Your text, bold and links are kept; the layout is Jake's "
                       "ATS-friendly template. **Made your resume in Overleaf? Upload that .tex instead "
                       "to keep your exact design.**")
            for w in conv_warnings:
                st.warning(w)
            st.download_button("⬇️ Download converted .tex", tex, up.name.rsplit(".", 1)[0] + ".tex", "text/x-tex")
            if latex_available():
                with st.expander("👁️ Preview the converted resume"):
                    pv = _build_pdf(tex)
                    if pv["ok"]:
                        for img in pv["images"]:
                            st.image(img, width="stretch")
                    else:
                        st.error(pv["error"])
        except Exception as e:
            st.error(f"Couldn't convert this file: {e}")
    else:
        tex = st.text_area("…or paste your .tex", height=230)
with c2:
    jd = st.text_area("Job description", height=300, placeholder="Paste the full JD here")

# a bullet bank built in this session replaces the uploaded .tex as the master
src_hash = hashlib.sha1(tex.encode()).hexdigest() if tex else ""
if st.session_state.get("bank_src") != src_hash:
    st.session_state.pop("bank_tex", None)
master = st.session_state.get("bank_tex") or tex

st.divider()
MODES = {
    "free": "🆓 Free tailoring",
    "bank": "✍️ Build my bullet bank",
    "ai": "🤖 AI rewrite (your API key)",
}
mode = st.radio("How should we tailor it?", list(MODES), format_func=MODES.get, horizontal=True)
st.caption({
    "free": "No key, nothing leaves this server. Matches the JD's wording, reorders skills and bullets, "
            "and picks the best of your alternate wordings (bullet bank). Small but 100% safe changes.",
    "bank": "Write 2-3 alternate wordings for each bullet once (or let AI suggest them), then free tailoring "
            "picks the best one for every JD. Bigger changes, still free and honest after setup.",
    "ai": "An AI model rewrites your bullets for this JD. Biggest changes. Your bullets and the JD are sent "
          "to the provider you choose. Guardrails block invented numbers, tools and skills.",
}[mode])
if st.session_state.get("bank_tex") and mode != "bank":
    n = sum(len(s.variants) for s in extract_segments(master))
    st.info(f"Using the bullet bank you built ({n} alternate wordings).")

# =============================================================== mode: free
if mode == "free":
    with st.expander("⚙️ What free tailoring may change", expanded=False):
        o1, o2 = st.columns(2)
        use_variants = o1.toggle("Pick best wording from my bullet bank", True)
        use_wording = o1.toggle("Match JD spelling & expand abbreviations", True)
        reorder_skills = o2.toggle("Put JD skills first", True)
        reorder_bullets = o2.toggle("Put most relevant bullets first", True)
        hide_weak = o2.toggle("Hide a project's least relevant bullet", False,
                              help="Comments it out (stays in your .tex). Never hides bullets with numbers.")
        st.caption("Matching engine: " + ("🧠 semantic embeddings (MiniLM)" if _warm_model() == "embeddings"
                                           else "🔤 keyword similarity"))
    if st.button("✨ Tailor my resume", type="primary", disabled=not (master and jd)):
        try:
            st.session_state.r = plan(master, jd, reorder_bullets, reorder_skills, hide_weak,
                                      use_variants, use_wording)
            st.session_state.r_mode = "free"
            st.session_state.pop("show_preview", None)
        except Exception as e:
            st.error(f"{type(e).__name__}: {e}")
    if master and not any(s.variants for s in extract_segments(master) if s.kind == "bullet"):
        st.caption("💡 Your resume has no bullet bank yet, so free tailoring can only make small changes. "
                   "Pick **✍️ Build my bullet bank** above to unlock bigger ones.")

# =============================================================== mode: bullet bank
elif mode == "bank":
    if not tex:
        st.info("Upload your resume first.")
        st.stop()
    bullets = [s for s in extract_segments(master) if s.kind == "bullet"]
    if not bullets:
        st.warning("No \\resumeItem / \\item bullets found in this resume.")
        st.stop()
    with st.expander("🤖 Suggest wordings with AI (optional)", expanded=False):
        st.caption("AI drafts 2-3 alternatives per bullet for your target roles. Suggestions that add "
                   "tools, numbers or claims not in the bullet are thrown away automatically.")
        llm = _llm_settings("bank")
        roles = st.text_input("Target roles", "Software Engineer (backend), ML / AI Engineer, Data Scientist")
        if st.button("Suggest wordings", disabled=llm is None):
            try:
                with st.spinner("Writing alternatives…"):
                    bank, log = generate_bank(master, llm, roles, jd)
                for s in bullets:
                    if s.id in bank:
                        existing = st.session_state.get(f"alt_{src_hash}_{s.id}", "\n".join(s.variants))
                        merged = [a for a in existing.splitlines() if a.strip()] + bank[s.id]
                        st.session_state[f"alt_{src_hash}_{s.id}"] = "\n".join(dict.fromkeys(merged))
                st.success(f"Added suggestions for {len(bank)} bullet(s). Edit or delete any you don't like below.")
                if log:
                    with st.expander(f"🛡️ {len(log)} suggestion(s) blocked by guardrails"):
                        st.write("\n".join(f"- {l}" for l in log))
            except Exception as e:
                st.error(f"{type(e).__name__}: {e}")

    st.markdown("**Write alternate wordings, one per line.** Same facts, different emphasis "
                "(e.g. one for backend roles, one for ML roles). LaTeX is fine (`\\textbf{}`, `\\%`).")
    banks: dict[str, list[str]] = {}
    for s in bullets:
        with st.container(border=True):
            st.caption(" › ".join(x for x in [s.section, s.context[:60]] if x))
            st.markdown(to_plain(s.text))
            k = f"alt_{src_hash}_{s.id}"
            if k not in st.session_state:
                st.session_state[k] = "\n".join(s.variants)
            val = st.text_area("Alternates", key=k, height=80, label_visibility="collapsed",
                               placeholder="Alternate wording 1\nAlternate wording 2")
            banks[s.id] = [l for l in val.splitlines() if l.strip()]
    banked = with_bank(tex, banks)
    total = sum(len(v) for v in banks.values())
    b1, b2 = st.columns(2)
    b1.download_button(f"⬇️ Download master .tex with bank ({total} alternates)", banked,
                       "resume_master.tex", "text/x-tex",
                       help="Keep this as your master resume - next time just upload it.")
    if b2.button("✅ Use this bank and tailor", type="primary", disabled=not (jd and total)):
        st.session_state.bank_tex, st.session_state.bank_src = banked, src_hash
        st.session_state.r = plan(banked, jd)
        st.session_state.r_mode = "free"
        st.session_state.pop("show_preview", None)
    if not jd:
        b2.caption("Paste a job description above to tailor.")

# =============================================================== mode: AI
else:
    llm = _llm_settings("ai")
    extra = st.text_input("Skills you genuinely have but aren't on this resume (optional, comma-separated)")
    if st.button("🤖 Rewrite for this JD", type="primary", disabled=not (master and jd and llm)):
        try:
            with st.spinner("Rewriting…"):
                st.session_state.r = ai_view(tailor(master, jd, llm, extra.split(",")))
            st.session_state.r_mode = "ai"
            st.session_state.pop("show_preview", None)
        except Exception as e:
            st.error(f"{type(e).__name__}: {e}")

# =============================================================== shared: review / preview / download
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
    st.caption("Only add a missing keyword if it's genuinely true for you.")
if getattr(r, "notes", ""):
    st.info(r.notes)
if getattr(r, "blocked", None):
    with st.expander(f"🛡️ {len(r.blocked)} AI rewrite(s) blocked by guardrails"):
        for where, text, warns in r.blocked:
            st.markdown(f"**{where}**  \n{text}  \n_{'; '.join(warns)}_")

ICON = {"variant": "🔁 Your alternate wording", "wording": "✏️ JD wording", "ai": "🤖 AI rewrite",
        "skills-order": "🧰 Skills order", "bullet-order": "↕️ Bullet order", "hide": "🙈 Hide bullet"}
st.subheader("Review changes")
if not r.changes:
    st.info("Nothing to change for this JD. Build a bullet bank or try the AI rewrite for bigger changes.")
accepted = set()
for c in r.changes:
    with st.container(border=True):
        st.markdown(f"**{ICON.get(c.kind, c.kind)}** · {c.where}")
        a, b = st.columns(2)
        a.caption("Before"); a.code(c.before, language="latex", wrap_lines=True)
        b.caption("After"); b.code(c.after, language="latex", wrap_lines=True)
        st.caption("Why: " + c.why)
        if st.checkbox("Use this change", c.kind != "hide", key=f"ok_{st.session_state.get('r_mode')}_{c.key}"):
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
        after_c, before_c = _build_pdf(final_tex), _build_pdf(r.tex)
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

st.caption("Nothing you upload is stored. It's processed in memory and discarded.")
