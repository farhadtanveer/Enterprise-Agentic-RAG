# pgvector P5 evidence — the seam switch (docs/pgvector-design.md §2.3)

Task: docs/tasks/pgvector-p5.md (approved as drafted, one refinement —
below). Pinecone remains the DEFAULT backend; the flip is P7 behind the
golden gate. Zero Pinecone writes outside the pinned test namespace; zero
real LLM/embedding calls in the offline suite.

## Step-boundary refinement (declared, scope identical)

The task file's P5.1 (dispatcher) and P5.2 (state carries the context)
landed as ONE atomic commit: `get_retriever`'s context refusal cannot go
green while workflow.py still passes the old dict — the dispatch, the
refusal, and the graph/route wiring are one contract change. Both RED
sets below were recorded BEFORE the implementation; the per-step commit
and PROGRESS discipline continues with P5.3.

## P5.1+P5.2 — the merged step

| Piece | File(s) | Notes |
|---|---|---|
| The dispatcher | `app/rag/vectorstore.py` | `get_retriever(context)` refuses None/empty/OLD-dict-shape (§A7 wording: "requires a server-built AccessContext"), dispatches: pinecone → `pinecone_retriever(adapter.filter_for(context))` (the legacy retriever path renamed — dies at P10); pgvector → `_ContextRetriever.invoke ≡ store.search(q, context)`. `add_documents(..., context)` / `delete_document_vectors(doc_id, context=...)` dispatch to the configured backend; the legacy bodies renamed `_pinecone_add_documents` / `_pinecone_delete_document_vectors` (the P10 removal scope). TRANSITIONAL: context defaults None until P5.3 makes it required (declared in both commits); the legacy ids-list return is now the chunk count (the routes' `ids =` binding was dead). |
| Adapter | `app/rag/vector_backend.py` | `_pinecone_filter` → public `filter_for(context)` — the ONLY place the $in dict is built; the adapter's add/delete/search call the renamed legacy internals. |
| Graph state | `app/rag/state.py` | `retrieval_filter: Optional[dict]` → `access_context: Optional[AccessContext]` (§2.3 — the key says what it is). |
| Graph | `app/rag/workflow.py` | retrieve_kb reads `state["access_context"]`; `ask(question, access_context=None)`. D19 unchanged: still exactly question + identity, no history knob (the signature pin updated, declared). |
| TX1 | `app/api/conversations.py` | `AccessContext(user=user.id)` built in TX1 — NO DB read (audiences moved to search time: the adapter's own short session / pgvector SQL; revoke applies to the very next SEARCH); `DbAccessResolver` import gone from the route. §A8 unchanged: TX1 commits before the graph. |
| Legacy chat | `app/api/routes.py` | passes `ORG_ONLY` (the AccessContext), ORG_ONLY_FILTER import gone. |
| Resolver docstring | `app/services/access.py` | seam wording updated (context IS the filter's source). |
| Seam tests | `tests/test_retrieval_seam.py` (new) | 5 gates: context dispatch ≡ store.search on both legs; ORG_ONLY; refusals (None/{} / old dict); pgvector leg through REAL RLS; add/delete dispatch forwards the context; state-shape gate. |

### RED records (executed, before the implementation)

P5.1 gates (run against the pre-dispatch code): 4/4 failed —
`test_get_retriever_user_context_is_audience_filtered` (the truthy context
passed through as the "filter"; the fake's $in reader crashed),
`..._org_only_and_refusals` (the old dict shape was HONORED — the hole the
refusal closes), `..._pgvector_leg` (the seam ignored the setting and hit
the Pinecone factory), `test_add_and_delete_dispatch_...` (TypeError on
the unknown `context` kwarg).

P5.2 gates (run against the pre-wiring code, dispatch already in tree):
10/10 failed — the state-shape pin, b4's two route pins
(authenticated: `captured["filter"]` was None under the new kwarg; legacy:
same), all six `wf.ask(..., access_context=ORG_ONLY)` calls in
test_graph_routing (TypeError), and the M5 web-fencing test.

### Declared contract changes in this commit

1. `get_retriever`/`add_documents`/`delete_document_vectors` signatures
   (context in; dict-shape REFUSED — the old pin that asserted the
   dict-shaped seam inverted in test_documents_b4, strength preserved:
   the refusal now covers MORE; the passthrough pin moved to
   `pinecone_retriever` where it always belonged).
2. `AgentState.retrieval_filter` → `access_context`; `ask()` kwarg
   renamed (the D19 no-follow-up pin updated to
   `{question, access_context}` — intent identical).
3. TX1 no longer SELECTs audiences (search-time derivation; G1.2's
   invariant restated at search granularity).
4. Mechanical sweeps (signatures/imports only, assertions unchanged):
   fake_ask/boom lambdas in test_chat_concurrency (2), test_privacy (2),
   test_chat_auth (1), test_conversations_api (5+the D19 pin),
   test_ratelimit (1), test_documents_b4 (2); ORG_ONLY_FILTER → ORG_ONLY
   in test_graph_routing (6 call sites + import), test_prompt_injection;
   the chunk-id pins follow their subject into `_pinecone_add_documents`
   (test_documents_b4 ×2, test_ingest_ids).
5. Chat-path tests bind the adapter's audiences session to the test
   engine (`vector_backend.get_sessionmaker` — the H8 DATABASE_URL
   sentinel would fail loudly otherwise); the ACL spy now asserts the
   CONTEXT and, through the real adapter, the EXACT audience set the old
   $in pin asserted.

### GREEN

| Check | Command | Expected | Actual | Verdict |
|---|---|---|---|---|
| Full suite, compose mode | `docker compose --profile test run --rm test` | 489 | **489 passed / 3 skipped** (161.43s; 484 + 5 seam/state gates) | PASS |
| Full suite, CI-mode | `docker compose --profile test run --rm -e ENABLE_WEB_FALLBACK=false test` | 489 | **489 passed / 3 skipped** (176.52s) | PASS |
| Refusal semantics | seam + b4 gates | dict-shape refused | refused | PASS |

Known quirk (recorded, not a suite issue): pytest partial selections
spanning tests/ and tests/security/ with explicit file args may skip
tests/security/conftest.py fixture loading (seen once during bisection:
`prod_client_factory`/`client` "not found"); whole-tree collection (the
suite, CI) always loads it — the full suite runs these files green.

## P5.3 — every add/delete caller names its actor

### RED (executed, before the wiring)

10/10 actor pins failed against the unwired callers:
`test_upload_names_its_actor_context` (KeyError — no context kwarg),
`test_owner_delete_carries_the_owners_context` (None), the three admin
route pins (delete-any + purge + user-delete cascade: context None), the
rewritten `test_delete_me_self_service` (context None + the dead
admin_module patch replaced by the seam module path), the NEW
`test_admin_org_upload_names_the_admin_context`,
`test_delete_document_removes_vectors_then_row_then_file` (context None),
the NEW sweep pin `test_retry_deleting_sweep_names_no_actor_org_only`,
`test_cli_ingest_group_creates_ownerless_group_doc` (context missing),
`test_legacy_ingest_names_no_actor_org_only` (context missing).

### The wiring (the task file's 10-site table)

| Call site | Context |
|---|---|
| documents.py user ingest + owner delete | `AccessContext(user.id)` |
| admin.py org upload, delete-any, purge-private + user-delete purge loops | `AccessContext(admin.id)` |
| auth.py DELETE /api/me purge | `AccessContext(user.id)` |
| cli.py ingest CLIs, delete-document CLI, documents-retry-deleting sweep (functools.partial binding into `retry_stuck_deletes` — the service signature unchanged) | `ORG_ONLY` (actorless; P7 ledger) |
| routes.py legacy ingest | `ORG_ONLY` (P7 ledger; dies at B9) |

`vectorstore.add_documents` / `delete_document_vectors`: the TRANSITIONAL
`context=None` default is GONE — required keyword (declared in the P5.1+
P5.2 commit; done here). Direct-call test pins follow their subjects:
`test_retrieval_acl.py::test_delete_by_doc_id_...` passes `context=ORG_ONLY`
mechanically. Old single-arg store fakes widened (`**kw` / `*, context`)
in quota/storage/groups/api tests — mechanical, assertions unchanged.

### GREEN

| Check | Command | Expected | Actual | Verdict |
|---|---|---|---|---|
| Full suite, compose mode | `docker compose --profile test run --rm test` | 494 | **494 passed / 3 skipped** (154.14s; 489 + 5 actor pins) | PASS |
| Full suite, CI-mode | `docker compose --profile test run --rm -e ENABLE_WEB_FALLBACK=false test` | 494 | **494 passed / 3 skipped** (155.39s) | PASS |
| C6 ordering + §A9.1 H10 pins unchanged | suite | green | green (fake-store call-order + row-in-'deleting' pins untouched and passing) | PASS |
| Root-owned files | `bash scripts/verify/no-root-files.sh` | PASS | PASS (uploads/ INFO 800 unchanged) | PASS |

## P5.4 — pool discipline extended to search

**Disclosure (deviation from the task file's RED expectation, reported
not hidden):** the task file expected RED ("the workflow never touches
the adapter — sessions_opened 0 ≠ 1"). That expectation was written
against PRE-P5.1 code and was invalidated by the merged P5.1+P5.2 step —
§2.3's session-per-search (open → audiences read → close BEFORE the
retriever) was implemented THERE. The §11.6 gates therefore land as
REGRESSION PINS and passed on arrival. Nothing was weakened: the pins
assert the exact discipline (one session, closed early, zero held across
a slow search, zero for ORG_ONLY) at the counting-factory level.

The two gates (tests/test_retrieval_seam.py):
- `test_search_session_is_short_lived_and_released` — a counting session
  factory over the REAL test engine + a SLOW fake retriever (0.05 s):
  `opens == 1`, `outstanding == 0 at retriever-creation`, `peak == 1`,
  `outstanding == 0` after ask().
- `test_org_only_search_opens_zero_sessions` — ORG_ONLY opens ZERO
  sessions (D8: no DB at all).

GREEN: full suite **496 passed / 3 skipped** compose AND CI-mode (494 +
2 gates). The A5.1 upload pool probes unchanged and green (same suite).

## P5.5 — the $in dict is adapter-owned; the resolver exposes audiences only

- **Deleted**: `AccessResolver.filter_for` (Protocol) and
  `DbAccessResolver.filter_for` (impl) — dead after P5.2 (TX1) and P5.1
  (the adapter's own `filter_for(context)` is the ONLY $in builder).
  `ORG_ONLY_FILTER` STAYS in app/services/retrieval.py (adapter-internal;
  dies at P10 with the Pinecone adapter).
- **New gate (RED while the method existed)**:
  `test_resolver_has_no_filter_for_the_dict_is_adapter_owned` asserts
  `not hasattr(DbAccessResolver, "filter_for")` AND
  `hasattr(PineconeVectorStoreAdapter, "filter_for")` — fail loudly if
  the dict ever crawls back across the resolver seam.
- **Pin re-targets (same sets, same strength — declared)**:
  test_access_resolver audiences pin (dict assertion dropped — the set
  is pinned in source form), the admin-no-implicit-access test reads
  audiences directly ("self-join did not widen the NEXT audience"),
  retrieval_acl's admin pin asserts BOTH the audience list AND the
  adapter's exact $in rendering, the fail-closed loop iterates token
  lists, b4's two resolver pins read `audiences_for`.

GREEN: full suite **497 passed / 3 skipped** compose AND CI-mode (496 +
1 gate); no-root-files.sh PASS.

## P5.6 — live verification: COMPLETE after the hotfix (both scripts 100% green)

**Final results (operator runs, 2026-12-07, after the OpenAI key
replacement + the §"P5 hotfix" session-factory fix):**

| Script | Result | What it proves through the switched seam |
|---|---|---|
| `scripts/verify/b2.sh` (12:28:57Z) | **PASS=73 FAIL=0 SKIP=0** | legacy chat (ORG_ONLY, real LLM 200), authn/authz matrix, rate limits, audit hygiene, rag-v2 exact-id guard |
| `scripts/verify/g1.sh` (13:08:51Z) | **PASS=31 FAIL=0 SKIP=0** | the four AUTHENTICATED conversations: A cited org+alpha, B org+beta, admin org-only (no implicit access), and after remove-member A's SAME-cookie next question lost the alpha citation; alpha vectors carry exactly `['group:<alpha>']`; rag-v2 and the legacy namespace untouched |

P5.6 was reached in two hops, both recorded here: the OpenAI key had
expired (operator replaced it), and the first g1.sh run (26/5) exposed
the default-session-factory bug — fixed under §"P5 hotfix" above, after
which both scripts went fully green. Pinecone hygiene: rag-v2 = 5 exact
ids before/after, legacy namespace 27 = 27, multi-user-test left empty by
each script's per-run namespace + trap. **P5 (P5.1–P5.6) is COMPLETE.**
The §12.3 checkpoint now passes to Farhad's seam review before P6.

**Preflight (PASSED — Pinecone reads work; the A5.4 cap has recovered):**
read-only `describe_index_stats` from the app image: rag-v2 = 5,
enterprise-agentic-rag (legacy) = 27, multi-user-test = 0, total 32 —
exactly the pristine expected state, zero foreign vectors.

**b2.sh run 1: 15 PASS / 58 FAIL — script gap, not app code.** The
scratch-DB bootstrap predated pgvector: `createdb` without `CREATE
EXTENSION vector` → startup migration 0006 failed → the throwaway app
never became healthy (HTTP 000s). FIX (script-side, the A5.4/H9
hardening precedent, `bash -n` clean): both b2.sh and g1.sh now run
`CREATE EXTENSION IF NOT EXISTS vector` in the scratch DB right after
`createdb`.

**b2.sh runs 2+3: 72 PASS / 1 FAIL.** The rag-v2 exact-id guard PASSED
(the 5 ids byte-identical before/after — zero Pinecone writes leaked).
The ONE FAIL: `legacy chat answers end-to-end (1 real LLM call)
expected=200 actual=500`. Root cause (verified, NOT a seam regression):
the throwaway's OpenAI call got **HTTP 401**; the FREE /v1/models probe
with the SAME .env key (unquoted, 164 chars — verified identical inside
the container) returns:

> HTTP 401 {"error": {"message": "Your API key has expired. Create a new
> API key to continue.", "code": "expired_secret_key"}}

The key worked on 2026-11-16 (b2.sh 73/0/0); OpenAI has since expired
it. **Operator action: replace OPENAI_API_KEY in .env** (never touched
by the session). Privacy note: the route failed CLEANLY — the log shows
only `chat request failed: OpenAIAuthenticationError` (class only, the
F4 pin holding) and the API body was a generic `{"detail":"Internal
error"}`.

The 72 passing checks still exercise the seam switch live where no LLM
is needed: authenticated chat TX1/409/rate-limit/audit machinery runs
the new context path on every request; legacy chat + ingest reach the
new dispatcher.

**g1.sh: NOT RUN** — its four mandated conversations cite retrieved
chunks through REAL LLM calls; running it against an expired key
produces only environmental FAILs. Blocked by the same operator action.

**Dev environment note (observed, operator action CONFIRMED done):** the
dev `rag` DB is at migration **0008** with `document_chunks` owned by
`rag_owner`, and the app service is healthy on the two-role split
(/api/health 200, started 2026-12-07 09:51Z) — the P4 upgrade note in
docs/db-image-swap.md was executed by the operator.

**To finish P5.6 (operator):** update OPENAI_API_KEY in .env, then
`bash scripts/verify/b2.sh` and `bash scripts/verify/g1.sh` (both
expect PASS with 0 FAIL; b2 spends 1-2 real LLM calls, g1 its four
mandated conversations — disclosed per precedent). Offline CI is fully
green (497 passed / 3 skipped both modes) — the stop rule's satisfied
fallback.

## P5 hotfix — the DEFAULT session factory yielded sessionmakers, not Sessions (found live by g1.sh, 2026-12-07)

**Symptom (operator's runs after replacing the expired OpenAI key):**
b2.sh **73 PASS / 0 FAIL** (legacy chat, `ORG_ONLY`, real LLM — retrieval
itself healthy). g1.sh **26 PASS / 5 FAIL**: ingestion + Pinecone metadata
checks green (alpha vector `read_access = ['group:<alpha>']` correct), but
ALL FOUR authenticated conversations returned `source_used=None,
citations=[]` — the TX2 failure path, i.e. `ask()` RAISED on every
authenticated send while the session-free legacy path worked.

**Root cause (reproduced inside a throwaway, exact exception):** the
adapters bound `self.session_factory = session_factory or get_sessionmaker`
— but `db.py`'s `get_sessionmaker` is a **factory OF session factories**:
calling it yields the SESSIONMAKER; calling that yields a Session. The
adapters' contract is "call → Session", so under the DEFAULT factory every
user-context search died on:

> `AttributeError: 'sessionmaker' object has no attribute 'execute'`

propagating through `retrieve_kb` → `ask()` → conversations' failure TX2.
`ORG_ONLY` never opens a session, which is why b2.sh stayed green.

**Why every offline test missed it:** no production caller passed a user
context into the adapter before P5 (TX1 built the filter dict in the
route); every offline test injects a per-call-Session factory
(`joined_session_factory`, `lambda: _stub_db()`), so the DEFAULT shape was
never exercised. The live script caught the class of gap the §P5.4
disclosure flagged.

**Fix:** both adapters normalize the default at `__init__`:
`session_factory if session_factory is not None else get_sessionmaker()`
— binding the SESSIONMAKER so a call yields a Session. `PgVectorStore`
carried the identical latent bug (production-default shape; tested only
with injected factories) and is fixed the same way.

**RED→GREEN:** two gates in `tests/test_retrieval_seam.py` faking
db.py's two-level shape (`_FakeSessionmaker.__call__ → _FakeSession`):
`test_pinecone_default_factory_yields_sessions_for_user_context`
(adapter with NO injected factory → `filter_for(user)` renders
`{'read_access': {'$in': ['org', 'user:<uid>']}}`) and
`test_pgvector_default_factory_yields_sessions`. RED 2/2 before the fix
(AttributeError / callable-shape failure), GREEN after; the three
P5.4/P5.2 tests that patched `get_sessionmaker` with the OLD per-call-
Session shape were re-shaped to mimic db.py's real factory-of-factories
(declared; assertions unchanged).

**GREEN:** full suite **499 passed / 3 skipped** compose AND CI-mode
(497 + 2 gates). **LIVE proof in a disposable container** (scratch DB,
DEFAULT factory, no injection): the previously-crashing call now renders
`{'read_access': {'$in': ['org', 'group:<…>', 'user:<…>']}}`; end-to-end
authenticated chat (CLI ingest-org → login → conversation → message)
returned **`source_used: private_kb`, `citations: ['note.txt']`** — the
exact scenario g1.sh exercises. Spend: 1 ingest (~4 embeddings) + 1 real
LLM call, disclosed; container + scratch DB removed after.

**Operator re-run (final):** `b2.sh` 73/0/0 (12:28:57Z) and `g1.sh`
31/0/0 (13:08:51Z) — both scripts 100% green after this hotfix; see
§P5.6 above.

## §CI

- Merged P5.1+P5.2 (`87fa1cb`): run 47801215379 — success (test/sast/audit).
- P5.3 (`b3de468`): run 47805613004 — success.
- P5.4 (`e2fb3a7`): run 47807915232 — success.
- P5.5 (`0676309`): run 47810582937 — success.
- P5.6 record (`bdfb7c5`): run 47815878416 — success.
- P5 hotfix (`456d9a4`): run 47825106098 — success.
- P5 closure docs (this commit): expected green (docs-only).

Every pushed step kept CI green (test job on the pgvector service with
both bootstrap SQL files, running the suite as rag_app under real RLS).
