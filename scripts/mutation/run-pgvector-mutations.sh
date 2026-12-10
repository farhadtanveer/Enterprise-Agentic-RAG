#!/usr/bin/env bash
# =============================================================================
# scripts/mutation/run-pgvector-mutations.sh — the consolidated RLS/store
# mutation pass (pgvector P7.5, docs/tasks/pgvector-p7.md; design §11.7).
#
# Mutants (every one must be KILLED — a survivor is a suite gap):
#   M-V1  org branch dropped from the read predicate (vector_backend)
#   M-V2  private owner-compare inverted                        (vector_backend)
#   M-V3  g.is_active dropped from the group branch             (vector_backend)
#   M-V4  status='indexed' dropped from the read predicate      (vector_backend)
#   M-V5  set_config('app.user_id') skipped in _begin           (vector_backend)
#   M-V6  the p_ parameter shadowing reintroduced               (migration 0008 SQL)
#   M-V7  the chunk INSERT policy's check neutralized           (migration 0007 SQL)
#   (M-V8/M-V9 land with P8's copy/replace features; M-V10 was killed by
#    the P6 golden-gate red-run — cited, not re-run.)
#
# EVERY mutant runs against a THROWAWAY database (rag_verify_mut):
# created, bootstrapped (extension + two-role), and migrated from the
# MUTATED files by the suite's own conftest (alembic upgrade head) — a
# mutated MIGRATION file can only be exercised on a fresh schema, and a
# uniform scratch shape keeps the harness simple. The suite selection is
# the kill-proof set: the RLS bypass/write-policy suite + the both-backend
# contract suite. The trap restores every backed-up file (A5.3 _lib.sh
# rules) and drops the scratch database.
# =============================================================================
set -u
cd "$(dirname "$0")/../.."
source scripts/mutation/_lib.sh

NET=enterprise-agentic-rag_default
DB=enterprise-agentic-rag-db-1
DBV=rag_verify_mut
dc() { MSYS2_ARG_CONV_EXCL="*" docker "$@"; }
SCRATCH_TEST_URL=""
SCRATCH_AL_URL=""
SCRATCH_ADMIN_URL=""
CURRENT_DB=""

env_val() {
  local v
  v=$(sed -n "s/^$1=//p" .env | head -n 1) || return 1
  v="${v%$'\r'}"
  case "$v" in
    "*") v="${v#\"}"; v="${v%\"}" ;;
    '*'*) v="${v#'}"; v="${v%\'}" ;;
  esac
  printf '%s' "$v"
}

scratch_teardown() { # drop the CURRENT scratch db (idempotent)
  if [ -n "$CURRENT_DB" ]; then
    dc exec $DB dropdb -U rag --if-exists "$CURRENT_DB" >/dev/null 2>&1
    CURRENT_DB=""
  fi
}

scratch_setup() { # fresh scratch db, bootstrapped, NOT yet migrated
  scratch_teardown
  CURRENT_DB="$DBV"
  dc exec $DB psql -U rag -d postgres -c "DROP DATABASE IF EXISTS $DBV" >/dev/null 2>&1
  dc exec $DB createdb -U rag $DBV >/dev/null
  dc exec $DB psql -U rag -d $DBV -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null
  dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
    -v owner_pw="$OWNER_PW" -v app_pw="$APP_PW" \
    < scripts/sql/bootstrap-existing.sql >/dev/null || mutation_die "bootstrap-existing.sql failed"
  dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
    < scripts/sql/rls-bootstrap.sql >/dev/null || mutation_die "rls-bootstrap.sql failed"
  SCRATCH_TEST_URL="postgresql+psycopg://rag_app:$APP_PW@db:5432/$DBV"
  SCRATCH_AL_URL="postgresql+psycopg://rag_owner:$OWNER_PW@db:5432/$DBV"
  SCRATCH_ADMIN_URL="postgresql+psycopg://rag:$POSTGRES_PW@db:5432/$DBV"
}

run_kill_suite() { # the kill-proof selection on the scratch db → 0 iff KILLED
  docker compose --profile test run --rm \
    -e TEST_DATABASE_URL="$SCRATCH_TEST_URL" \
    -e ALEMBIC_DATABASE_URL="$SCRATCH_AL_URL" \
    -e TEST_ADMIN_URL="$SCRATCH_ADMIN_URL" \
    test python -m pytest \
    tests/security/test_document_chunks_rls.py tests/test_vectorstore_contract.py \
    -q -p no:cacheprovider >/dev/null 2>&1
}

mutation_preflight

OWNER_PW=$(env_val RAG_OWNER_PASSWORD)
APP_PW=$(env_val RAG_APP_PASSWORD)
POSTGRES_PW=$(env_val POSTGRES_PASSWORD)
[ -n "$OWNER_PW" ] && [ -n "$APP_PW" ] && [ -n "$POSTGRES_PW" ] || mutation_die "role/bootstrap passwords missing in .env"
docker exec $DB pg_isready -U rag -d rag >/dev/null 2>&1 || mutation_die "the compose db container is not running"

VB=app/rag/vector_backend.py
M07=migrations/versions/20261123_0007_document_chunks_rls.py
M08=migrations/versions/20261207_0008_chunks_rls_manage_scopes.py

# --- the mutants (file, unique anchor, mutated text, label) --------------------
declare -a LABELS ANCHORS REPLACEMENTS FILES
FILES+=("$VB");      ANCHORS+=("\"   AND (d.scope = 'org'\"");           REPLACEMENTS+=("\"   AND (d.scope = 'never-matches' -- M-V1: org branch dropped\""); LABELS+=("M-V1 org branch dropped from the read predicate")
FILES+=("$VB");      ANCHORS+=("(d.scope = 'private' AND d.owner_id = :uid)");  REPLACEMENTS+=("(d.scope = 'private' AND d.owner_id != :uid)"); LABELS+=("M-V2 private owner-compare inverted")
FILES+=("$VB");      ANCHORS+=("               AND g.is_active)))");            REPLACEMENTS+=("               AND true)))  -- M-V3: is_active dropped"); LABELS+=("M-V3 g.is_active dropped from the group branch")
FILES+=("$VB");      ANCHORS+=("\" WHERE d.status = 'indexed'\"");           REPLACEMENTS+=("\" WHERE true -- M-V4: status gate dropped\""); LABELS+=("M-V4 status='indexed' dropped")
FILES+=("$VB");      ANCHORS+=("        if context is not None and context.user is not None:"); REPLACEMENTS+=("        if False:  # M-V5: identity never set"); LABELS+=("M-V5 SET LOCAL identity skipped in _begin")
FILES+=("$M08");     ANCHORS+=("                JOIN users u ON u.id = m.user_id
                WHERE m.group_id = p_group_id AND m.user_id = p_uid"); REPLACEMENTS+=("                JOIN users u ON u.id = m.user_id
                WHERE m.group_id = group_id AND m.user_id = p_uid"); LABELS+=("M-V6 p_group_id shadowing reintroduced (0008 read fn)")
FILES+=("$M07");     ANCHORS+=("FOR INSERT TO rag_app
      WITH CHECK (app_can_manage_chunk("); REPLACEMENTS+=("FOR INSERT TO rag_app
      WITH CHECK (true OR app_can_manage_chunk("); LABELS+=("M-V7 chunk INSERT policy check neutralized (0007)")

echo "=============================================================="
echo "PGVECTOR RLS MUTATION PASS — $(date -u '+%Y-%m-%d %H:%M:%SZ')"
echo "=============================================================="

KILLED=0; SURVIVED=0
FAILED_NAMES=""
for i in "${!LABELS[@]}"; do
  f="${FILES[$i]}"; a="${ANCHORS[$i]}"; r="${REPLACEMENTS[$i]}"; label="${LABELS[$i]}"
  echo "---- $label"
  mutation_backup "$f"
  if ! patch_file "$f" "$a" "$r"; then
    echo "SURVIVED  $label  (PATCH-FAILED — anchor drifted; fix the harness, never the test)"
    FAILED_NAMES="$FAILED_NAMES ${label}(PATCH-FAILED)"
    SURVIVED=$((SURVIVED+1)); mutation_restore "$f"; continue
  fi
  scratch_setup
  if run_kill_suite; then
    echo "SURVIVED  $label  (the suite did NOT catch the mutation)"
    FAILED_NAMES="$FAILED_NAMES ${label}"
    SURVIVED=$((SURVIVED+1))
  else
    echo "KILLED    $label"
    KILLED=$((KILLED+1))
  fi
  mutation_restore "$f"
  scratch_teardown
done

echo "=============================================================="
echo "RESULT: KILLED=$KILLED SURVIVED=$SURVIVED (of ${#LABELS[@]})"
[ -n "$FAILED_NAMES" ] && echo "NOT KILLED:$FAILED_NAMES"
echo "=============================================================="
mutation_restore_all
scratch_teardown
[ "$SURVIVED" -eq 0 ]
