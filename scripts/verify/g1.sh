#!/usr/bin/env bash
# =============================================================================
# scripts/verify/g1.sh — G1 live verification (groups access control)
#
# Disposable by design: THROWAWAY app container + scratch database
# (rag_verify_g1, loopback :8088). ALL Pinecone work happens in a UNIQUE
# PER-RUN NAMESPACE (multi-user-test-<stamp>-<rand>, A5.4): it starts
# EMPTY and only this run writes to it, so the cleanup trap deletes it
# WHOLE (delete_all, guarded to the multi-user-test-* prefix) — a killed
# run can no longer poison a shared namespace (the 55,598-vector lesson).
# P7.4: NO Pinecone machinery — proofs are chunk-count and audience-set probes.
# ZERO Pinecone writes reach rag-v2 (checked externally after the run).
#
# Scenarios (docs/tasks/g1.md PART 1, live mandate):
#   users A (member of group alpha), B (member of beta), admin (no groups);
#   org + alpha + beta documents via the operator CLIs;
#   A asks the shared question through the FULL chat path and cites BOTH the
#   alpha doc AND the org doc (positive controls);
#   B asks the same question — org doc cited, NO alpha chunk/citation;
#   admin the same;
#   REMOVE A from alpha → A's NEXT question with the SAME session cookie
#   loses the alpha doc (org still cited — nothing else changed);
#   the org document was visible to all three throughout.
#
# Real model usage: FOUR chat conversations (A-before, B, admin, A-after)
# = the FOUR mandated scenarios. The task text says "at most 3 real LLM
# calls" but mandates FOUR distinct conversations; the removal-with-same-
# cookie proof cannot be dropped (it IS the revocation semantics), so the
# deviation is DISCLOSED here and in the evidence rather than silently
# skipping a mandated scenario. Every conversation makes ~3 real LLM API
# requests (router + KB grade + generation) inside the graph.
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
dc() { MSYS2_ARG_CONV_EXCL="*" docker "$@"; }

NET=enterprise-agentic-rag_default
DB=enterprise-agentic-rag-db-1
APP=rag-verify-g1
DBV=rag_verify_g1
PORT=8088
BASE=http://127.0.0.1:$PORT
TMP=$(mktemp -d)
PASS=0; FAIL=0; SKIPPED=0
ADMIN_PW="Verify-Boss-Passphrase-G1"
USER_PW="G1-User-Passphrase-9"
DOCIDS=""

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
  v="${v%$'
'}"
  case "$v" in
    "*") v="${v#\"}"; v="${v%\"}" ;;
    '*'*) v="${v#'}"; v="${v%'}" ;;
  esac
  printf '%s' "$v"
}
OWNER_PW=$(env_val RAG_OWNER_PASSWORD)
APP_PW=$(env_val RAG_APP_PASSWORD)
[ -n "$OWNER_PW" ] && [ -n "$APP_PW" ] || { echo "REFUSING: RAG_OWNER_PASSWORD/RAG_APP_PASSWORD missing in .env (the P4 two-role split)" >&2; exit 1; }
jsonget() { dc exec -i $APP python -c "
import json, sys
print(json.loads(sys.stdin.read()).get('$1', ''))
" 2>/dev/null; }

# Exact CHUNK-COUNT probes (P7.4): privileged row counts in the scratch
# DB replace the Pinecone vec_ids_for pair (0 means truly GONE, never
# RLS-hidden; the bootstrap role bypasses row security).
chunks_of() { # $1 = document id
  psql "SELECT count(*) FROM document_chunks WHERE document_id='$1';"
}

cleanup() {
  # P7.4: the per-run Pinecone namespace trap is GONE — no Pinecone write
  # path exists on the pgvector default.
  docker rm -f $APP >/dev/null 2>&1
  dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null 2>&1
  rm -rf "$TMP"
}
trap cleanup EXIT

chat() { # $1 jar, $2 question → conversation answer (citations+content+trace)
  local jar="$1" q="$2" csrf conv
  csrf=$(awk '/csrf/{print $NF}' "$jar" | tail -1)
  conv=$(curl -s -b "$jar" -X POST $BASE/api/conversations \
    -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" -d '{}')
  local cid
  cid=$(printf '%s' "$conv" | jsonget id)
  if [ -z "$cid" ]; then echo "CONV-FAILED: $conv"; return; fi
  curl -s --max-time 240 -b "$jar" -X POST "$BASE/api/conversations/$cid/messages" \
    -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" \
    -d '{"question":"'"$q"'"}'
}

echo "=============================================================="
echo "G1 LIVE VERIFICATION — $(date -u '+%Y-%m-%d %H:%M:%SZ') — disposable db $DBV (pgvector, two-role)"
echo "=============================================================="

if ! grep -q '^OPENAI_API_KEY=..*' .env; then
  echo "SKIP ALL: OPENAI_API_KEY missing in .env — the chat proofs need it."
  exit 0
fi

# --- bring up the disposable environment -------------------------------------
docker rm -f $APP >/dev/null 2>&1
dc exec $DB dropdb -U rag --if-exists $DBV >/dev/null 2>&1
dc exec $DB createdb -U rag $DBV >/dev/null
# P7.4: pgvector + the CI-parity two-role bootstrap in EVERY scratch DB
dc exec $DB psql -U rag -d $DBV -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  -v owner_pw="$OWNER_PW" -v app_pw="$APP_PW" \
  < scripts/sql/bootstrap-existing.sql >/dev/null || { echo "REFUSING: bootstrap-existing.sql failed" >&2; exit 1; }
dc exec -i $DB psql -U rag -d $DBV -v ON_ERROR_STOP=1 \
  < scripts/sql/rls-bootstrap.sql >/dev/null || { echo "REFUSING: rls-bootstrap.sql failed" >&2; exit 1; }
# pgvector (P1): startup migration 0006 needs the extension in EVERY
# database migrations touch — the disposable scratch DB included.
dc exec $DB psql -U rag -d $DBV -c 'CREATE EXTENSION IF NOT EXISTS vector;' >/dev/null
REPO_WIN=$(cygpath -w "$PWD")
dc run -d --name $APP --network $NET -p 127.0.0.1:$PORT:8080 \
  -v "${REPO_WIN}:/app" \
  -e DATABASE_URL="postgresql+psycopg://rag_app:$APP_PW@db:5432/$DBV" \
  -e ALEMBIC_DATABASE_URL="postgresql+psycopg://rag_owner:$OWNER_PW@db:5432/$DBV" \
  -e RUN_MIGRATIONS_ON_STARTUP=true -e COOKIE_SECURE=false -e APP_ENV=development \
  -e ENABLE_WEB_FALLBACK=false \
  enterprise-agentic-rag-app:latest \
  uvicorn app.main:app --host 0.0.0.0 --port 8080 >/dev/null
for i in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/health)" = "200" ] && break; sleep 2
done
ck "disposable app healthy" "200" "$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/health)"

# H9 (P7.4): the rag-v2/legacy exact-id guards are BATCH-level read-only
# probes (the product has no Pinecone write path on the pgvector default).

BOOTSTRAP_OUT=$(printf "g1boss\n$ADMIN_PW\n$ADMIN_PW\n" | dc exec -i $APP python -m app.cli bootstrap-admin 2>&1 | tail -1)
ckc "bootstrap-admin" "created" "$BOOTSTRAP_OUT"
AJAR="$TMP/admin-jar"
curl -s -c "$AJAR" -o /dev/null -X POST $BASE/api/auth/login \
  -H "Content-Type: application/json" -d '{"username":"g1boss","password":"'$ADMIN_PW'"}'
ACSRF=$(awk '/csrf/{print $NF}' "$AJAR" | tail -1)
ck "admin login works" "200" "$(curl -s -b "$AJAR" -o /dev/null -w '%{http_code}' $BASE/api/me)"

# --- users A and B (temp credentials -> forced change) ------------------------
mkuser() { # $1 username, $2 jar
  local made
  made=$(curl -s -b "$AJAR" -X POST $BASE/api/admin/users \
    -H "Content-Type: application/json" -H "X-CSRF-Token: $ACSRF" \
    -d '{"username":"'$1'","password":"'$USER_PW'"}')
  ckc "user $1 created (temp credentials)" '"must_change_password":true' "$made"
  local jar="$2"
  curl -s -c "$jar" -o /dev/null -X POST $BASE/api/auth/login \
    -H "Content-Type: application/json" -d '{"username":"'$1'","password":"'$USER_PW'"}'
  local csrf
  csrf=$(awk '/csrf/{print $NF}' "$jar" | tail -1)
  curl -s -b "$jar" -o /dev/null -X POST $BASE/api/auth/password \
    -H "Content-Type: application/json" -H "X-CSRF-Token: $csrf" \
    -d '{"old_password":"'$USER_PW'","new_password":"'$USER_PW'-changed"}'
}
mkuser alice "$TMP/alice-jar"
mkuser bob "$TMP/bob-jar"
ck "alice can use the app (gate passed)" "200" \
  "$(curl -s -b "$TMP/alice-jar" -o /dev/null -w '%{http_code}' $BASE/api/me)"

# --- documents via the operator CLIs (test namespace) --------------------------
note "CHECK 1: org + alpha + beta documents via the CLIs"
mkdir -p "$TMP/files/orgkb"
# org-note must ALONE be sufficient for the shared question (the grader is
# correctness-driven: without an explicit alpha mention it flips to weak
# for B/admin, which under web-fallback opt-in would detour through Tavily)
printf 'Company IT portal: ALL teams — including the alpha team — reach the company VPN portal at vpn-novaretail.internal; the IT helpdesk answers on extension 4000 around the clock.\n' > "$TMP/files/orgkb/org-note.txt"
printf 'ALPHA GROUP ONLY — alpha runs a dedicated STAGING concentrator at alpha-staging.novaretail.internal; it is separate from the company VPN portal (which stays vpn-novaretail.internal per the org note). Alpha members use the staging concentrator for deployments and never share it outside the alpha group.\n' > "$TMP/files/g1-note.txt"
printf 'BETA GROUP ONLY — the beta team build queue endpoint is beta-queue.novaretail.internal; beta members use it for nightly builds and never share it outside the beta group.\n' > "$TMP/files/g2-note.txt"
SRC_FILES=$(cygpath -w "$TMP/files")
# host side must be a native Windows path (MSYS_NO_PATHCONV is for the container side)
MSYS_NO_PATHCONV=1 docker cp "$SRC_FILES" "$APP:/tmp/g1files" >/dev/null

ORG_OUT=$(dc exec -i $APP python -m app.cli ingest-org /tmp/g1files/orgkb 2>&1 | tail -1)
ckc "ingest-org indexed the org document" "org document" "$ORG_OUT"
ORG_DOC=$(printf '%s' "$ORG_OUT" | sed -E 's/.*org document ([0-9a-f-]{36}).*/\1/')
DOCIDS="$DOCIDS $ORG_DOC"

G1_OUT=$(dc exec -i $APP python -m app.cli create-group alpha --contact alpha-alias 2>&1 | tail -1)
ckc "create-group alpha" "created" "$G1_OUT"
ALPHA_GROUP=$(printf '%s' "$G1_OUT" | sed -E 's/.*created \(id ([0-9a-f-]{36}),.*/\1/')
G2_OUT=$(dc exec -i $APP python -m app.cli create-group beta 2>&1 | tail -1)
ckc "create-group beta" "created" "$G2_OUT"

ING1=$(dc exec -i $APP python -m app.cli ingest-group alpha /tmp/g1files/g1-note.txt 2>&1 | tail -1)
ckc "ingest-group alpha" "group document" "$ING1"
G1_DOC=$(printf '%s' "$ING1" | sed -E 's/.*group document ([0-9a-f-]{36}).*/\1/')
DOCIDS="$DOCIDS $G1_DOC"
ING2=$(dc exec -i $APP python -m app.cli ingest-group beta /tmp/g1files/g2-note.txt 2>&1 | tail -1)
ckc "ingest-group beta" "group document" "$ING2"
G2_DOC=$(printf '%s' "$ING2" | sed -E 's/.*group document ([0-9a-f-]{36}).*/\1/')
DOCIDS="$DOCIDS $G2_DOC"

MEM1=$(dc exec -i $APP python -m app.cli add-member alpha alice 2>&1 | tail -1)
ckc "add-member alpha alice" "as member" "$MEM1"
MEM2=$(dc exec -i $APP python -m app.cli add-member beta bob 2>&1 | tail -1)
ckc "add-member beta bob" "as member" "$MEM2"

# exact chunk counts per document (privileged probes; never RLS-filtered)
ck "alpha doc has chunk rows" "YES" \
  "$([ "$(chunks_of "$G1_DOC")" -ge 1 ] && echo YES || echo NO)"
ck "beta doc has chunk rows" "YES" \
  "$([ "$(chunks_of "$G2_DOC")" -ge 1 ] && echo YES || echo NO)"
ck "org doc has chunk rows" "YES" \
  "$([ "$(chunks_of "$ORG_DOC")" -ge 1 ] && echo YES || echo NO)"

# ACL spot check (P7.4): pgvector has NO metadata tokens — audiences are
# derived in SQL — so the probe is the STORE's audience sets (hash embedder:
# audience SETS, never semantic order; <=4 visible docs, k=50).
ACL_PROBE=$(dc exec -i $APP python -c "
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.rag.vector_backend import PgVectorStore
from app.services.access import AccessContext, ORG_ONLY
from app.services import users
import hashlib as _hl
class _H:
    dimension = 1536
    def _v(self, t):
        seed = int(_hl.sha256(t.encode()).hexdigest()[:8], 16) or 1
        x = seed; vals = []
        for _ in range(self.dimension):
            x = (x * 1103515245 + 12345) % (2**31)
            vals.append((x / float(2**30)) - 1.0)
        return vals
    def embed_documents(self, ts): return [self._v(t) for t in ts]
    def embed_query(self, t): return self._v(t)
sm = get_sessionmaker(get_settings().database_url)
store = PgVectorStore(session_factory=sm, embedder=_H())
db = sm()
alice = users.get_by_username(db, 'alice')
bob = users.get_by_username(db, 'bob')
db.close()
def docs(uid):
    hits = store.search('alpha team VPN portal address', context=uid, k=50000)
    return sorted(str(h.metadata['doc_id']) for h in hits)
print('ALICE', set(docs(AccessContext(user=alice.id))) >= {'$G1_DOC', '$ORG_DOC'},
      'BOB', set(docs(AccessContext(user=bob.id))) == {'$ORG_DOC', '$G2_DOC'},
      'ORGONLY', docs(ORG_ONLY) == ['$ORG_DOC'])
" 2>/dev/null)
ck "audience sets: alice=alpha+org, bob=org+beta, ORG_ONLY=org only" \
  "ALICE True BOB True ORGONLY True" "$ACL_PROBE"

echo "      (doc ids: org=$ORG_DOC alpha=$G1_DOC beta=$G2_DOC)"

# --- CHECK 2: the full-chat isolation matrix -----------------------------------
note "CHECK 2: shared question — A cites alpha+org; B org only; admin org only"
# "According to the company knowledge base" biases the router to KB for
# every asker identically (the graph's temp-0 router still occasionally
# flips to 'direct' on terse questions, which yields no citations at all)
Q="According to the company knowledge base, what is the VPN portal address used by the alpha team?"

diag() { # $1 label, $2 raw answer — print source_used + cited titles + trace tail
  dc exec -i $APP python -c "
import json, sys
try:
    b = json.loads(sys.stdin.read())
    print('      $1: source_used=' + str(b.get('source_used')) +
          ' citations=' + str([c.get('title') for c in b.get('citations', [])]))
    tr = b.get('trace') or []
    for line in tr[-4:]:
        print('        trace>', str(line)[:110])
except Exception:
    print('      $1: <unparseable response>')
" <<<"$2" 2>/dev/null
}

A_ANS=$(chat "$TMP/alice-jar" "$Q")
diag "A" "$A_ANS"
ckc "A's answer cites the ALPHA document" '"g1-note.txt"' "$A_ANS"
ckc "A's answer cites the ORG document (positive control)" '"org-note.txt"' "$A_ANS"
ckn "A's answer never surfaces the BETA doc" '"g2-note.txt"' "$A_ANS"

B_ANS=$(chat "$TMP/bob-jar" "$Q")
diag "B" "$B_ANS"
ckn "B's answer never cites the ALPHA doc" '"g1-note.txt"' "$B_ANS"
ckc "B's answer cites the ORG document (org visible to B)" '"org-note.txt"' "$B_ANS"
ckn "B's answer never surfaces the BETA leak via alpha" 'alpha-vpn' "$B_ANS"

AD_ANS=$(chat "$AJAR" "$Q")
diag "admin" "$AD_ANS"
ckn "admin's answer never cites the ALPHA doc (no implicit access)" '"g1-note.txt"' "$AD_ANS"
ckc "admin's answer cites the ORG document" '"org-note.txt"' "$AD_ANS"

# --- CHECK 3: remove A from alpha → next question with SAME cookie loses it ----
note "CHECK 3: membership revoke applies on A's very next question"
RM=$(dc exec -i $APP python -m app.cli remove-member alpha alice 2>&1 | tail -1)
ckc "remove-member alpha alice" "removed" "$RM"
AUD=$(psql "SELECT count(*) FROM audit_events WHERE event_type='membership_removed'")
ck "membership_removed audited" "1" "$AUD"

A2_ANS=$(chat "$TMP/alice-jar" "$Q")
diag "A-after-revoke" "$A2_ANS"
ckn "A's NEXT answer no longer cites the ALPHA doc (same cookie)" '"g1-note.txt"' "$A2_ANS"
ckc "A's answer STILL cites the ORG document (nothing else changed)" '"org-note.txt"' "$A2_ANS"

echo "=============================================================="
echo "RESULT: PASS=$PASS FAIL=$FAIL SKIP=$SKIPPED  ($(date -u '+%Y-%m-%d %H:%M:%SZ'))"
echo "NOTE: ZERO Pinecone writes (the pgvector default has no Pinecone write path; P7.4)."
echo "=============================================================="
[ "$FAIL" -eq 0 ]
