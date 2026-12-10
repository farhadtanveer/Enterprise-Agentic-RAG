"""P6.2: the committed golden corpus + question set
(docs/tasks/pgvector-p6.md; design §8.2 step 6, DECISION #10).

These gates pin the SHAPE and DISCRIMINATIVE POWER of the cutover gate's
inputs before the gate ever runs:

- ≥10 synthetic corpus documents, each SMALL (CLAUDE.md: verify scripts
  never embed huge synthetic documents — bounded at 6000 chars);
- ≥20 questions, ≥6 German, ≥3 model_number, ≥2 table, ≥3 against the
  two sample-KB documents, ≥2 group-context questions;
- every expected document resolves to a real corpus file or a sample-KB
  document named in the manifest; ids unique; contexts valid.

RED before scripts/eval/pgvector_golden/ exists (recorded in
docs/evidence/pgvector-p6-evidence.md).
"""
import json
from pathlib import Path

import pytest

GOLDEN_DIR = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "pgvector_golden"
CORPUS_DIR = GOLDEN_DIR / "corpus"
SAMPLE_DOCS = {"company_it_handbook.md", "service_desk_runbook.md"}
MAX_DOC_CHARS = 6000


def _manifest():
    return json.loads((GOLDEN_DIR / "manifest.json").read_text(encoding="utf-8"))


def _questions():
    return json.loads((GOLDEN_DIR / "questions.json").read_text(encoding="utf-8"))


def test_corpus_files_exist_and_are_small():
    files = sorted(CORPUS_DIR.glob("*.md")) + sorted(CORPUS_DIR.glob("*.txt"))
    assert len(files) >= 10, f"expected ≥10 synthetic documents, found {len(files)}"
    for f in files:
        size = len(f.read_text(encoding="utf-8"))
        assert 0 < size <= MAX_DOC_CHARS, f"{f.name} is {size} chars (cap {MAX_DOC_CHARS})"
    names = {f.name for f in files}
    group_docs = set(_manifest()["group_docs"])
    assert group_docs <= names, f"manifest group_docs missing from corpus: {group_docs - names}"
    assert len(group_docs) >= 2, "the mixed-scope dimension needs ≥2 group documents"


def test_questions_meet_the_gate_minimums():
    qs = _questions()
    assert len(qs) >= 20, f"DECISION #10 requires ≥20 questions, found {len(qs)}"
    assert len({q["id"] for q in qs}) == len(qs), "question ids must be unique"
    de = [q for q in qs if q["language"] == "de"]
    assert len(de) >= 6, f"≥6 German questions required, found {len(de)}"
    mn = [q for q in qs if q["dimension"] == "model_number"]
    assert len(mn) >= 3, f"≥3 model-number questions required, found {len(mn)}"
    tb = [q for q in qs if q["dimension"] == "table"]
    assert len(tb) >= 2, f"≥2 table questions required, found {len(tb)}"
    sample = [q for q in qs if q["expected"] in SAMPLE_DOCS]
    assert len(sample) >= 3, f"≥3 questions on the sample-KB docs required, found {len(sample)}"
    group_q = [q for q in qs if q["context"]["type"] == "group"]
    assert len(group_q) >= 2, f"≥2 group-context questions required, found {len(group_q)}"


def test_every_expected_document_resolves():
    files = {f.name for f in CORPUS_DIR.iterdir() if f.is_file()}
    expected_pool = files | SAMPLE_DOCS
    manifest = _manifest()
    for q in _questions():
        assert q["expected"] in expected_pool, (
            f"{q['id']}: expected '{q['expected']}' is not a corpus/sample document"
        )
        ctx = q["context"]
        assert ctx["type"] in ("org", "group")
        if ctx["type"] == "group":
            assert ctx["group"] == manifest["group"], (
                f"{q['id']}: unknown group '{ctx['group']}'"
            )
            assert q["expected"] in set(manifest["group_docs"]), (
                f"{q['id']}: group-context question expects '{q['expected']}', "
                "which is not a group document — it would be invisible to "
                "the group member under RLS"
            )
        if ctx["type"] == "org":
            assert q["expected"] not in set(manifest["group_docs"]), (
                f"{q['id']}: org-context question expects the GROUP document "
                f"'{q['expected']}' — invisible under ORG_ONLY"
            )


def test_manifest_pins_sample_doc_paths():
    """The two sample-KB documents enter the scratch DB by REFERENCE to
    their existing uploads/ files (read-only; nothing in uploads/ is
    created or changed). The FILE-EXISTENCE proof is NOT asserted here:
    uploads/ is git-ignored operator data, absent from CI checkouts —
    the live wrapper (scripts/verify/pgvector-golden.sh) pre-flights it
    before seeding and records that in the evidence."""
    manifest = _manifest()
    sample_paths = {d["display_name"]: Path(d["storage_path"]) for d in manifest["sample_docs"]}
    assert set(sample_paths) == SAMPLE_DOCS
    for name, path in sample_paths.items():
        assert path.parts[0] == "uploads", f"{name}: storage_path must stay under uploads/"
    uploads = Path("uploads")
    if not uploads.is_dir():
        pytest.skip("uploads/ is operator data, not present in this checkout (CI)")
    for name, path in sample_paths.items():
        assert path.is_file(), f"{name}: referenced sample file missing: {path}"
