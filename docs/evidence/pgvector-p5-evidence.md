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

(to be filled by the P5.3 commit)

## P5.4 — pool discipline extended to search

(to be filled by the P5.4 commit)

## P5.5 — declared pin sweep + full green

(to be filled by the P5.5 commit)

## P5.6 — live verification (quota preflight first)

(to be filled by the P5.6 commit)

## §CI

(to be filled after the CI run on this commit)
