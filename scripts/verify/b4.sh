#!/usr/bin/env bash
# =============================================================================
# scripts/verify/b4.sh — B4 live verification (Part 3 of the review mandate)
#
# P7.4 (pgvector default): the scratch DB gets the CI-parity two-role
# bootstrap and the container runs as rag_app — RLS exactly as production.
# There is NO Pinecone write path in the product anymore; the per-run
# namespace machinery (A5.4) and the rag-v2/legacy stats guards are removed
# — the rag-v2/legacy exact-id guards live at the P7.4 BATCH level
# (docs/evidence/pgvector-p7-evidence.md).
#
# Per-document verification by EXACT document_chunks ROW probes (psql in
# the scratch DB), never counters or RLS-filtered reads. LLM/embedding
# budget: ONE real chat request (user A retrieves their private doc
# through the full chat path) + real embeddings for the ingested docs
# (the operator CLIs cross the OWNER backend, §5.3); the other retrieval
# proofs run at retriever level (hash-free — real query embeddings only).
#
# Re-run:  bash scripts/verify/b4.sh   (needs the OPENAI key in .env)
# =============================================================================
set -u
cd "$(dirname "$0")/../.."
# The curl calls below rely on MSYS path conversion for their /tmp cookie
# jars and the /dev/null sink; a GLOBALLY exported MSYS_NO_PATHCONV breaks
# them silently (found live 2026-11-19: jars landed nowhere -> 401 cascade,
# curl -o /dev/null -> exit 23). Docker calls scope their own exclusion
# inside dc() (MSYS2_ARG_CONV_EXCL); docker cp sites keep a COMMAND-SCOPED
# MSYS_NO_PATHCONV=1 prefix. The global flag must stay unset to run this.
if [ -n "${MSYS_NO_PATHCONV:-}" ]; then
  echo "REFUSING: MSYS_NO_PATHCONV is exported globally - it breaks curl's MSYS paths in this script. Unset it first." >&2
  exit 1
fi
# Git Bash (MSYS) rewrites POSIX-looking arguments into Windows paths before
# external commands see them — container paths like /tmp/orgdoc must survive.
# Scope MSYS path-conversion exclusion to docker calls only (see dc() below):
dc() { MSYS2_ARG_CONV_EXCL="*" docker "$@"; }

NET=enterprise-agentic-rag_default
DB=enterprise-agentic-rag-db-1
APP=rag-verify-b4
APP_CAPS=rag-verify-b4-caps
DBV=rag_verify_b4
PORT=8082; PORT_CAPS=8085
BASE=http://127.0.0.1:$PORT
TMP=$(mktemp -d)
PASS=0; FAIL=0; SKIPPED=0
ADMIN_PW="Verify-Boss-Passphrase-B4"
USER_PW="B4-User-Passphrase-8"

ck() { local d="$1" e="$2" a="$3"
  if [ -z "$e" ] || [ -z "$a" ]; then echo "FAIL  $d  (EMPTY expected/actual — upstream step failed)"; FAIL=$((FAIL+1)); return; fi
  if [ "$e" = "$a" ]; then echo "PASS  $d  (expected=$e actual=$a)"; PASS=$((PASS+1))
  else echo "FAIL  $d  (expected=$e actual=$a)"; FAIL=$((FAIL+1)); fi; }
ckc() { local d="$1" n="$2" h="$3"
  if [ -z "$n" ] || [ -z "$h" ]; then echo "FAIL  $d  (EMPTY needle/haystack — upstream step failed)"; FAIL=$((FAIL+1)); return; fi
  if printf '%s' "$h" | grep -qi "$n"; then echo "PASS  $d  (found: $n)"; PASS=$((PASS+1))
  else echo "FAIL  $d  (missing: $n)"; FAIL=$((FAIL+1)); fi; }
ckn() { local d="$1" n="$2" h="$3"
  if [ -z "$n" ] || [ -z "$h" ]; then echo "FAIL  $d  (EMPTY needle/haystack — upstream step failed)"; FAIL=$((FAIL+1)); return; fi
  if printf '%s' "$h" | grep -qi "$n"; then echo "FAIL  $d  (found forbidden: $n)"; FAIL=$((FAIL+1))
  else echo "PASS  $d  (absent: $n)"; PASS=$((PASS+1)); fi; }
note() { echo "---- $*"; }
psql() { dc exec $DB psql -U rag -d $DBV -Atc "$1"; }
# P7.4: the product default is pgvector — the scratch DB gets the CI-parity
# two-role split and the app containers run as rag_app (RLS exactly as
# production). env_val applies COMPOSE dotenv semantics (strip one pair of
# surrounding quotes + CR) — raw sed passes quotes through and poisoned the
# golden wrapper's OpenAI key (401) on its first runs.
env_val() {
  local v
  v=$(sed -n "s/^$1=//p" .env | head -n 1) || return 1
  v="${v%$''}"
  case "$v" in
    "*") v="${v#\"}"; v="${v%\"}" ;;
    '*'*) v="${v#'}"; v="${v%'}" ;;
  esac
  printf '%s' "$v"
}
OWNER_PW=$(env_val RAG_OWNER_PASSWORD)
APP_PW=$(env_val RAG_APP_PASSWORD)
[ -n "$OWNER_PW" ] && [ -n "$APP_PW" ] || { echo "REFUSING: RAG_OWNER_PASSWORD/RAG_APP_PASSWORD missing in .env (the P4 two-role split)" >&2; exit 1; }

# python helpers that run INSIDE the app container (repo bind mount + env set).
# P7.4: chunk visibility checks run through the STORE under an explicit
# AccessContext (the honest RLS read, the same shape production uses) —
# never a context-less count (the P4 lesson: it sees only org rows).
chunks_for() { dc exec -i $APP python -c "
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.rag.vector_backend import PgVectorStore
from app.services.access import AccessContext
from tests.test_vectorstore_contract import _HashEmbedder
import sys
uid = sys.argv[1]
q = sys.argv[2]
store = PgVectorStore(session_factory=get_sessionmaker(get_settings().database_url),
                      embedder=_HashEmbedder())
hits = store.search(q, context=AccessContext(user=uid) if uid != 'ORG' else None,
                    k=50)
print(' '.join(sorted(str(h.metadata['doc_id']) for h in hits)))
" "$1" "$2" 2>/dev/null; }

cleanup() {
  # P7.4: the per-run Pinecone namespace trap is GONE — no Pinecone write
  # path exists on the pgvector default.
  docker rm -f $APP $APP_CAPS >/dev/null 2>&1
  dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null 2>&1
  rm -rf "$TMP"
}
trap cleanup EXIT

echo "=============================================================="
echo "B4 LIVE VERIFICATION — $(date -u '+%Y-%m-%d %H:%M:%SZ') — disposable db $DBV (pgvector, two-role)"
echo "=============================================================="

# --- old-namespace baseline (must not change across the whole run) ------------
docker rm -f $APP $APP_CAPS >/dev/null 2>&1   # defensive: stale runs must not block bring-up
dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null 2>&1
dc exec $DB createdb -U rag $DBV >/dev/null
# P7.4: pgvector + the CI-parity two-role bootstrap in EVERY scratch DB
dc exec $DB psql -U rag -d $DBV -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  -v owner_pw="$OWNER_PW" -v app_pw="$APP_PW" \
  < scripts/sql/bootstrap-existing.sql >/dev/null || { echo "REFUSING: bootstrap-existing.sql failed" >&2; exit 1; }
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  < scripts/sql/rls-bootstrap.sql >/dev/null || { echo "REFUSING: rls-bootstrap.sql failed" >&2; exit 1; }
REPO_WIN=$(cygpath -w "$PWD")
dc run -d --name $APP --network $NET -p 127.0.0.1:$PORT:8080 \
  -v "${REPO_WIN}:/app" \
  -e DATABASE_URL="postgresql+psycopg://rag_app:$APP_PW@db:5432/$DBV" \
  -e ALEMBIC_DATABASE_URL="postgresql+psycopg://rag_owner:$OWNER_PW@db:5432/$DBV" \
  -e RUN_MIGRATIONS_ON_STARTUP=true -e COOKIE_SECURE=false -e APP_ENV=development \
  -e ADMIN_API_KEY=verify-admin-key -e LOGIN_RATE_LIMIT_PER_MINUTE=1000 \
  enterprise-agentic-rag-app:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8080 >/dev/null
for i in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/health)" = "200" ] && break; sleep 2
done
ck "disposable app healthy" "200" "$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/health)"

# --- fixture data + users ------------------------------------------------------
mkdir -p "$TMP/orgdir"
printf 'Company VPN handbook.\nThe finance policy system is accessed via the intranet portal.\nSubmit an access request form to IT security to get finance policy permissions.\n' > "$TMP/orgdir/vpn-handbook.txt"
printf 'PRIVATE POLICY NOTES (owned by user A).\nThe secret verification phrase for finance access is: AMBER-CORVID-42.\nContact data protection before sharing outside the company.\n' > "$TMP/policy-notes.txt"
BOOTSTRAP_OUT=$(printf "verifyboss4\n$ADMIN_PW\n$ADMIN_PW\n" | dc exec -i $APP python -m app.cli bootstrap-admin 2>&1 | tail -1)
echo "      bootstrap: $BOOTSTRAP_OUT"
USERS_OUT=$(dc exec -i $APP python -c "
from app.core.db import get_sessionmaker
from app.services import users
db = get_sessionmaker()()
for name in ('checkb4usera', 'checkb4userb'):
    users.create_user(db, name, password='$USER_PW')
db.commit(); db.close()
print('users ok')
" 2>&1 | tail -1)
echo "      users: $USERS_OUT"

# ===== ingest org + private docs (D15-style CLI) ================================
note "CHECK ingest: org doc + private doc for A (real embeddings, test namespace)"
dc cp "$(cygpath -w "$TMP/orgdir")" $APP:/tmp/orgdoc >/dev/null
dc exec -i $APP sh -c "ls -la /tmp/orgdoc" 2>&1 | head -3 | sed 's/^/      cp-check: /'
ORG_OUT=$(dc exec -i $APP python -m app.cli ingest-org /tmp/orgdoc 2>&1 | tail -1)
echo "      org ingest raw: $ORG_OUT"
ckc "org doc indexed" "org document" "$ORG_OUT"
ORG_DOC_ID=$(printf '%s' "$ORG_OUT" | grep -o '[0-9a-f-]\{36\}' | head -1)
# A's file must be NAMED policy-notes.txt for the same-filename collision check,
# but the ORIGINAL /tmp/policy-notes.txt stays untouched as the chunk-id
# recompute source — so A ingests from a dedicated directory.
dc cp "$(cygpath -w "$TMP/policy-notes.txt")" $APP:/tmp/policy-notes-A.txt >/dev/null
dc exec -i $APP sh -c "mkdir -p /tmp/adir && cp /tmp/policy-notes-A.txt /tmp/adir/policy-notes.txt" >/dev/null
PA_OUT=$(dc exec -i $APP python -m app.cli ingest-private /tmp/adir/policy-notes.txt --owner checkb4usera 2>&1 | tail -1)
echo "      A ingest raw: $PA_OUT"
ckc "private doc A indexed" "private document" "$PA_OUT"
PA_DOC_ID=$(printf '%s' "$PA_OUT" | grep -o '[0-9a-f-]\{36\}' | head -1)
CH_TOTAL=$(psql "SELECT count(*) FROM document_chunks;")
ck "scratch chunks populated (org + A private documents)" "YES" "$([ "$CH_TOTAL" -gt 0 ] && echo YES || echo NO)"
echo "      document_chunks rows after org+A ingest: $CH_TOTAL"

# ===== same filename, second owner: no collision ================================
note "CHECK same-filename upload by two owners"
dc exec -i $APP sh -c "mkdir -p /tmp/bdir && printf 'PRIVATE POLICY NOTES owned by user B, different content entirely.\nB keeps their own notes about the fleet vehicles policy.\n' > /tmp/bdir/policy-notes.txt" >/dev/null
PB_OUT=$(dc exec -i $APP python -m app.cli ingest-private /tmp/bdir/policy-notes.txt --owner checkb4userb 2>&1 | tail -1)
echo "      B ingest raw: $PB_OUT"
PB_DOC_ID=$(printf '%s' "$PB_OUT" | grep -o '[0-9a-f-]\{36\}' | head -1)
ck "two docs share display_name, distinct ids" "2" "$(psql "SELECT count(*) FROM documents WHERE display_name='policy-notes.txt';")"
ck "distinct document ids for same filename" "2" "$(psql "SELECT count(DISTINCT id) FROM documents WHERE display_name='policy-notes.txt';")"
CH_ALL=$(psql "SELECT count(*) FROM document_chunks;")
ck "same filename two owners: chunk count grew by exactly B's chunks" "$((CH_TOTAL + $(psql "SELECT COALESCE(chunk_count,0) FROM documents WHERE id='$PB_DOC_ID';"))) " "$((CH_ALL)) "

# ===== full chat path: A retrieves THEIR private doc (real graph, 1 call) ======
note "CHECK retrieval ACL: user A full chat path (REAL graph call)"
login() { curl -s -c "$TMP/$1" -o /dev/null -X POST $BASE/api/auth/login \
  -H "Content-Type: application/json" -d "{\"username\":\"$2\",\"password\":\"$3\"}"; }
csrf_of() { awk '/csrf/{print $NF}' "$TMP/$1" | tail -1; }
login jara checkb4usera "$USER_PW"; CSRA=$(csrf_of jara)
echo "      app cookie_secure setting: $(dc exec -i $APP python -c 'from app.core.config import get_settings; print(get_settings().cookie_secure)' 2>&1 | tail -1)"
echo "      login Set-Cookie: $(curl -si -X POST $BASE/api/auth/login -H 'Content-Type: application/json' -d "{\"username\":\"checkb4usera\",\"password\":\"$USER_PW\"}" | grep -i '^set-cookie' | sed -E 's/(sid|csrf)=[^;]*/\1=<redacted>/g' | tr '\n' ';')"
echo "      A login check: $(curl -s -b "$TMP/jara" -o /dev/null -w '%{http_code}' $BASE/api/me); login body probe: $(curl -s -X POST $BASE/api/auth/login -H 'Content-Type: application/json' -d "{\"username\":\"checkb4usera\",\"password\":\"$USER_PW\"}" | head -c 120)"
CONV=$(curl -s -b "$TMP/jara" -X POST $BASE/api/conversations -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRA" -d '{"title":"b4 acl"}')
CONV_ID=$(printf '%s' "$CONV" | grep -o '"id":"[^"]*"' | head -1 | cut -d'"' -f4)
CHAT=$(curl -s --max-time 180 -b "$TMP/jara" -X POST "$BASE/api/conversations/$CONV_ID/messages" \
  -H "Content-Type: application/json" -H "X-CSRF-Token: $CSRA" \
  -d '{"question":"How do I get access to the finance policy system?"}')
echo "      A chat raw (first 200 chars): $(printf '%s' "$CHAT" | head -c 200)"
echo "      A conv id: $CONV_ID; A login check: $(curl -s -b "$TMP/jara" -o /dev/null -w '%{http_code}' $BASE/api/me)"
ckc "A's chat succeeded through the graph" '"status":"ok"' "$CHAT"
ckc "A's answer cites THEIR private doc" "policy-notes" "$CHAT"
TR=$(printf '%s' "$CHAT" | grep -o '"source_used":"[^"]*"' | head -1)
echo "      A's chat source_used: $TR"
ckc "A's chat used the private KB" "private_kb" "$TR"

# ===== B must NOT receive A's private chunk (retriever-level, same filter code) =
note "CHECK retrieval ACL: user B + legacy org-only + fail-closed (retriever-level)"
BRES=$(dc exec -i $APP python -c "
from app.core.db import get_sessionmaker
from app.services import users
from app.rag.vectorstore import get_retriever
from app.services.access import AccessContext
db = get_sessionmaker()()
b = users.get_by_username(db, 'checkb4userb')
a = users.get_by_username(db, 'checkb4usera')
docs = get_retriever(AccessContext(user=b.id)).invoke('finance policy system access')
print('B-DOCS', sorted(d.metadata.get('doc_id','') for d in docs))
docs_a = get_retriever(AccessContext(user=a.id)).invoke('finance policy system access')
print('A-DOCS', sorted(d.metadata.get('doc_id','') for d in docs_a))
" 2>&1)
echo "      B/A retrieval raw: $(printf '%s' "$BRES" | grep -E '^(B-DOCS|A-DOCS)' | tr '\n' '; ')"
echo "      B/A retrieval stderr tail: $(printf '%s' "$BRES" | grep -vE '^(B-DOCS|A-DOCS)' | tail -2 | tr '\n' '; ')"
BRES=$(printf '%s' "$BRES" | grep -E "^(B-DOCS|A-DOCS)")
B_DOCS=$(printf '%s' "$BRES" | grep '^B-DOCS' | cut -d' ' -f2-)
A_DOCS=$(printf '%s' "$BRES" | grep '^A-DOCS' | cut -d' ' -f2-)
ckc "B's retrieval includes the org doc" "$ORG_DOC_ID" "$B_DOCS"
ckn "B's retrieval EXCLUDES A's private doc" "$PA_DOC_ID" "$B_DOCS"
ckc "A's retrieval includes their private doc" "$PA_DOC_ID" "$A_DOCS"
ckn "A's retrieval excludes B's private doc" "$PB_DOC_ID" "$A_DOCS"
LEGRES=$(dc exec -i $APP python -c "
from app.rag.vectorstore import get_retriever
from app.services.access import ORG_ONLY
docs = get_retriever(ORG_ONLY).invoke('finance policy system access')
print('ORG-DOCS', sorted(d.metadata.get('doc_id','') for d in docs))
" 2>&1 | grep '^ORG-DOCS' | cut -d' ' -f2-)
ckc "ORG_ONLY context sees the org doc" "$ORG_DOC_ID" "$LEGRES"
ckn "ORG_ONLY context NEVER sees private docs" "$PA_DOC_ID" "$LEGRES"
# (the legacy-namespace fail-closed probe was Pinecone-era — its pgvector
# equivalent is pinned offline by the contract suite's audience matrix.)

# ===== re-ingest idempotency (same doc_id replaces itself) =====================
note "CHECK re-ingest idempotency (pgvector replace semantics)"
IDEM_RAW=$(dc exec -i $APP python -c "
from uuid import uuid4
from langchain_core.documents import Document
from app.cli import _operator_backend   # the OWNER backend — the §5.3 operator path
from app.services.access import ORG_ONLY
from app.core.db import get_sessionmaker
from app.services import documents

store = _operator_backend()
# the chunk write needs a REAL documents row (the FK + the RLS policy JOIN
# both refuse phantom documents — the fail-closed shape); the probe uses
# the created row's OWN uuidv7 id, decoupled from the fixture docs
db = get_sessionmaker()()
doc = documents.create_document(db, scope='org', owner_id=None, display_name='idem.txt',
                                storage_path='s/i', checksum='i'*64, size_bytes=1,
                                mime_suffix='.txt')
db.commit(); db.close()
synthetic = str(doc.id)
def chunks():
    return [Document(page_content='Company VPN handbook reingest check.', metadata={'start_index': 0})]
n1 = store.add_chunks(chunks(), doc_id=synthetic, scope='org', owner_id=None,
                      source_name='vpn-handbook.txt', group_id=None, context=ORG_ONLY)
n2 = store.add_chunks(chunks(), doc_id=synthetic, scope='org', owner_id=None,
                      source_name='vpn-handbook.txt', group_id=None, context=ORG_ONLY)
from sqlalchemy import text
from app.core.db import get_sessionmaker
db = get_sessionmaker()()
rows = db.execute(text('SELECT count(*) FROM document_chunks WHERE document_id = :d'), {'d': synthetic}).scalar_one()
db.close()
print('IDEM', n1, n2, rows)
" 2>&1)
echo "      idempotency raw: $(printf '%s' "$IDEM_RAW" | tail -1)"
IDEM=$(printf '%s' "$IDEM_RAW" | grep '^IDEM' | cut -d' ' -f2-)
ck "re-ingest writes land under the same doc_id (chunk count stable)" \
   "1 1 1" "$(printf '%s' "$IDEM")"

# ===== delete A's doc: the ONE-transaction service, chunks CASCADE ==============
note "CHECK delete: ONE transaction removes ONLY A's rows+chunks (§A9.1 since P7)"
DEL=$(dc exec -i $APP python -c "
from app.core.db import get_sessionmaker
from app.services import documents as docs
db = get_sessionmaker()()
d = docs.get_document(db, '$PA_DOC_ID')
docs.delete_document(db, d)   # ONE transaction: row + audit; chunks CASCADE; file removed
db.commit(); db.close()
print('deleted A doc')
" 2>&1 | tail -1)
ckc "A's private doc deleted via the ONE-transaction service" "deleted A doc" "$DEL"
# per-document proof: the chunks are GONE by exact count (privileged probe),
# and only A's rows disappeared (B's same-name doc keeps its chunk count)
AGONE=$(psql "SELECT count(*) FROM document_chunks WHERE document_id='$PA_DOC_ID';")
ck "none of A's chunk rows remain (privileged probe)" "0" "$AGONE"
BOK=$(dc exec -i $APP python -c "
from app.core.db import get_sessionmaker
from app.services import users
from app.rag.vectorstore import get_retriever
from app.services.access import AccessContext
db = get_sessionmaker()()
b = users.get_by_username(db, 'checkb4userb')
docs = get_retriever(AccessContext(user=b.id)).invoke('fleet vehicles policy notes')
print('B-VISIBLE', any(d.metadata.get('doc_id')=='$PB_DOC_ID' for d in docs))
" 2>&1 | grep '^B-VISIBLE' | cut -d' ' -f2)
ck "B's same-name doc still fully visible after A's delete" "True" "$BOK"

# ===== oversize upload -> 413 ===================================================
note "CHECK oversize upload -> 413"
BIG="$TMP/big.txt"; head -c 26999999 /dev/zero | tr '\0' 'a' > "$BIG" 2>/dev/null || printf 'a%.0s' $(seq 1 1000) > "$BIG"
BIGW=$(cygpath -w "$BIG")   # Windows curl.exe cannot read MSYS /tmp paths
ING413=$(curl -s -o /dev/null -w '%{http_code}' --max-time 120 -X POST $BASE/api/ingest \
  -H "X-Admin-Key: verify-admin-key" -F "file=@$BIGW;filename=big.txt")
ck "legacy ingest 26MB (> MAX_UPLOAD_MB=25) -> 413" "413" "$ING413"
NODOC=$(psql "SELECT count(*) FROM documents WHERE display_name='big.txt';")
ck "no document row left behind" "0" "$NODOC"

# P7.4: the old-namespace + rag-v2 guards are BATCH-level read-only probes
# (the product has no Pinecone write path on the pgvector default).

echo "=============================================================="
echo "RESULT: PASS=$PASS FAIL=$FAIL SKIP=$SKIPPED  ($(date -u '+%Y-%m-%d %H:%M:%SZ'))"
echo "=============================================================="
[ "$FAIL" -eq 0 ]
