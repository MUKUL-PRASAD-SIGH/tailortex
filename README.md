# 📄 Resume Tailor

Upload your resume (**LaTeX, PDF or Word**), paste a job description, and download a `.tex` tailored to that JD.
**Free to run: no paid API, no key, and resumes never leave the server.** Your template,
layout and formatting stay byte-for-byte identical; only bullet text and skill lines change.

## Three ways to tailor (the user picks)

| Mode | What changes | Cost / privacy |
|---|---|---|
| **🆓 Free tailoring** | Switches terms to the JD's spelling (`NodeJS` → `Node.js`, `ML` → `Machine Learning (ML)`), puts JD skills first, orders bullets by relevance, and picks the best of your alternate wordings (bullet bank). | Free. Nothing leaves the server. |
| **✍️ Build my bullet bank** | An editor with a box under every bullet for 2-3 alternate wordings. Optional **Suggest with AI** fills them in; suggestions that add tools, numbers or claims are thrown away. Download it as your master `.tex`, then free tailoring picks the best wording for every JD. | Free after setup. AI suggestions use the user's own key, once. |
| **🤖 AI rewrite** | An AI model rewrites the bullets for this JD, with guardrails that block invented numbers, tools and skills. | User's own key (Gemini keys are free). Bullets + JD go to that provider. |

Every change is shown before/after with a reason and can be unticked. Then preview the result
(alone or side by side with the original), check the page count, and download `.tex` or **PDF**.

### How free tailoring works

- **Bullet bank:** alternate wordings live as `% ALT:` comments under each bullet. LaTeX ignores them.
- **Semantic matching:** a small local embedding model (all-MiniLM-L6-v2 via ONNX, ~90 MB, CPU) scores
  bullets and variants against the JD by meaning. Falls back to TF-IDF if the model is unavailable.
- **Rules:** spelling/abbreviation rules in `tailor/data/synonyms.json` (add your own).

### Don't have a LaTeX resume? Upload a PDF or .docx

The converter reads your PDF or Word file locally (no AI) and rebuilds it in Jake's ATS-friendly
LaTeX template. It keeps inline **bold**/italic, every clickable link (PDF link layer or Word
hyperlinks), right-aligned dates/awards/links, wrapped and hyphenated lines, and `Label: items` skill
lines, drops icon-font glyphs, and auto-tightens the layout to match the original page count.

**If your resume was made in LaTeX/Overleaf, upload the `.tex` instead** - that keeps your exact design.

Review the converted file once in Overleaf, fix anything it misread, and use that `.tex` as your
master from then on. Known limits:
- Two-column / sidebar layouts may come out in the wrong reading order.
- Scanned (image-only) PDFs have no text to read, so export a text PDF or .docx instead.
- Old `.doc` files: open them in Word and *Save As* `.docx`.
- Icons and emoji are dropped (pdflatex can't typeset them).

### Writing a bullet bank

```latex
\resumeItem{Made a chatbot that answers exam questions from textbook PDFs}
% ALT: Built a RAG pipeline with LangChain and ChromaDB over textbook PDFs
% ALT: Developed an NLP study assistant generating marks-sized answers
```

When a variant is chosen, your original wording is saved as an ALT line, so the output is still a complete bullet bank.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
# or the CLI:
python cli.py samples/resume.tex jd.txt -o resume_company.tex
```

The embedding model downloads automatically on first run (~90 MB). Install TeX Live to enable the
in-app compile/page-count check (`sudo apt install texlive-latex-extra texlive-fonts-recommended`).

## Deploy (free) on Streamlit Community Cloud

1. Push this folder to a **public** GitHub repo.
2. Go to share.streamlit.io and sign in with GitHub.
3. Click **Create app**, choose your repo, branch `main`, main file `app.py`.
4. Under **Advanced settings**, choose Python **3.11**. No secrets are needed.
5. Click **Deploy**. The first start downloads the ~90 MB matching model, then the app is live at
   `https://<your-name>-resume-tailor.streamlit.app`.

Updating is just `git push`; the app redeploys itself. Inactive apps go to sleep and wake on the next visit.

`packages.txt` tells Community Cloud to install TeX Live, which powers the **PDF preview and PDF download**.
This makes the first build slower (several minutes). If a build ever fails at the *apt* step (Streamlit's
package mirror has been flaky at times), delete `packages.txt` and push: the app still works, and the
preview button is replaced by a hint to compile in Overleaf.

**Self-hosting:** the `Dockerfile` runs the full version (including the PDF check) on any Docker host,
e.g. a free-tier VM or your own machine: `docker build -t resume-tailor . && docker run -p 7860:7860 resume-tailor`.

## Tests

```bash
pip install -r requirements-dev.txt
DISABLE_EMBEDDINGS=1 python -m pytest -q
```

GitHub Actions runs them on every push (`.github/workflows/tests.yml`).

## Project layout

```
app.py                    Streamlit UI
cli.py                    Command-line version
tailor/convert.py         PDF/.docx -> LaTeX converter (pdfplumber + python-docx)
tailor/data/jake_preamble.tex  Template used for converted resumes
tailor/latex_parser.py    Finds editable bullets/skills + % ALT variants; splices changes back in
tailor/hybrid.py          Free engine: rules + embeddings + bullet bank, accept/reject rebuild
tailor/embed.py           Local embedding model with TF-IDF fallback
tailor/ats.py             JD keyword extraction + match score
tailor/data/synonyms.json Editable spelling/abbreviation rules
tailor/engine.py          Optional LLM rewrite with anti-fabrication guardrails
tailor/llm.py             Gemini / Claude / OpenAI-compatible client (user's own key)
tailor/compile.py         pdflatex compile + page count
samples/resume.tex        Example resume (Jake's template) with a bullet bank
tests/fixtures/           Word resume + its PDF export, used by the converter tests
Dockerfile                Deployment image (TeX Live + pre-downloaded model)
```

## Privacy

Uploads are processed in memory and never stored or logged. The free engine makes no network calls.
The optional AI rewrite sends bullet text and the JD to the provider the user picks.

## Limitations

- The match score is a local keyword estimate, not any specific ATS vendor's score.
- Custom bullet macros (e.g. `\cvitem`) need one more pattern in `latex_parser.py`.
- Reordering and hiding need each bullet on its own line (standard in most templates).
