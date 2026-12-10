#!/usr/bin/env bash
# =============================================================================
# scripts/verify/pgvector-golden.sh — the P6 golden-question gate (DECISION #10)
#
# Disposable by design: an isolated SCRATCH database (rag_verify_golden,
# DECISION 1) is created, bootstrapped (extension + two-role split), seeded
# (scripts/eval/pgvector_golden/seed.py), backfilled (python -m app.cli
# backfill-chunks — the owner role, §5.3), gated
# (scripts/eval/run_golden_gate.py), and DROPPED by the EXIT trap. The dev
# `rag` database is probed BEFORE and AFTER and must be UNCHANGED
# (document_chunks 0, documents 4 — DECISION 1: dev stays clean).
#
# ZERO Pinecone (DECISION 2): the container gets PINECONE_API_KEY BLANKED,
# so an accidental Pinecone touch raises loudly instead of silently
# succeeding. The proof is printed for the evidence.
# ZERO LLM calls: every budgeted call is an EMBEDDING, disclosed below:
#   - ~14 corpus/sample documents × their chunk counts (the backfill step
#     prints per-document counts; the scratch count is re-probed by row);
#   - 23 query embeddings (one per question).
#
# Preflight (host side): the two sample-KB uploads/ files referenced by
# manifest.json must EXIST — the hermetic test suite deliberately does NOT
# assert their existence (uploads/ is git-ignored operator data; b451d37),
# so THIS wrapper owns the live check and the evidence records it.
#
# The gate's markdown report is written to a per-run temp file and printed;
# docs/evidence/pgvector-golden.md transcribes it (P6.4).
# =============================================================================
set -u
cd "$(dirname "$0")/../.."
if [ -n "${MSYS_NO_PATHCONV:-}" ]; then
  echo "REFUSING: MSYS_NO_PATHCONV is exported globally - it breaks this script's MSYS path handling. Unset it first." >&2
  exit 1
fi
dc() { MSYS2_ARG_CONV_EXCL="*" docker "$@"; }

DB=enterprise-agentic-rag-db-1
APP=rag-verify-golden
DBV=rag_verify_golden
NET=enterprise-agentic-rag_default
TMP=$(mktemp -d)

cleanup() {
  docker rm -f $APP >/dev/null 2>&1
  dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null 2>&1
  rm -rf "$TMP"   # the run's own mktemp dir — the allowed delete
}
trap cleanup EXIT

die() { echo "REFUSING: $*" >&2; exit 1; }

# .env values with COMPOSE dotenv semantics: raw `sed` passes through what
# the compose parser strips — one pair of surrounding quotes and CR from
# CRLF lines. Found live on this wrapper's first runs: the quoted
# OPENAI_API_KEY reached the embeddings API with literal quotes (401
# invalid_api_key — the key itself was fine), and a \r would poison any
# value the same way. Both role passwords happen to be unquoted today;
# the helper keeps the extraction correct if the operator quotes them.
env_val() { # $1 = KEY name → the value compose would interpolate
  local v
  v=$(sed -n "s/^$1=//p" .env | head -n 1) || return 1
  v="${v%$'\r'}"
  case "$v" in
    \"*\") v="${v#\"}"; v="${v%\"}" ;;
    \'*\') v="${v#\'}"; v="${v%\'}" ;;
  esac
  printf '%s' "$v"
}

# --- preflights ---------------------------------------------------------------
[ -f .env ] || die ".env not found (the wrapper runs on the operator host)"
OPENAI_KEY=$(env_val OPENAI_API_KEY)
OWNER_PW=$(env_val RAG_OWNER_PASSWORD)
APP_PW=$(env_val RAG_APP_PASSWORD)
[ -n "$OPENAI_KEY" ] || die "OPENAI_API_KEY missing/empty in .env — the gate needs query + corpus embeddings (disclosed)"
[ -n "$OWNER_PW" ] || die "RAG_OWNER_PASSWORD missing in .env (the P4 two-role split)"
[ -n "$APP_PW" ] || die "RAG_APP_PASSWORD missing in .env (the P4 two-role split)"
dc exec $DB pg_isready -U rag -d rag >/dev/null 2>&1 || die "the compose db container is not running"

echo "--- preflight: sample-KB files referenced by manifest.json (the live check b451d37 moved out of the hermetic suite) ---"
# The manifest paths are extracted with sed, NOT host python: python on
# Windows translates \n to \r\n on piped stdout, and a trailing \r makes
# every [ -f ] test fail (found live on the wrapper's first run — the
# preflight refused exactly as designed; the files were present).
SAMPLE_MISSING=0
while IFS= read -r sp; do
  sp="${sp%$'\r'}"   # defensive: strip any CR before testing
  if [ -f "$sp" ]; then echo "  ok: $sp"; else echo "  MISSING: $sp"; SAMPLE_MISSING=1; fi
done < <(sed -n 's/.*"storage_path": "\([^"]*\)".*/\1/p' scripts/eval/pgvector_golden/manifest.json)
[ "$SAMPLE_MISSING" -eq 0 ] || die "sample-KB files missing — the gate must cover the real corpus (H6)"

# --- DECISION 1 guard: dev `rag` BEFORE ---------------------------------------
DEV_CHUNKS_BEFORE=$(dc exec $DB psql -U rag -d rag -Atc "SELECT count(*) FROM document_chunks")
DEV_DOCS_BEFORE=$(dc exec $DB psql -U rag -d rag -Atc "SELECT count(*) FROM documents")
echo "--- dev 'rag' guard BEFORE: document_chunks=$DEV_CHUNKS_BEFORE documents=$DEV_DOCS_BEFORE (expect 0 / 4) ---"

# --- the isolated scratch database ---------------------------------------------
echo "--- scratch database $DBV: create + bootstrap (extension, two roles, RLS grants) ---"
dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null
dc exec $DB createdb -U rag $DBV >/dev/null
dc exec $DB psql -U rag -d $DBV -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  -v owner_pw="$OWNER_PW" -v app_pw="$APP_PW" \
  < scripts/sql/bootstrap-existing.sql >/dev/null || die "bootstrap-existing.sql failed"
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  < scripts/sql/rls-bootstrap.sql >/dev/null || die "rls-bootstrap.sql failed"

# --- the throwaway container (repo bind-mount; NO port publish, no HTTP) ------
echo "--- throwaway container $APP (PINECONE_API_KEY blanked — DECISION 2) ---"
REPO_WIN=$(cygpath -w "$PWD")
docker rm -f $APP >/dev/null 2>&1
dc run -d --name $APP --network $NET \
  -v "${REPO_WIN}:/app" \
  -e DATABASE_URL="postgresql+psycopg://rag_app:$APP_PW@db:5432/$DBV" \
  -e ALEMBIC_DATABASE_URL="postgresql+psycopg://rag_owner:$OWNER_PW@db:5432/$DBV" \
  -e OPENAI_API_KEY="$OPENAI_KEY" \
  -e PINECONE_API_KEY="" \
  -e APP_ENV=development -e RUN_MIGRATIONS_ON_STARTUP=false \
  -e ENABLE_WEB_FALLBACK=false \
  enterprise-agentic-rag-app:latest sleep infinity >/dev/null
BLANKED=$(dc exec $APP sh -c 'echo -n "${PINECONE_API_KEY}" | wc -c')
echo "  PINECONE_API_KEY inside the container: $BLANKED byte(s) of content — blank (DECISION 2 proven)"

echo "---- migrations (owner role) ----"
dc exec -i $APP python - <<'PY' || die "migrations failed"
from alembic import command
from alembic.config import Config

cfg = Config()
cfg.set_main_option("script_location", "/app/migrations")
command.upgrade(cfg, "head")
print("alembic head reached")
PY

echo "---- seed (privileged/owner engine; rows only, no chunks) ----"
dc exec $APP python /app/scripts/eval/pgvector_golden/seed.py || die "seeding failed"

echo "---- backfill (owner role; REAL embeddings — one per chunk, disclosed) ----"
dc exec $APP python -m app.cli backfill-chunks || die "backfill failed"
CHUNKS=$(dc exec $DB psql -U rag -d $DBV -Atc "SELECT count(*) FROM document_chunks")
echo "  corpus embeddings spent: $CHUNKS (exact document_chunks row count)"

echo "---- gate (REAL query embeddings — one per question, disclosed) ----"
GATE_OUT=$(dc exec $APP python /app/scripts/eval/run_golden_gate.py)
GATE_RC=$?
printf '%s\n' "$GATE_OUT" | tee "$TMP/golden-gate-report.md"
echo "  query embeddings spent: $(grep -c '^| gq-' "$TMP/golden-gate-report.md" || true) (one per question)"

# --- DECISION 1 guard: dev `rag` AFTER -----------------------------------------
DEV_CHUNKS_AFTER=$(dc exec $DB psql -U rag -d rag -Atc "SELECT count(*) FROM document_chunks")
DEV_DOCS_AFTER=$(dc exec $DB psql -U rag -d rag -Atc "SELECT count(*) FROM documents")
echo "--- dev 'rag' guard AFTER: document_chunks=$DEV_CHUNKS_AFTER documents=$DEV_DOCS_AFTER (must equal BEFORE) ---"
if [ "$DEV_CHUNKS_BEFORE" != "$DEV_CHUNKS_AFTER" ] || [ "$DEV_DOCS_BEFORE" != "$DEV_DOCS_AFTER" ]; then
  echo "FAIL: the dev database CHANGED during the gate run — DECISION 1 violated"; exit 1
fi

echo "=============================================================="
if [ "$GATE_RC" -eq 0 ]; then
  echo "GOLDEN GATE: PASS (report: $TMP/golden-gate-report.md)"
else
  echo "GOLDEN GATE: FAIL — P7 stays closed (docs/tasks/pgvector-p6.md P6.3c)"
fi
echo "=============================================================="
exit "$GATE_RC"
