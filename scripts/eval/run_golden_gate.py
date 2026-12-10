"""The golden-question gate runner (pgvector P6.3, docs/tasks/pgvector-p6.md;
design §8.2 step 6, DECISION #10).

DECISION #10 IS the gate: a fixed question set (questions.json) with the
EXPECTED SOURCE DOCUMENT known in advance; every question searches
through PgVectorStore ALONE under its manifest context (org → ORG_ONLY,
group → the seeded golden member — never an admin, never an unfiltered
read), and the gate passes ONLY if EVERY expected document lands in the
top-k (settings.top_k = 4). Pinecone parity is optional and is NOT run —
the wrapper blanks PINECONE_API_KEY so an accidental touch raises loudly
(DECISION 2). ZERO LLM calls: the only model spend is the per-question
QUERY embedding (disclosed in the evidence).

A miss (rank=null) FAILS the gate — the deliberate-MISS red-run is pinned
offline in tests/test_golden_gate.py (§11.4 M-V10: a gate that cannot
fail is not a gate). Exit code 0 iff PASS; the markdown report is the
source material for docs/evidence/pgvector-golden.md.

DECISION 1 guard: the dev `rag` database is refused outright.

    python scripts/eval/run_golden_gate.py
"""
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

GOLDEN_DIR = Path(__file__).resolve().parent / "pgvector_golden"


def load_questions(path=None) -> list[dict]:
    return json.loads((path or GOLDEN_DIR / "questions.json").read_text(
        encoding="utf-8"))


# --- the runner's unit logic (importable, offline-testable) -------------------


@dataclass
class GateRow:
    id: str
    question: str
    language: str
    dimension: str
    context_type: str
    expected: str
    hit: bool
    rank: int | None
    top_titles: list = field(default_factory=list)
    note: str = ""


@dataclass
class GateResult:
    rows: list

    @property
    def hits(self) -> int:
        return sum(1 for r in self.rows if r.hit)

    @property
    def passed(self) -> bool:
        return bool(self.rows) and all(r.hit for r in self.rows)


def _context_for(question, member_id):
    """The question's manifest context as an AccessContext (DECISION #3):
    org → ORG_ONLY; group → the seeded member's identity. There is no
    third shape — an unknown context type fails the row, never falls
    back to something wider."""
    from app.services.access import ORG_ONLY

    if question["context"]["type"] == "org":
        return ORG_ONLY
    if question["context"]["type"] == "group" and member_id is not None:
        from app.services.access import AccessContext

        return AccessContext(user=member_id)
    return None


def run_gate(questions, *, store, doc_id_for, member_id, top_k=None):
    """Search every question and judge expected-doc-in-top-k.

    doc_id_for: display name → seeded document id (or None). top_k=None
    lets the store apply settings.top_k (the production value the gate
    exists to judge). Returns a GateResult; `passed` is the DECISION #10
    verdict (100% required)."""
    rows = []
    for q in questions:
        base = dict(id=q["id"], question=q["question"],
                    language=q["language"], dimension=q["dimension"],
                    context_type=q["context"]["type"], expected=q["expected"])
        context = _context_for(q, member_id)
        if context is None:
            rows.append(GateRow(**base, hit=False, rank=None, top_titles=[],
                                note="no identity for this context type"))
            continue
        expected_id = doc_id_for(q["expected"])
        if expected_id is None:
            rows.append(GateRow(**base, hit=False, rank=None, top_titles=[],
                                note=f"'{q['expected']}' is not in the seeded world"))
            continue
        hits = store.search(q["question"], context=context, k=top_k)
        ids = [str(h.metadata["doc_id"]) for h in hits]
        rank = ids.index(str(expected_id)) + 1 if str(expected_id) in ids else None
        rows.append(GateRow(**base, hit=rank is not None, rank=rank,
                            top_titles=[str(h.metadata.get("source", "?"))
                                        for h in hits],
                            note="" if rank is not None else "missed top-k"))
    return GateResult(rows=rows)


def render_markdown(result) -> str:
    """The evidence table: question, language, dimension, context,
    expected document, hit, rank-of-expected, top titles — plus the
    verdict line (docs/evidence/pgvector-golden.md's source)."""
    lines = [
        "| id | lang | dim | ctx | expected | hit | rank | top titles |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in result.rows:
        rank = r.rank if r.rank is not None else "—"
        titles = ", ".join(r.top_titles) if r.top_titles else "(none)"
        lines.append(
            f"| {r.id} | {r.language} | {r.dimension} | {r.context_type} "
            f"| {r.expected} | {'HIT' if r.hit else 'MISS'} | {rank} | {titles} |")
    verdict = "GATE PASS" if result.passed else "GATE FAIL"
    lines.append("")
    lines.append(f"**{verdict}: {result.hits}/{len(result.rows)} questions"
                 f" retrieved their expected document in top-k"
                 f" (DECISION #10 requires {len(result.rows)}/{len(result.rows)})**")
    for r in result.rows:
        if r.note:
            lines.append(f"- {r.id}: {r.note}")
    return "\n".join(lines)


def main() -> int:
    from app.core.config import get_settings
    from app.core.db import get_sessionmaker
    from app.rag.vector_backend import PgVectorStore
    from sqlalchemy import text

    db = get_sessionmaker()()  # the APP role: the gate reads as production reads
    try:
        name = db.execute(text("SELECT current_database()")).scalar_one()
        if name == "rag":
            raise SystemExit(
                "REFUSING: run_golden_gate.py was pointed at the dev 'rag' "
                "database (DECISION 1: dev stays clean — the gate runs in "
                "the wrapper's scratch database): bash scripts/verify/pgvector-golden.sh")
        manifest = json.loads((GOLDEN_DIR / "manifest.json").read_text(encoding="utf-8"))
        doc_ids = dict(db.execute(
            text("SELECT display_name, id FROM documents")).all())
        member_id = db.execute(
            text("SELECT id FROM users WHERE username = :u"),
            {"u": manifest["member"]}).scalar_one_or_none()
    finally:
        db.close()

    questions = load_questions()
    # the REAL embedder (the production default) and the REAL store — the
    # gate judges exactly the pgvector shape P7 would cut over to
    store = PgVectorStore()
    print(f"golden-question gate — {len(questions)} questions, top_k="
          f"{get_settings().top_k}, backend=pgvector ALONE (zero Pinecone,"
          " zero LLM; query embeddings disclosed)")
    result = run_gate(questions, store=store, doc_id_for=doc_ids.get,
                      member_id=member_id)
    print(render_markdown(result))
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
