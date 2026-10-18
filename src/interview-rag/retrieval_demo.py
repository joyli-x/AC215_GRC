"""One documented retrieval flow: JD + resume -> query -> retrieved questions -> selected questions.

Runs the same functions as POST /v1/questions/select, but records every intermediate step:
the prompts sent to Gemini, the three query texts that get embedded, the top retrieved
candidates with their scores, and the final selection.

usage: python retrieval_demo.py --jd examples/airbnb_data_scientist_jd.txt \
                                --resume examples/resume_jordan_lee.md [--top 20]
writes outputs/retrieval_demo_<timestamp>.json (everything) and .md (readable summary)
"""

import argparse
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import main
import vector_store

log = logging.getLogger("retrieval_demo")
calls: list[dict] = []  # every Gemini call, in order


def _record_generate(original):
    def wrapper(prompt: str, temperature: float = 0.1):
        start = time.time()
        response = original(prompt, temperature)
        calls.append({"kind": "generate", "model": main.GENERATION_MODEL, "prompt": prompt,
                      "response": response, "seconds": round(time.time() - start, 2)})
        return response
    return wrapper


def _record_embed(original):
    def wrapper(texts: list[str]):
        start = time.time()
        vectors = original(texts)
        calls.append({"kind": "embed", "model": main.EMBEDDING_MODEL, "texts": texts, "vectors": vectors,
                      "dims": [len(v) for v in vectors], "seconds": round(time.time() - start, 2)})
        return vectors
    return wrapper


def first_words(text: str, n: int = 20) -> str:
    words = text.split()
    return " ".join(words[:n]) + (" …" if len(words) > n else "")


def compare_with_in_memory(query_vectors: list[list[float]], roles: list[str]) -> dict:
    """Same query vectors, ChromaDB vs plain cosine over the bank file: the results should agree."""
    collection = main._vector_collection()
    if collection is None:
        return {"ran": False, "reason": "in-memory mode"}
    db = vector_store.dense_similarities(collection, query_vectors, roles)
    memory = {}
    for item in main._get_bank()["questions"]:
        item_roles = set(item.get("role_families", []))
        if roles and not ("generic" in item_roles or item_roles & set(roles)):
            continue
        memory[item["question_id"]] = [main._cosine(v, item) for v in query_vectors]
    diff = max((abs(a - b) for qid in memory for a, b in zip(db.get(qid, [9, 9, 9]), memory[qid])), default=0.0)
    return {"ran": True, "same_question_set": db.keys() == memory.keys(), "questions_compared": len(memory),
            "max_abs_similarity_difference": diff}


def run(jd: str, resume: str, top: int, count: int) -> dict:
    main._generate_json = _record_generate(main._generate_json)
    main._embed_queries = _record_embed(main._embed_queries)

    log.info("bank: %s", main._get_bank()["metadata"])
    profile = main._extract_profile(jd, resume)
    log.info("profile: role=%s families=%s seniority=%s", profile["target_role_title"],
             profile["role_families"], profile["seniority"])

    vector_db = main._vector_db_info()
    log.info("vector db: %s", vector_db)
    candidates = main._retrieve(profile, set(), main.MAX_TOP_K)
    log.info("retrieved %d candidates after the role filter", len(candidates))
    check = compare_with_in_memory(calls[1]["vectors"], profile["role_families"])
    log.info("chromadb vs in-memory: %s", check)
    selected, coverage = main._select_questions(profile, candidates, count)
    for item in selected:
        log.info("selected %s | %s", item["question_id"], first_words(item["question_text"], 14))

    rank_of = {c["question_id"]: i + 1 for i, c in enumerate(candidates)}
    return {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "models": {"generation": main.GENERATION_MODEL, "embedding": main.EMBEDDING_MODEL,
                   "embedding_dimension": main.EMBEDDING_DIMENSION},
        "question_bank": main._get_bank()["metadata"],
        "vector_db": vector_db,
        "vector_db_check": check,
        "input": {"job_description": jd, "resume_text": resume},
        "step1_profile": {"prompt": calls[0]["prompt"], "raw_response": calls[0]["response"], "profile": profile},
        "step2_queries": calls[1]["texts"],
        "step2_query_vector_dims": calls[1]["dims"],
        "step3_retrieved": [
            {"rank": i + 1, "question_id": c["question_id"], "score": c["retrieval_score"],
             "semantic": c["semantic_score"], "role_match": c["role_match"],
             "type": c["question_type"], "source": c["source_type"],
             "role_families": c["role_families"], "question": c["question_text"]}
            for i, c in enumerate(candidates[:top])
        ],
        "retrieved_total": len(candidates),
        "step4_selection": {
            "prompt": calls[2]["prompt"], "raw_response": calls[2]["response"], "coverage_summary": coverage,
            "selected": [{"retrieval_rank": rank_of.get(s["question_id"]), "question_id": s["question_id"],
                          "question": s["question_text"], "reason": s["selection_reason"],
                          "resume_anchor": s["target_resume_anchor"]} for s in selected],
        },
        "timings_seconds": [{"kind": c["kind"], "seconds": c["seconds"]} for c in calls],
    }


def to_markdown(r: dict) -> str:
    p = r["step1_profile"]["profile"]
    lines = [
        f"# Retrieval demo ({r['run_at']})",
        f"Models: {r['models']['generation']} (generation), {r['models']['embedding']} "
        f"({r['models']['embedding_dimension']}-d). Bank: {r['question_bank']['question_count']} questions, "
        f"version {r['question_bank']['version']}.",
        f"Vector DB: {r['vector_db']}.",
        "", "## Input",
        f"- JD: {first_words(r['input']['job_description'], 25)}",
        f"- Resume: {first_words(r['input']['resume_text'], 25)}",
        "", "## Step 1: Gemini extracts a profile",
        f"- role: {p['target_role_title']} → families {p['role_families']}, seniority {p['seniority']}",
        f"- competencies: {'; '.join(p['top_competencies'][:6])}",
        f"- resume anchors: {'; '.join(a['title'] for a in p['resume_anchors'])}",
        f"- gaps to probe: {'; '.join(p['gaps_to_probe'][:4])}",
        "", "## Step 2: three query texts are embedded (weights 0.5 / 0.3 / 0.2)",
    ]
    for i, q in enumerate(r["step2_queries"], 1):
        lines.append(f"{i}. {first_words(q, 40)}")
    check = r["vector_db_check"]
    lines += ["", f"## Step 3: retrieved context (top {len(r['step3_retrieved'])} of {r['retrieved_total']} "
              "after the role filter)", ""]
    if check.get("ran"):
        lines += [f"ChromaDB vs in-memory cosine on the same query vectors: same question set = "
                  f"{check['same_question_set']}, {check['questions_compared']} questions, max difference "
                  f"{check['max_abs_similarity_difference']:.2e}.", ""]
    lines += ["| # | score | semantic | role | type | question (first 20 words) |", "|---|---|---|---|---|---|"]
    for c in r["step3_retrieved"]:
        role = ", ".join(c["role_families"])
        lines.append(f"| {c['rank']} | {c['score']:.3f} | {c['semantic']:.3f} | {role} | {c['type']} | "
                     f"{first_words(c['question'])} |")
    lines += ["", "## Step 4: Gemini selects from the retrieved candidates (cannot rewrite them)", ""]
    for s in r["step4_selection"]["selected"]:
        lines.append(f"- retrieval rank {s['retrieval_rank']}: {s['question']}")
        lines.append(f"  - why: {s['reason']}")
    lines += ["", f"Coverage: {r['step4_selection']['coverage_summary']}", "",
              f"Timings (s): {r['timings_seconds']}", "",
              "Full prompts and raw model responses are in the matching .json file."]
    return "\n".join(lines) + "\n"


def cli():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--jd", type=Path, default=Path("examples/airbnb_data_scientist_jd.txt"))
    parser.add_argument("--resume", type=Path, default=Path("examples/resume_jordan_lee.md"))
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--num-questions", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("outputs"))
    args = parser.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (args.out / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(args.out / "logs" / f"retrieval_demo_{stamp}.log")])
    result = run(args.jd.read_text(), args.resume.read_text(), args.top, args.num_questions)
    (args.out / f"retrieval_demo_{stamp}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    (args.out / f"retrieval_demo_{stamp}.md").write_text(to_markdown(result))
    log.info("wrote %s/retrieval_demo_%s.{json,md}", args.out, stamp)


if __name__ == "__main__":
    cli()
