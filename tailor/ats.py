"""Local, deterministic keyword-coverage score (no API needed).

This approximates what ATS keyword filters do: pull the important terms out of
the JD and check how many appear in the resume text. It is a guide, not the
exact score any specific ATS will give.
"""
from __future__ import annotations

import re
from collections import Counter

# Multi-word / symbol-heavy tech terms that naive tokenizing would break.
KNOWN_TERMS = [
    "machine learning", "deep learning", "natural language processing", "computer vision",
    "large language models", "generative ai", "data structures", "system design",
    "object oriented", "rest api", "restful apis", "ci/cd", "unit testing", "version control",
    "data analysis", "data pipelines", "feature engineering", "prompt engineering",
    "vector database", "retrieval augmented generation", "distributed systems",
    "microservices", "cloud computing", "problem solving", "spring boot", "node.js",
    "react.js", "next.js", "c++", "c#", ".net", "scikit-learn", "power bi", "google cloud",
    "hugging face", "a/b testing", "agile", "scrum", "linux", "git", "docker", "kubernetes",
    "aws", "azure", "gcp", "sql", "nosql", "mongodb", "postgresql", "mysql", "redis", "kafka",
    "spark", "hadoop", "airflow", "python", "java", "javascript", "typescript", "golang", "rust",
    "pytorch", "tensorflow", "keras", "pandas", "numpy", "langchain", "llamaindex", "fastapi",
    "flask", "django", "react", "angular", "html", "css", "tableau", "excel", "nlp", "llm",
    "llms", "rag", "mlops", "devops", "jenkins", "terraform", "opencv", "streamlit",
]

# Concept phrases: fine to use when rephrasing work you actually did (flagged, not blocked).
CONCEPT_TERMS = {
    "machine learning", "deep learning", "natural language processing", "computer vision",
    "large language models", "generative ai", "data structures", "system design",
    "object oriented", "rest api", "restful apis", "unit testing", "version control",
    "data analysis", "data pipelines", "feature engineering", "prompt engineering",
    "vector database", "retrieval augmented generation", "distributed systems",
    "microservices", "cloud computing", "problem solving", "a/b testing", "agile", "scrum",
    "nlp", "llm", "llms", "rag", "ci/cd",
}
# Everything else in KNOWN_TERMS is a concrete tool/technology: never added unless you list it.
TOOL_TERMS = set(KNOWN_TERMS) - CONCEPT_TERMS

STOPWORDS = set("""
a an the and or of to in on for with by at from as is are be been being this that these those
it its we our you your they their will would can could should may might must shall do does did
have has had not no but if then than so such into over under about across within per via etc
experience experienced years year strong good excellent ability able work working team teams
role candidate candidates requirements required preferred plus including include includes
knowledge understanding skills skill using use used responsibilities responsible job company
who what when where why how all any each other also well new more most like based least
looking join help building build develop developing development opportunity environment
""".split())


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t.lower()).strip()


def _has(term: str, text: str) -> bool:
    pat = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
    return re.search(pat, text) is not None


def extract_keywords(jd: str, top_n: int = 30) -> list[str]:
    text = _norm(jd)
    found = [t for t in KNOWN_TERMS if _has(t, text)]
    # Drop single words already covered by a found phrase ("learning" etc. never listed anyway)
    words = re.findall(r"[a-z][a-z0-9+#./-]{1,}", text)
    words = [w.strip(".-/") for w in words]
    counts = Counter(w for w in words if w not in STOPWORDS and len(w) > 2)
    # Bigrams of non-stopwords
    bigrams = Counter(
        f"{a} {b}" for a, b in zip(words, words[1:])
        if a not in STOPWORDS and b not in STOPWORDS and len(a) > 2 and len(b) > 2
    )
    extra = [b for b, c in bigrams.most_common(15) if c >= 2]
    extra += [w for w, c in counts.most_common(40) if c >= 2]
    out: list[str] = []
    for t in found + extra:
        if t not in out and not any(t != o and t in o.split() for o in found):
            out.append(t)
    return out[:top_n]


def coverage(resume_plain: str, keywords: list[str]) -> dict:
    text = _norm(resume_plain)
    def found(k: str) -> bool:      # "REST API" counts for "REST APIs" and vice versa
        return _has(k, text) or (k.endswith("s") and _has(k[:-1], text)) or _has(k + "s", text)
    hit = [k for k in keywords if found(k)]
    miss = [k for k in keywords if k not in hit]
    score = round(100 * len(hit) / len(keywords)) if keywords else 0
    return {"score": score, "matched": hit, "missing": miss}
