import json
import math
import os
import threading
from typing import Any

from flask import Flask, jsonify, request
from google import genai
from google.genai import types

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "final215")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "global")
GENERATION_MODEL = os.environ.get("GENERATION_MODEL", "gemini-2.5-flash")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "gemini-embedding-001")
EMBEDDING_DIMENSION = 768
MAX_TOP_K = 5

app = Flask(__name__) # Q：为什么要用flask？一个web框架，持续监听请求
client = genai.Client(vertexai=True, project=PROJECT_ID, location=LOCATION)

CORPUS = [
    {
        "id": "rubric-relevance",
        "title": "Relevance",
        "text": "Answer the question actually asked. Select examples that match the role, competency, and job description. Remove background details that do not help prove the requested competency. A strong follow-up identifies the exact missing link rather than changing topics.",
    },
    {
        "id": "rubric-structure",
        "title": "Structure",
        "text": "Use a clear STAR arc for behavioral answers: Situation and Task should be brief, Action should be the largest section, and Result should close the story. Signpost transitions and keep events in chronological order so the interviewer can follow the reasoning.",
    },
    {
        "id": "rubric-specificity",
        "title": "Specificity",
        "text": "Replace vague claims with concrete constraints, decisions, tools, stakeholders, and measurable outcomes. Prefer exact numbers when the candidate knows them. Never invent a number, resume fact, or result; ask a follow-up when evidence is missing.",
    },
    {
        "id": "rubric-individual-contribution",
        "title": "Individual contribution",
        "text": "Distinguish the candidate's actions from the team's work. Use I-statements for decisions and execution, while giving teammates appropriate credit. Ask what the candidate personally owned when an answer relies mainly on we-statements.",
    },
    {
        "id": "rubric-evidence",
        "title": "Evidence",
        "text": "Support strengths and outcomes with observable evidence. Link each evaluation claim to an exact answer excerpt and, when available, a transcript timestamp. If evidence is incomplete, lower confidence and state what information is missing.",
    },
    {
        "id": "rubric-reflection",
        "title": "Reflection",
        "text": "A strong answer explains what the candidate learned, what they would repeat or change, and how the lesson affected later behavior. Reflection should be specific to the example rather than a generic moral.",
    },
    {
        "id": "rubric-concision",
        "title": "Concision",
        "text": "Keep the answer focused enough for an American behavioral interview, normally about one to two minutes unless the interviewer asks for depth. Remove repeated setup, filler, and side stories while preserving the actions and evidence that prove the competency.",
    },
    {
        "id": "coaching-targeted-retry",
        "title": "Targeted retry",
        "text": "Choose the single highest-priority weakness for a retry. Give one concrete instruction, let the learner answer again, then compare the original and retry on that rubric dimension. Also check that relevance, evidence, and concision did not regress.",
    },
    {
        "id": "coaching-grounding",
        "title": "Evidence-grounded feedback",
        "text": "Separate content feedback from delivery feedback. Content claims must be grounded in transcript words. Delivery observations such as pace, pauses, filler words, gaze, and expression must come from measured signals, not inference from text. Express uncertainty when a signal is absent or noisy.",
    },
]

_corpus_vectors: list[list[float]] | None = None
_vector_lock = threading.Lock()


def _embed(texts: list[str], task_type: str) -> list[list[float]]:
    result = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents=texts,
        config=types.EmbedContentConfig(
            task_type=task_type,
            output_dimensionality=EMBEDDING_DIMENSION,
        ),
    )
    return [list(item.values) for item in result.embeddings]


def _get_corpus_vectors() -> list[list[float]]:
    global _corpus_vectors
    if _corpus_vectors is None:
        with _vector_lock:
            if _corpus_vectors is None:
                documents = [f"{item['title']}\n{item['text']}" for item in CORPUS]
                _corpus_vectors = _embed(documents, "RETRIEVAL_DOCUMENT")
    return _corpus_vectors


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _retrieve(query: str, top_k: int) -> list[dict[str, Any]]:
    query_vector = _embed([query], "RETRIEVAL_QUERY")[0]
    scores = [_cosine(query_vector, vector) for vector in _get_corpus_vectors()] 
    return [
        {
            "id": item["id"],
            "title": item["title"],
            "text": item["text"],
            "score": round(score, 4),
        }
        for item, score in ranked
    ]


def _limited(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


@app.get("/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "project": PROJECT_ID,
            "generation_model": GENERATION_MODEL,
            "embedding_model": EMBEDDING_MODEL,
            "storage": "in-memory prototype",
        }
    )


@app.post("/v1/rag/query")
def rag_query():
    payload = request.get_json(silent=True) or {} # 读取的是 HTTP 请求的 JSON body
    question = _limited(payload.get("question"), 2000)
    answer_text = _limited(payload.get("answer_text"), 12000)
    resume_text = _limited(payload.get("resume_text"), 12000)
    job_description = _limited(payload.get("job_description"), 12000)

    if not question:
        return jsonify({"error": "question is required"}), 400

    try:
        top_k = max(1, min(int(payload.get("top_k", 3)), MAX_TOP_K))
    except (TypeError, ValueError):
        return jsonify({"error": "top_k must be an integer from 1 to 5"}), 400

    retrieval_query = "\n".join(
        part
        for part in [
            question,
            f"Candidate answer: {answer_text}" if answer_text else "",
            f"Job description: {job_description}" if job_description else "",
        ]
        if part
    )

    try:
        # Q：所以这个rag过程是找和question最接近的rubric？？？
        # 然后gpt来判断这个interviewer做的好不好？
        retrieved = _retrieve(retrieval_query, top_k)
        context = "\n\n".join(
            f"SOURCE {item['id']} — {item['title']}\n{item['text']}"
            for item in retrieved
        )
        prompt = f"""You are an evidence-grounded coach for American behavioral interviews.
Use only the retrieved coaching sources and the user-provided material below.
Never invent resume facts, metrics, timestamps, vocal cues, or facial cues.
When the answer lacks evidence, state the gap and reduce confidence.
If answer_text is provided, every evaluative finding must include a short exact excerpt from it.
Prioritize one weakness for the next retry.

Return only valid JSON with this structure:
{{
  "summary": "short assessment",
  "prioritized_feedback": [
    {{
      "rubric_dimension": "one dimension",
      "finding": "what is strong or weak",
      "evidence_excerpt": "exact excerpt or empty string",
      "recommendation": "one actionable revision",
      "confidence": "high, medium, or low",
      "source_ids": ["retrieved source id"]
    }}
  ],
  "retry_instruction": "one focused instruction",
  "follow_up_question": "at most one question, or empty string"
}}

RETRIEVED SOURCES:
{context}

USER QUESTION:
{question}

CANDIDATE ANSWER:
{answer_text or '[not provided]'}

RESUME:
{resume_text or '[not provided]'}

JOB DESCRIPTION:
{job_description or '[not provided]'}
"""

        response = client.models.generate_content(
            model=GENERATION_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json",
            ),
        )
        raw_text = response.text or "{}"
        try:
            model_output = json.loads(raw_text)
        except json.JSONDecodeError:
            model_output = {"raw_text": raw_text}

        return jsonify(
            {
                "result": model_output,
                "retrieved_sources": retrieved,
                "models": {
                    "generation": GENERATION_MODEL,
                    "embedding": EMBEDDING_MODEL,
                },
                "data_persisted": False,
            }
        )
    except Exception as exc:
        app.logger.exception("RAG request failed")
        return jsonify({"error": "RAG request failed", "type": type(exc).__name__}), 500


if __name__ == "__main__":
    # 启动一个服务器，然后等待请求：收到 POST /v1/rag/query→ 调用 rag_query()；这个是针对cloud run main.py做的
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080"))) 
