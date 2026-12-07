Read CLAUDE.md and docs/PROGRESS.md first and obey them. Scope: P5 ONLY
(docs/pgvector-design.md §8.2 step 5 + §2.3) — the seam switch. Pinecone
STAYS the default backend (the flip is P7 behind the golden gate). No new
settings, no new dependencies, no graph-topology changes (CLAUDE.md:
additive; node logic untouched — only WHAT the state carries and WHERE the
audiences are derived). Zero Pinecone writes outside the pinned test
namespace; live checks via the existing verify scripts only.

State of the seam TODAY (P4b done, CI green):
- app/rag/vectorstore.py talks to Pinecone DIRECTLY: get_retriever(filter:
  dict) (:123, refuses a missing filter §A7 at :133), add_documents(chunks,
  doc_id, scope, owner_id, source_name, group_id) (:151),
  delete_document_vectors(doc_id) (:202). The AccessResolver's filter_for
  (app/services/retrieval.py:14 ORG_ONLY_FILTER + access.py) renders the
  $in dict.
- app/rag/vector_backend.py (P3/P4) holds the Protocol + both adapters with
  context-taking signatures; get_vector_store_backend() factory exists;
  vector_store setting exists ("pinecone" default, read by the factory,
  proven by tests — no decorative settings risk).
- Graph state: AgentState.retrieval_filter: Optional[dict]
  (app/rag/state.py:27); workflow.py:82 get_retriever(state.get(
  "retrieval_filter")); ask(question, retrieval_filter=None)
  (workflow.py:289).
- conversations.py:221-233 builds the filter in TX1 via
  DbAccessResolver(db).filter_for(user), commits TX1, then
  ask(..., retrieval_filter=...). routes.py:58 legacy chat passes
  ORG_ONLY_FILTER. routes.py:179 legacy ingest calls add_documents.

DECISIONS for P5 (from the design; nothing new for Farhad):
- The AccessContext is the ONLY thing that crosses the seam (DECISION #3).
  The $in dict becomes Pinecone-internal to the adapter.
- audiences move from TX1 to SEARCH time: conversations.py TX1 builds
  AccessContext(user=user.id) (no DB read); the Pinecone adapter derives
  audiences via DbAccessResolver.audiences_for in its OWN short session
  at search time (already implemented, P3); pgvector derives in SQL.
  "Revoke applies to the very next request" is preserved — strengthened
  to the very next SEARCH. G1.2's §A8 discipline holds: TX1 still commits
  before the graph; the adapter's session is check-out→query→close.
- The graph's retrieval seam STAYS get_retriever(...) (shape unchanged,
  workflow.py:82); only the argument type changes.

---

P5.1 — vectorstore.py becomes the dispatcher (the module seam keeps its
name so the seam-mocking tests keep their file, §2.3):

a) Tests FIRST (new file tests/test_retrieval_seam.py — RED before any
   implementation):
   1. get_retriever(AccessContext(user)) with the FAKE backend returns a
      retriever whose .invoke(q) equals store.search(q, context=...)
      (audience-filtered, fake store). RED: today get_retriever takes a
      dict — passing a context yields a garbage $in and the assertion
      fails.
   2. get_retriever(ORG_ONLY) returns org-only hits; get_retriever(None)
      raises the §A7 refusal (message keeps its "server-built" wording
      class); get_retriever(missing kwarg) is impossible (positional).
      RED: refusal message/shape differs.
   3. settings.vector_store="pgvector" (monkeypatched) → get_retriever
      returns the PgVectorStore-backed retriever; same invoke contract on
      the pgvector leg (contract-suite world, hash embedder). RED: no
      dispatch exists.
   4. add_documents(..., context) / delete_document_vectors(doc_id,
      context=...) dispatch to the CONFIGURED adapter's add_chunks/
      delete_document (spy the factory). RED: TypeError (no such kwarg).
b) Implement: get_retriever(context) dispatches via
   get_vector_store_backend(); the Pinecone adapter's _pinecone_filter
   becomes public filter_for(context) (the ONLY place the $in dict is
   built); a minimal _ContextRetriever shim wraps PgVectorStore.search;
   add_documents/delete_document_vectors forward (signatures grow
   context — DECLARED). GREEN: 1b1-1b4 pass; the WHOLE suite stays green
   (the old dict-shaped internal callers are gone by P5.2's sweep — run
   the seam tests + contract suite here, full suite after P5.2).

P5.2 — the graph state carries the AccessContext:

a) Tests FIRST (RED):
   1. Workflow spy: monkeypatch wf.get_retriever with a capturing spy →
      wf.ask("q", access_context=AccessContext(user=uid)) → the spy
      received EXACTLY that context; ORG_ONLY end-to-end for legacy.
      RED: ask() has no access_context kwarg / state key absent.
   2. conversations route: monkeypatch conv_api.ask capturing kwargs →
      POST a message → ask received access_context == AccessContext(user
      =<session user id>). RED: kwarg is retrieval_filter.
   3. legacy chat route: ask received ORG_ONLY. RED.
   4. The B3 chat-pool probe (tests/test_conversations_api.py) still
      passes unchanged (TX1 commits before the graph; checkedout()==0
      after the run) — regression guard, green in both worlds.
b) Implement: state.py access_context: Optional[AccessContext];
   workflow.py:82 + ask() signature; conversations.py TX1 builds the
   context (comment block rewritten: audiences at search time, revoke ⇒
   next search); routes.py ORG_ONLY import from app.services.access.

P5.3 — every add/delete caller names its actor (the P4 Protocol made
context mandatory — production callers now supply it):

| Call site | Actor context |
|---|---|
| app/api/documents.py:288 (user ingest) | AccessContext(user.id) — the uploader/acting editor |
| app/api/documents.py:385 (user delete) | AccessContext(user.id) — the owner |
| app/api/admin.py:487 (org upload) | AccessContext(admin.id) |
| app/api/admin.py:244/:270 (purge-private, vectors-first) + :531 (delete-ANY) | AccessContext(admin.id) |
| app/api/auth.py:226 (DELETE /api/me purge) | AccessContext(user.id) |
| app/cli.py:155 (ingest-org/ingest-group CLIs), routes.py:179 (legacy ingest), cli.py:302 (retry_stuck_deletes — context bound INSIDE the callable passed to the service; service signature unchanged) + :349 (delete-document CLI) | ORG_ONLY — actorless/operator paths (known consequence, ledger below) |

a) Tests FIRST (RED): the fake-store pins — upload/delete through each
   route with the fake store recording kwargs → the store received
   context == AccessContext(<actor>.id). RED today: passing context is a
   TypeError the routes swallow into 422/mark_failed — the assertion
   (201/200 + recorded context) fails.
b) Implement the table. GREEN: pins pass; A14.8.6 (C6 call order via the
   fake store) unchanged and green; the §A9.1 ordering pins (H10's
   row-in-'deleting'-at-vector-delete-time spy) unchanged and green.

P5.4 — pool discipline extended to the search path (§11.6):

a) Tests FIRST (RED): with a COUNTING session_factory injected into the
   PineconeVectorStoreAdapter (its constructor already takes one), a full
   user-context chat proves: the audiences read opens exactly ONE short
   session, it is CLOSED before the retriever call returns, and
   checkedout()==0 after ask() — including a SLOW fake search (sleep) so
   the graph provably holds nothing across it. RED today: the workflow
   never touches the adapter (sessions_opened == 0 ≠ 1).
b) ORG_ONLY chat: zero sessions (the ORG_ONLY branch needs no DB).
   The A5.1 upload pool probes stay green unchanged.

P5.5 — declared pin sweep + full green:

- tests/security/test_access_resolver.py: the $in pins become (i)
  audiences_for pins (the resolver-level source of truth, same expected
  sets) + (ii) adapter.filter_for(context) pins (the $in rendering is
  adapter-owned now). resolver filter_for(user) is DELETED from
  production (no dead code) — DECLARED.
- tests/security/test_retrieval_acl.py: state["retrieval_filter"] and
  filter_for pins → access_context + adapter pins; the spy_get_retriever
  pin asserts the CONTEXT arrives. Same assertions, same strength.
- Mechanical, declared sweep (signatures/imports only, assertions
  unchanged): fake_ask/boom lambdas retrieval_filter=None →
  access_context=None in test_chat_concurrency.py (×2), test_privacy.py
  (×2), test_chat_auth.py, test_conversations_api.py (×5),
  test_documents_b4.py (×2), test_ratelimit.py; ORG_ONLY_FILTER → ORG_ONLY
  in test_graph_routing.py (×3), test_prompt_injection.py,
  test_documents_b4.py.
- Full suite green in compose mode AND CI-mode
  (-e ENABLE_WEB_FALLBACK=false); no-root-files.sh PASS.

P5.6 — live verification + evidence + STOP:

- bash scripts/verify/b2.sh AND scripts/verify/g1.sh (the live chat/ACL
  harnesses; both namespace-pinned per H9 with rag-v2 exact-id before/
  after guards). Expected: PASS / 0 FAIL on both — the REAL chat path
  (user, admin, legacy, group-isolation, revoke-on-next-message) through
  the switched seam. Real-LLM budget: b2 ≈ 2 calls + g1's mandated
  conversations — DISCLOSED in the evidence (the g1 4-conversation
  deviation class, not silently skipped).
- docs/evidence/pgvector-p5-evidence.md: per-gate RED records (command,
  expected, actual), the GREEN table (both modes), the live-run outputs,
  the declared-change list.
- PROGRESS.md entry + commit ("feat(pgvector/p5): seam switch —
  AccessContext in graph state") + push + CI. STOP: Farhad reviews the
  seam before P6 (backfill + golden gate).

DECLARED CONTRACT CHANGES (all strength-preserving; every one goes in the
commit message + evidence):
1. get_retriever/add_documents/delete_document_vectors signatures grow
   context (the P4 Protocol's write/read context made mandatory at the
   module seam); the $in dict is built ONLY inside the Pinecone adapter.
2. AgentState.retrieval_filter → access_context (the key says what it
   is); ask(question, access_context=None).
3. conversations.py TX1 no longer SELECTs audiences (context carries the
   id; derivation moved to search time — revoke ⇒ next search, G1.2
   invariant restated, §A8 unchanged).
4. resolver filter_for(user) deleted; audiences_for stays the
   resolver-level source of truth; adapter.filter_for(context) owns the
   $in rendering.
5. The nine test files' mechanical signature/import sweeps listed in
   P5.5.

KNOWN CONSEQUENCES — the P6/P7 ledger (recorded so they cannot be
silently dropped; §10 "A9.1 ... sweeps/CLI/deleting status REMOVED at
P7"):
- Actorless/operator paths (CLI ingest-org/ingest-group, delete-document
  CLI, retry_stuck_deletes sweep, legacy /api/ingest) pass ORG_ONLY:
  correct on Pinecone (context ignored); on pgvector an ORG_ONLY write is
  DENIED (org needs an active admin, private/group has no branch). These
  paths need their P7 reconciliation: operator CLIs run under the owner
  role or gain an explicit admin actor; legacy ingest dies at B9 anyway.
- Admin delete-ANY of GROUP documents and purge of PRIVATE documents are
  RLS-denied at the vector-delete step on pgvector (P4b removed the
  admin branch): the §A9.1 vectors-first ordering degenerates to a no-op
  there and the documents-row CASCADE completes the deletion. Correct
  behavior, reconciled properly at P7 (vectors-first checks become
  CASCADE proofs per §10).
- Admin SEARCH on pgvector sees org (+ own private, if any) only —
  exactly the A14.8/C4 semantics; the A14.8 suite pins it at the app
  layer unchanged.

Privacy invariants touched NOWHERE: no question/answer/context text in
logs or audit_events; audit events keep ids/roles only; the AccessContext
carries a user id, nothing else.
