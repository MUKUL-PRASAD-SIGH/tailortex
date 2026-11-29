"""Command-line version (free hybrid engine; add --ai to use an LLM with your own key).

  python cli.py resume.tex jd.txt -o resume_google.tex
  python cli.py resume.tex jd.txt --ai gemini          # needs GEMINI_API_KEY
"""
import argparse
from pathlib import Path

from tailor.compile import available, compile_tex
from tailor.hybrid import plan


def main():
    p = argparse.ArgumentParser(description="Tailor a LaTeX resume to a job description.")
    p.add_argument("resume"), p.add_argument("jd")
    p.add_argument("-o", "--out", default="resume_tailored.tex")
    p.add_argument("--hide-weak", action="store_true")
    p.add_argument("--no-reorder", action="store_true")
    p.add_argument("--ai", choices=["gemini", "anthropic", "openai"], help="optional LLM polish")
    a = p.parse_args()

    tex = Path(a.resume).read_text(encoding="utf-8")
    jd = Path(a.jd).read_text(encoding="utf-8")
    r = plan(tex, jd, reorder_bullets=not a.no_reorder, hide_weak=a.hide_weak)
    for c in r.changes:
        print(f"\n[{c.kind}] {c.where}\n  - {c.before}\n  + {c.after}\n  why: {c.why}")
    out = r.build()
    print(f"\nEngine: {r.backend}.  JD keyword match: {r.before['score']}% -> {r.after['score']}%")

    if a.ai:
        from tailor import LLM, tailor
        ai = tailor(out, jd, LLM(a.ai))
        out = ai.tailored_tex
        print(f"After AI polish: {ai.after['score']}%  ({ai.rejected} rewrites blocked by guardrails)")

    Path(a.out).write_text(out, encoding="utf-8")
    print(f"Saved {a.out}")
    if available():
        c = compile_tex(out)
        print(f"Compiles: {c['ok']}, pages: {c['pages']}" + ("" if c["ok"] else f"\n{c['error']}"))


if __name__ == "__main__":
    main()
