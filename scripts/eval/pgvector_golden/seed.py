"""Seed the golden-gate world into a database (pgvector P6.3,
docs/tasks/pgvector-p6.md; design §8.2 step 6, DECISIONS #1/#10).

Writes the manifest world — the golden-team group, the golden-member
(EDITOR: the P4b write policy's group-chunk actor), every committed
corpus file as an org document EXCEPT the manifest's group_docs, and the
two sample-KB documents BY REFERENCE (their existing uploads/ paths from
manifest.json — read-only use of operator files, never modified) — via
the PRIVILEGED engine the caller hands in (the wrapper resolves
ALEMBIC_DATABASE_URL, the §5.3 owner bypass; no RLS write-policy actor
theater — chunks are never written here, only by the backfill CLI).

DECISION 1: the dev `rag` database stays clean. This script REFUSES it
outright (assert_target_ok) instead of trusting its caller.

Idempotent: previously seeded rows (matched by display name / group /
member name) are deleted first, so a re-run lands the same world.
Run inside the app container; run as a script, not an import — the
sys.path bootstrap below is what `python scripts/eval/...` needs.

    python scripts/eval/pgvector_golden/seed.py
"""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

GOLDEN_DIR = Path(__file__).resolve().parent
CORPUS_DIR = GOLDEN_DIR / "corpus"
MANIFEST_PATH = GOLDEN_DIR / "manifest.json"


def current_database(db):
    from sqlalchemy import text

    return db.execute(text("SELECT current_database()")).scalar_one()


def assert_target_ok(db) -> None:
    """DECISION 1: the dev `rag` database never receives corpus rows or
    eval data — refuse it outright rather than trusting the caller."""
    name = current_database(db)
    if name == "rag":
        raise SystemExit(
            "REFUSING: seed.py was pointed at the dev 'rag' database "
            "(DECISION 1: dev stays clean — no corpus rows, no eval data). "
            "Run the gate in the wrapper's scratch database "
            "(rag_verify_golden): bash scripts/verify/pgvector-golden.sh"
        )


def seed_corpus(db, *, manifest_path: Path | None = None,
                corpus_dir: Path | None = None) -> dict:
    """Insert the manifest world; return
    {"doc_ids": {display_name: id}, "group_id", "member_id", "group",
     "member", "group_doc_names"}.

    Idempotent: rows from a previous seed (same display names / group
    name / member username) are deleted first. Documents are inserted as
    status='indexed' — the shape BOTH consumers need: the backfill CLI
    only re-embeds indexed rows, and PgVectorStore.search only returns
    chunks of indexed documents."""
    import hashlib
    import json
    from uuid import uuid4

    from app.models.document import Document
    from app.models.group import Group, GroupMembership
    from app.models.user import User
    from sqlalchemy import delete, text

    manifest_path = manifest_path or MANIFEST_PATH
    corpus_dir = corpus_dir or CORPUS_DIR
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    corpus_files = sorted(
        p for p in corpus_dir.iterdir() if p.suffix in (".md", ".txt"))
    group_doc_names = set(manifest["group_docs"])
    missing = group_doc_names - {p.name for p in corpus_files}
    if missing:
        raise SystemExit(
            f"REFUSING: manifest group_docs missing from the corpus: {sorted(missing)}")

    sample_docs = manifest["sample_docs"]
    seeded_names = [p.name for p in corpus_files] + \
        [d["display_name"] for d in sample_docs]

    # idempotent replace — children before parents (documents RESTRICT the
    # group; uploaded_by/added_by FKs are SET NULL so order still holds)
    db.execute(delete(Document).where(
        Document.display_name.in_(seeded_names)))
    db.execute(text(
        "DELETE FROM group_memberships WHERE group_id IN"
        " (SELECT id FROM groups WHERE name = :g)"
        " OR user_id IN (SELECT id FROM users WHERE username = :u)"),
        {"g": manifest["group"], "u": manifest["member"]})
    db.execute(delete(Group).where(Group.name == manifest["group"]))
    db.execute(delete(User).where(User.username == manifest["member"]))

    group = Group(name=manifest["group"], kind="project_team", is_active=True)
    member = User(username=manifest["member"],
                  # the member never logs in: the gate builds its
                  # AccessContext directly from the row's id
                  password_hash="! golden-gate: no login",
                  role="user", is_active=True)
    db.add_all([group, member])
    db.flush()
    db.add(GroupMembership(group_id=group.id, user_id=member.id, role="editor"))

    def corpus_doc(path: Path, *, scope: str) -> Document:
        raw = path.read_bytes()
        return Document(
            scope=scope,
            group_id=group.id if scope == "group" else None,
            display_name=path.name,
            # ABSOLUTE (resolved here): the backfill's Path(storage_path)
            # must find the file from any working directory.
            storage_path=str(path.resolve()),
            checksum=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw),
            mime_suffix=path.suffix[:16] or None,
            status="indexed",
        )

    docs: list[Document] = []
    for path in corpus_files:
        scope = "group" if path.name in group_doc_names else "org"
        docs.append(corpus_doc(path, scope=scope))
    for entry in sample_docs:
        # the manifest string VERBATIM (a relative uploads/… path —
        # resolved against the container CWD by the backfill, never here;
        # never re-rendered through Path(), which would flip the slashes
        # on Windows and break the row's round-trip fidelity)
        raw_path = entry["storage_path"]
        try:
            raw = Path(raw_path).read_bytes()
            checksum, size = hashlib.sha256(raw).hexdigest(), len(raw)
        except OSError:  # absent on CI checkouts — the row still carries
            checksum, size = uuid4().hex, 0  # the REFERENCE (b451d37)
        docs.append(Document(
            scope="org", display_name=entry["display_name"],
            storage_path=raw_path, checksum=checksum, size_bytes=size,
            mime_suffix=Path(raw_path).suffix[:16] or None,
            status="indexed",
        ))
    db.add_all(docs)
    db.flush()  # server-side uuidv7 ids are assigned at flush

    doc_ids = {d.display_name: d.id for d in docs}
    db.commit()
    return {
        "doc_ids": doc_ids,
        "group_id": group.id,
        "member_id": member.id,
        "group": manifest["group"],
        "member": manifest["member"],
        "group_doc_names": sorted(group_doc_names),
    }


def main() -> int:
    import os

    from app.core.config import get_settings
    from app.core.db import get_sessionmaker

    owner_url = os.environ.get("ALEMBIC_DATABASE_URL") or get_settings().database_url
    db = get_sessionmaker(owner_url)()
    try:
        assert_target_ok(db)
        world = seed_corpus(db)
    finally:
        db.close()
    print(f"seeded group '{world['group']}' with editor member '{world['member']}'")
    print(f"seeded {len(world['doc_ids'])} documents "
          f"({len(world['group_doc_names'])} group-scope: "
          f"{', '.join(world['group_doc_names'])})")
    for name in sorted(world["doc_ids"]):
        print(f"  {world['doc_ids'][name]}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
