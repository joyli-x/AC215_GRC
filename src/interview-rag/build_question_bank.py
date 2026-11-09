#!/usr/bin/env python3
"""Build a balanced behavioral interview question bank from human-authored sources.

Sources used by this first version:
* UC Berkeley's competency-based Access database (exported with mdbtools)
* Beatview's role-specific CSV interview kits
* Division50's human-curated role interview kits

The script deliberately does not generate questions with an LLM.  Vertex AI is only
used, when --embed is supplied, to create retrieval embeddings for the source text.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import os
import re
import subprocess
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from google import genai
from google.genai import types
from bs4 import BeautifulSoup


UCB_PAGE = (
    "https://hr.berkeley.edu/grow/grow-your-resources/"
    "uc-systemwide-core-competency-abcs/interview-questions-database"
)
BEATVIEW_ROOT = "https://beatview.ai/interview-questions"
DIVISION50_ROOT = "https://division50.com/tools/interview-questions"
GENERIC_FOLLOW_UPS = [
    "What was your individual contribution?",
    "What measurable result did your actions produce?",
    "What did you learn, and what would you do differently now?",
]
TRUTHY = {"1", "true", "yes", "y", "x"}
META_SLUGS = {
    "phone-screening-questions",
    "competency-based-interview-questions",
    "strengths-based-interview-questions",
    "reference-check-questions",
}


def fetch(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 interview-rag-course-project/1.0",
            "Accept": "text/html,text/csv,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def slugify(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return value or "unknown"


def normalize_question(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def stable_id(prefix: str, role: str, question: str) -> str:
    digest = hashlib.sha1(f"{role}|{normalize_question(question)}".encode()).hexdigest()[:12]
    return f"{prefix}_{digest}"


def split_sentences(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[;|]", value or "") if part.strip()]


def looks_logistical(question: str) -> bool:
    q = " ".join(question.lower().split())
    return any(
        phrase in q
        for phrase in (
        "are you legally authorized",
        "will you need visa",
        "what pay range",
        "salary",
        "when could you start",
        "notice period",
        "do you hold a",
        "which license",
        "which certification",
        "are you willing to relocate",
        "are you available to",
        )
    )


def looks_behavioral(question: str, strong_answer: str = "") -> bool:
    """Keep behavioral and evidence-oriented role questions; reject logistics."""
    q = " ".join(question.lower().split())
    if looks_logistical(q):
        return False

    if q.startswith(("what would you do if", "how would you", "imagine that", "suppose that")):
        return False

    strong_cues = (
        "tell me about",
        "tell us about",
        "describe a time",
        "describe an occasion",
        "give me an example",
        "give us an example",
        "think of a time",
        "can you share an example",
        "when have you",
        "have you ever",
        "talk me through a time",
    )
    if any(phrase in q for phrase in strong_cues):
        return True

    # Role deep-dives are useful behavioral evidence when they ask about completed work.
    past_markers = (
        "you worked on",
        "you built",
        "you owned",
        "you led",
        "you managed",
        "you delivered",
        "you resolved",
        "you handled",
        "your last",
        "your most recent",
        "in the last year",
        "from the last two years",
    )
    if q.startswith(("walk me through", "talk me through", "which", "what")) and any(
        marker in q for marker in past_markers
    ):
        return True

    # Role kits also contain functional experience questions such as "How do you
    # decide what to test?".  They are useful JD-aware evidence probes even when the
    # wording does not begin with "tell me about a time".  Retain them only when the
    # human-authored answer guide asks for concrete, observable evidence.
    guide = strong_answer.lower()
    evidence_markers = (
        "specific",
        "example",
        "evidence",
        "result",
        "outcome",
        "steps",
        "what happened",
        "named",
        "measurable",
        "recent",
    )
    return q.startswith(("how do you", "what do you", "which", "walk me", "talk me")) and any(
        marker in guide for marker in evidence_markers
    )


def classify_question(question: str) -> str:
    q = question.lower()
    if q.startswith(("how would you", "what would you", "imagine that", "suppose that")):
        return "situational"
    if q.startswith(("walk me through", "talk me through")):
        return "resume_deep_dive"
    if any(
        cue in q
        for cue in (
            "tell me about",
            "tell us about",
            "describe a time",
            "describe an occasion",
            "give me an example",
            "give us an example",
            "think of a time",
            "when have you",
            "have you ever",
        )
    ):
        return "behavioral"
    return "role_experience"


def export_ucb_csv(access_path: Path, csv_path: Path) -> None:
    if csv_path.exists() and csv_path.stat().st_size > 1000:
        return
    if not access_path.exists():
        raise FileNotFoundError(f"Missing UCB Access database: {access_path}")
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["mdb-export", str(access_path), "Master Question Bank"],
        check=True,
        capture_output=True,
    )
    csv_path.write_bytes(result.stdout)


def load_ucb(csv_path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with csv_path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            question = " ".join((row.get("Question") or "").split())
            if not question:
                continue
            flags = []
            for key, value in row.items():
                if key in {"Question", "Individual Contributor", "Manager"}:
                    continue
                if str(value).strip().lower() in TRUTHY:
                    flags.append(slugify(key))
            if not flags:
                flags = ["general_behavioral"]
            levels = []
            if str(row.get("Individual Contributor", "")).strip().lower() in TRUTHY:
                levels.extend(["entry", "mid", "senior"])
            if str(row.get("Manager", "")).strip().lower() in TRUTHY:
                levels.append("manager")
            items.append(
                {
                    "question_id": stable_id("ucb", "generic", question),
                    "question_text": question,
                    "question_type": "behavioral",
                    "role_families": ["generic"],
                    "competencies": flags,
                    "seniority": sorted(set(levels or ["entry", "mid", "senior", "manager"])),
                    "strong_answer_signals": [
                        "a specific past situation",
                        "the candidate's individual actions",
                        "an observable result",
                        "reflection or learning",
                    ],
                    "follow_up_probes": GENERIC_FOLLOW_UPS,
                    "source_type": "ucb_original",
                    "source_name": "UC Berkeley Behavioral Interview Questions Database",
                    "source_url": UCB_PAGE,
                    "source_role": "generic",
                    "source_group": ", ".join(flags),
                }
            )
    return items


def discover_beatview_slugs(cache_dir: Path) -> list[str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    root_path = cache_dir / "index.html"
    if not root_path.exists():
        root_path.write_bytes(fetch(BEATVIEW_ROOT))
    html = root_path.read_text(encoding="utf-8", errors="replace")
    slugs = sorted(set(re.findall(r'href="/interview-questions/([a-z0-9-]+)"', html)))
    return [slug for slug in slugs if slug not in META_SLUGS]


def parse_beatview_csv(raw: bytes, slug: str) -> list[dict[str, Any]]:
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    header_index = next(
        (index for index, line in enumerate(lines) if line.startswith("Group,#,Question,")),
        None,
    )
    if header_index is None:
        return []
    reader = csv.DictReader(lines[header_index:])
    items = []
    for row in reader:
        question = " ".join((row.get("Question") or "").split())
        strong_answer = " ".join((row.get("What a strong answer shows") or "").split())
        # Keep all substantive prompts from the role kit.  Past-behavior prompts
        # are preferred at runtime; situational prompts are retained as a small,
        # explicitly tagged fallback for roles with sparse behavioral coverage.
        if not question or looks_logistical(question):
            continue
        group = " ".join((row.get("Group") or "").split())
        follow_up = " ".join((row.get("Follow-up") or "").split())
        role = slug.replace("-", " ")
        items.append(
            {
                "question_id": stable_id("beatview", slug, question),
                "question_text": question,
                "question_type": classify_question(question),
                "role_families": [slugify(slug)],
                "competencies": [slugify(group)] if group else ["role_specific_behavior"],
                "seniority": ["entry", "mid", "senior", "manager"],
                "strong_answer_signals": split_sentences(strong_answer) or [
                    "specific role-relevant evidence",
                    "clear individual contribution",
                    "observable outcome",
                ],
                "follow_up_probes": [follow_up] if follow_up else GENERIC_FOLLOW_UPS,
                "source_type": "beatview_role_csv",
                "source_name": "Beatview role interview kit",
                "source_url": f"{BEATVIEW_ROOT}/{slug}",
                "source_role": role,
                "source_group": group,
                "why_ask": " ".join((row.get("Why you ask it") or "").split()),
            }
        )
    return items


def load_beatview(cache_dir: Path) -> tuple[list[dict[str, Any]], dict[str, int]]:
    all_items: list[dict[str, Any]] = []
    per_role: dict[str, int] = {}
    for slug in discover_beatview_slugs(cache_dir):
        path = cache_dir / f"{slug}.csv"
        if not path.exists():
            url = f"https://beatview.ai/resources/{slug}-interview-questions.csv"
            try:
                path.write_bytes(fetch(url))
            except Exception as exc:  # individual role failures should not lose the bank
                print(f"WARN: could not download {slug}: {exc}")
                continue
        items = parse_beatview_csv(path.read_bytes(), slug)
        if items:
            per_role[slug] = len(items)
            all_items.extend(items)
    return all_items, per_role


def discover_division50_slugs(cache_dir: Path) -> list[str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    root_path = cache_dir / "index.html"
    if not root_path.exists():
        root_path.write_bytes(fetch(DIVISION50_ROOT))
    html = root_path.read_text(encoding="utf-8", errors="replace")
    return sorted(
        set(
            re.findall(
                r'href="/tools/interview-questions/([a-z0-9-]+)"',
                html,
            )
        )
    )


def parse_division50_html(raw: bytes, slug: str) -> list[dict[str, Any]]:
    """Extract question/rubric/follow-up triples from one role page."""
    soup = BeautifulSoup(raw, "html.parser")
    nodes = soup.find_all(["h2", "p"])
    items: list[dict[str, Any]] = []
    group = "role specific"
    previous_paragraph = ""

    for index, node in enumerate(nodes):
        text = " ".join(node.get_text(" ", strip=True).split())
        if not text:
            continue
        if node.name == "h2":
            group = text
            previous_paragraph = ""
            continue
        if not text.lower().startswith("what good looks like:"):
            previous_paragraph = text
            continue

        question = previous_paragraph
        strong_answer = text.split(":", 1)[1].strip()
        # Division50 pairs every prompt with a human-authored rubric.  Keep the
        # complete role kit (including situational and technical evidence probes)
        # and let the runtime reranker strongly prefer past-behavior questions.
        if not question or not strong_answer:
            continue

        follow_up = ""
        if index + 1 < len(nodes) and nodes[index + 1].name == "p":
            candidate = " ".join(nodes[index + 1].get_text(" ", strip=True).split())
            if candidate.lower().startswith("follow-up:"):
                follow_up = candidate.split(":", 1)[1].strip()

        role = slug.replace("-", " ")
        items.append(
            {
                "question_id": stable_id("division50", slug, question),
                "question_text": question,
                "question_type": classify_question(question),
                "role_families": [slugify(slug)],
                "competencies": [slugify(group)],
                "seniority": ["entry", "mid", "senior", "manager"],
                "strong_answer_signals": [strong_answer],
                "follow_up_probes": [follow_up] if follow_up else GENERIC_FOLLOW_UPS,
                "source_type": "division50_role_kit",
                "source_name": "Division50 role interview question bank",
                "source_url": f"{DIVISION50_ROOT}/{slug}",
                "source_role": role,
                "source_group": group,
                "why_ask": "Human-curated evidence probe for this role and competency.",
            }
        )
    return items


def load_division50(cache_dir: Path) -> tuple[list[dict[str, Any]], dict[str, int]]:
    all_items: list[dict[str, Any]] = []
    per_role: dict[str, int] = {}
    for slug in discover_division50_slugs(cache_dir):
        path = cache_dir / f"{slug}.html"
        if not path.exists():
            try:
                path.write_bytes(fetch(f"{DIVISION50_ROOT}/{slug}"))
            except Exception as exc:
                print(f"WARN: could not download Division50 {slug}: {exc}")
                continue
        items = parse_division50_html(path.read_bytes(), slug)
        if items:
            per_role[slug] = len(items)
            all_items.extend(items)
    return all_items, per_role


def dedupe(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []
    for item in items:
        key = normalize_question(item["question_text"])
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def balanced_select(
    generic: list[dict[str, Any]], role_items: list[dict[str, Any]], target: int
) -> list[dict[str, Any]]:
    result = dedupe(generic)
    seen = {normalize_question(item["question_text"]) for item in result}
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in role_items:
        key = normalize_question(item["question_text"])
        if key in seen:
            continue
        role = item["role_families"][0]
        buckets[role].append(item)
    roles = sorted(buckets)
    index = 0
    while len(result) < target and roles:
        next_roles = []
        for role in roles:
            if index < len(buckets[role]) and len(result) < target:
                item = buckets[role][index]
                key = normalize_question(item["question_text"])
                if key not in seen:
                    result.append(item)
                    seen.add(key)
            if index + 1 < len(buckets[role]):
                next_roles.append(role)
        index += 1
        roles = next_roles
    return result


def embedding_text(item: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"Question: {item['question_text']}",
            f"Question type: {item['question_type']}",
            f"Applicable roles: {', '.join(item['role_families'])}",
            f"Competencies: {', '.join(item['competencies'])}",
            f"Seniority: {', '.join(item['seniority'])}",
            f"Why ask: {item.get('why_ask', '')}",
            "Strong answer signals: " + "; ".join(item["strong_answer_signals"]),
        ]
    )


def embed_items(
    items: list[dict[str, Any]], project: str, location: str, model: str, dimension: int
) -> None:
    client = genai.Client(vertexai=True, project=project, location=location)
    batch_size = 10
    for start in range(0, len(items), batch_size):
        batch = items[start : start + batch_size]
        texts = [embedding_text(item) for item in batch]
        for attempt in range(5):
            try:
                response = client.models.embed_content(
                    model=model,
                    contents=texts,
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_DOCUMENT",
                        output_dimensionality=dimension,
                    ),
                )
                vectors = [embedding.values for embedding in response.embeddings]
                if len(vectors) != len(batch):
                    raise RuntimeError(
                        f"Embedding count mismatch: {len(vectors)} for {len(batch)}"
                    )
                for item, vector in zip(batch, vectors):
                    rounded = [round(float(value), 6) for value in vector]
                    item["embedding"] = rounded
                    item["embedding_norm"] = round(
                        math.sqrt(sum(value * value for value in rounded)), 6
                    )
                break
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(2**attempt)
        print(f"Embedded {min(start + batch_size, len(items))}/{len(items)}", flush=True)


def write_bank(items: list[dict[str, Any]], output: Path, metadata: dict[str, Any]) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {"metadata": metadata, "questions": items}
    with gzip.open(output, "wt", encoding="utf-8", compresslevel=6) as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    stats_path = output.with_suffix(".stats.json")
    stats_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ucb-access", type=Path, default=Path("sources/ucb_interview_questions.accdr"))
    parser.add_argument("--ucb-csv", type=Path, default=Path("sources/ucb_questions.csv"))
    parser.add_argument("--beatview-cache", type=Path, default=Path("sources/beatview"))
    parser.add_argument("--division50-cache", type=Path, default=Path("sources/division50"))
    parser.add_argument("--output", type=Path, default=Path("data/questions-v1.json.gz"))
    parser.add_argument("--target", type=int, default=1000)
    parser.add_argument("--embed", action="store_true")
    parser.add_argument("--project", default=os.environ.get("GOOGLE_CLOUD_PROJECT", "ac215-peter"))
    parser.add_argument("--location", default=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"))
    parser.add_argument("--embedding-model", default="gemini-embedding-001")
    parser.add_argument("--dimension", type=int, default=768)
    args = parser.parse_args()

    export_ucb_csv(args.ucb_access, args.ucb_csv)
    ucb = load_ucb(args.ucb_csv)
    beatview, beatview_counts = load_beatview(args.beatview_cache)
    division50, division50_counts = load_division50(args.division50_cache)
    selected = balanced_select(ucb, beatview + division50, args.target)
    if len(selected) < args.target:
        raise RuntimeError(
            f"Only {len(selected)} unique behavioral questions were found; target is {args.target}"
        )
    if args.embed:
        embed_items(selected, args.project, args.location, args.embedding_model, args.dimension)

    metadata = {
        "version": "questions-v1",
        "question_count": len(selected),
        "ucb_original_count": sum(item["source_type"] == "ucb_original" for item in selected),
        "beatview_count": sum(item["source_type"] == "beatview_role_csv" for item in selected),
        "division50_count": sum(
            item["source_type"] == "division50_role_kit" for item in selected
        ),
        "roles_in_bank": len(
            {role for item in selected for role in item["role_families"] if role != "generic"}
        ),
        "beatview_role_candidates": len(beatview_counts),
        "division50_role_candidates": len(division50_counts),
        "source_distribution": dict(Counter(item["source_type"] for item in selected)),
        "embedding_model": args.embedding_model if args.embed else None,
        "embedding_dimension": args.dimension if args.embed else None,
        "questions_are_llm_generated": False,
    }
    write_bank(selected, args.output, metadata)
    print(json.dumps(metadata, indent=2))
    print(f"Wrote {args.output} ({args.output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
