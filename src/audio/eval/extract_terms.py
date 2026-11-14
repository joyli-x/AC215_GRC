"""Pull technical terms out of a job description (and optionally a résumé) for Whisper's prompt.

This is how the app could get the vocabulary BEFORE an answer is recorded: the job description
and résumé arrive with the question request, so the terms never come from the answer itself.

  uv run python eval/extract_terms.py --text ../interview-rag/examples/airbnb_data_scientist_jd.txt \\
      --out eval/context_terms_airbnb.txt
  uv run python eval/extract_terms.py --text jd.txt --text resume.md --out eval/context_terms_mine.txt

Two rules, no language model (reproducible and explainable):
  1. Known terms: a built-in list of data-science / ML / software terms, matched as whole words.
  2. Term-shaped words: mixed case (PyTorch, XGBoost), acronyms (SQL, GCP), symbols or digits
     (A/B, C++, k-means, p95), minus a short list of non-technical acronyms (US, USD, PhD ...).
Terms are ordered by how often they appear. Review the output file before using it.
"""
from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

KNOWN_TERMS = [
    # methods and models
    "k-nearest neighbors", "k-nearest neighbor", "random forest", "decision tree", "gradient boosting",
    "linear regression", "logistic regression", "regression analysis", "neural network", "transformer",
    "large language model", "embedding", "clustering", "k-means", "principal component analysis",
    "support vector machine", "naive bayes", "time series", "reinforcement learning", "recommender system",
    "causal inference", "hypothesis testing", "A/B test", "A/B testing", "p-value", "bayesian",
    "feature engineering", "cross-validation", "overfitting", "hyperparameter", "fine-tuning",
    "retrieval-augmented generation", "prompt engineering", "personalization", "anomaly detection",
    # fields
    "machine learning", "deep learning", "natural language processing", "computer vision",
    "data science", "statistics", "experimentation", "MLOps", "data pipeline", "ETL",
    # tools and platforms
    "Python", "R", "SQL", "PostgreSQL", "MySQL", "BigQuery", "Spark", "Hadoop", "Airflow", "dbt",
    "pandas", "NumPy", "scikit-learn", "PyTorch", "TensorFlow", "Keras", "XGBoost", "LightGBM",
    "Docker", "Kubernetes", "Terraform", "AWS", "GCP", "Azure", "Vertex AI", "Snowflake", "Tableau",
    "Git", "API", "REST", "microservices", "cloud", "Kafka", "Redis", "LLM", "ML", "AI", "NLP",
]
NOT_TECHNICAL = {
    "US", "USA", "USD", "UK", "EU", "CEO", "CTO", "HR", "PhD", "MS", "BS", "BA", "MBA", "EEO", "OK",
    "I", "A", "CS", "PM", "Q1", "Q2", "Q3", "Q4", "FAQ", "TBD", "NA", "II", "III", "GPA", "ID",
}
URL_LIKE = re.compile(r"https?://\S+|\b[\w-]+(?:\.[\w-]+)+(?:/\S*)?|\S+@\S+")
TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]*[A-Za-z0-9+#]|[A-Za-z]")


def _variants(term: str) -> str:
    """Regex for a known term: whole words, '-' and ' ' interchangeable, case-insensitive
    except one-letter terms like R (only as a capital letter, to avoid 'a', 'r' noise)."""
    parts = re.split(r"[\s-]+", term)
    body = r"[\s-]+".join(re.escape(p) for p in parts)
    return rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])"


def known_terms(text: str) -> Counter:
    found = Counter()
    for term in KNOWN_TERMS:
        flags = 0 if len(term) == 1 else re.IGNORECASE
        n = len(re.findall(_variants(term), text, flags))
        if n:
            found[term] += n
    return found


def term_shaped(text: str) -> Counter:
    """Words that look technical by their shape, split on '/' when both sides are words (LLM/ML)."""
    found = Counter()
    for tok in TOKEN.findall(text):
        tok = tok.rstrip(".-/")
        pieces = tok.split("/") if re.fullmatch(r"[A-Za-z]{2,}(/[A-Za-z]{1,})+", tok) else [tok]
        for p in pieces:
            if p in NOT_TECHNICAL or len(p) < 2:
                continue
            mixed_case = bool(re.search(r"[a-z][A-Z]", p))           # PyTorch, XGBoost, BigQuery
            acronym = bool(re.fullmatch(r"[A-Z]{2,6}s?", p))         # SQL, GCP, LLMs
            symbol = bool(re.search(r"[+#/]|\d", p)) and any(c.isalpha() for c in p)  # C++, A/B, p95
            if mixed_case or acronym or symbol:
                found[p] += 1
    return found


def extract(texts: list[str], max_terms: int = 60) -> list[str]:
    text = URL_LIKE.sub(" ", "\n".join(texts))       # web and email addresses aren't vocabulary
    counts = known_terms(text)
    seen = {t.lower() for t in counts}
    for tok, n in term_shaped(text).items():
        low = tok.lower()
        if low in seen or low.rstrip("s") in seen or any(k.startswith(low + " ") for k in seen):
            continue                                # already covered (e.g. "A/B" by "A/B test")
        counts[tok] += n
        seen.add(low)
    ranked = sorted(counts, key=lambda t: (-counts[t], t.lower()))
    return ranked[:max_terms]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", type=Path, action="append", required=True, help="job description / résumé file")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--max-terms", type=int, default=60)
    args = ap.parse_args(argv)

    terms = extract([p.read_text(encoding="utf-8") for p in args.text], args.max_terms)
    sources = ", ".join(str(p) for p in args.text)
    args.out.write_text(f"# Extracted automatically by eval/extract_terms.py from: {sources}\n"
                        "# Review before use; remove anything that isn't a technical term.\n"
                        + ", ".join(terms) + "\n", encoding="utf-8")
    print(f"{len(terms)} terms -> {args.out}\n  " + ", ".join(terms))


if __name__ == "__main__":
    main()
