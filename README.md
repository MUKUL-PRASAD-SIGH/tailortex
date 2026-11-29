# 📄 Resume Tailor

Upload your resume (**LaTeX, PDF or Word**), paste a job description, and download a `.tex` tailored to that JD.
**Free to run: no paid API, no key, and resumes never leave the server.** Your template,
layout and formatting stay byte-for-byte identical; only bullet text and skill lines change.

## How it works (hybrid engine, zero cost)

| Layer | What it does | Cost |
|---|---|---|
| **Bullet bank** | You write alternate wordings as `% ALT:` comments under any bullet. The app picks the best one for each JD. LaTeX ignores comments, so your resume still compiles as-is. | free |
| **Semantic matching** | A small local embedding model (all-MiniLM-L6-v2 via ONNX, ~90 MB, CPU) scores every bullet/variant against the JD by *meaning*, so "chatbot over PDFs" matches "RAG pipelines". Falls back to TF-IDF if the model is unavailable. | free |
| **Rules engine** | Switches terms to the JD's spelling (`NodeJS` → `Node.js`, `REST API` → `RESTful API`), expands abbreviations once (`ML` → `Machine Learning (ML)`), puts JD skills first, orders bullets by relevance, optionally hides the weakest bullet. Rules live in `tailor/data/synonyms.json`. | free |
| *Optional AI rewrite* | Users can paste their **own** Gemini/Claude/Groq key for free-form rewriting, with guardrails that block invented numbers, tools and skills. | user's key |

Every change is shown before/after with a reason, and you can untick any of them. Then preview the
tailored resume (alone or side by side with the original), check the page count, and download it as
`.tex` or **PDF**.

### Don't have a LaTeX resume? Upload a PDF or .docx

The converter reads your PDF or Word file locally (no AI) and rebuilds it in Jake's ATS-friendly
LaTeX template: name and contact links, sections, entries with right-aligned dates and locations,
bullets (including wrapped lines and Word lists), and `Label: items` skill lines. Then it's tailored
like any `.tex`.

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
