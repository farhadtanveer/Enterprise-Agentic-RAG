Read CLAUDE.md and docs/PROGRESS.md first and obey them. Scope: P10 ONLY
(docs/pgvector-design.md §8.2 step 10, §8.3's closing paragraph, §12.4
DECISIONS #4/#5/#9) — the COMPLETE Pinecone removal. NO hybrid work (P9),
NO copy/replace features (P8 — M-V8/M-V9 go with them), NO schema
changes (0009 is head), NO graph/LLM work beyond what the seam deletion
mechanically requires. Real-model budget: ZERO — the offline suite's
embeddings are the hash embedder; the only real spend is the pip-audit
job (free) and nothing else.

DECISIONS in force:

1. **DECISION #4** (P1 task): the transitional `vector_store` setting was
   accepted WITH P10 immediately after P7 — no lingering dual-impl
   period. P7 is approved (2026-12-10); the rollback window CLOSES at
   P10 by design (§8.3: after P10, rollback = git revert + re-embed
   from uploads/ into a fresh namespace — possible while stored files
   exist; the corpus is re-derivable; honest cost: re-embedding spend).
2. **DECISION #5**: migrate nothing FROM Pinecone; the namespace
   disposition executes at P10. **Farhad's P10 instruction (2026-12-10):
   the EXTERNAL Pinecone index disposal (`rag-v2` /
   `enterprise-agentic-rag`) is OPERATOR-OWNED — he deletes or ignores
   the Pinecone project himself. The repo's part: ZERO Pinecone API
   calls, ZERO Pinecone code, ZERO Pinecone keys remain — the index
   becomes an orphaned external resource the code cannot reach even by
   accident.** The session never touches .env; a leftover
   PINECONE_API_KEY line there becomes an inert unused env var the
   operator may delete.
3. **The removal is DESIGN-MANDATED** (docs/pgvector-design.md §2.2:
   "the Pinecone adapter, the setting and the $in dict die at P10 — a
   migration device with a mandated removal commit"): tests whose
   SUBJECT is Pinecone-specific die WITH their subject (the B-era
   metadata-token scheme, the fake-index ACL world, the
   Pinecone-leg contract tests, the P7.1 pinecone opt-ins). Every
   removal is DECLARED in the commit message; the pgvector equivalents
   already exist (the contract suite's PgVectorStore leg, the RLS
   suite, test_a91_cascade, the live g1/g2a matrices). No test is
   weakened to make a removal pass — tests are removed only because
   their subject no longer exists, and the commit names each one.

THE REMOVAL SURFACE (surveyed 2026-12-10; verified by grep, not memory):

- app/rag/vector_backend.py: `PineconeVectorStoreAdapter` DELETED
  (including its `filter_for` $in rendering — the last $in dict);
  `get_vector_store_backend` DELETED (its branch is the thing being
  removed). `PgVectorStore` becomes the SOLE implementation; the
  VectorStore Protocol stays (it documents the contract the RLS layer
  enforces). The adapter's resolver-only factory note dies with it.
- app/rag/vectorstore.py: `ensure_index`, `get_vectorstore`,
  `pinecone_retriever`, `_pinecone_add_documents`,
  `_pinecone_delete_document_vectors`, `_chunk_id`, the `pinecone`
  imports, and the module-level `_embeddings`/`_vectorstore` caching
  globals DIE. STAYING: `get_embeddings` (the OpenAI embeddings wrapper
  — the production embedder PgVectorStore uses), the
  EMBEDDING_DIMENSIONS map + `get_embedding_dimension` (the dimension
  contract), `get_retriever(context)` (reduced to constructing
  PgVectorStore directly — no dispatch), and `add_documents` /
  `delete_document_vectors` per DECISION below.
- app/core/config.py: `vector_store`, `pinecone_api_key`,
  `pinecone_index_name`, `pinecone_namespace`,
  `index_ready_timeout_seconds` (ensure_index's only reader) REMOVED.
  `embedding_dimensions`/`embedding_model` STAY (pgvector readers).
  The conftest H8 pins for the removed settings die with them
  (`VECTOR_STORE`, `PINECONE_NAMESPACE` — the namespace "belt" is dead
  code once no Pinecone client exists at all); `PINECONE_API_KEY=""`
  in conftest becomes unnecessary — REMOVE (nothing reads it).
- app/services/retrieval.py: DELETED WHOLE — its only resident is
  `ORG_ONLY_FILTER` (the $in dict, DECISION #9's "no dict crosses the
  seam" made permanent by having no dict at all). Legacy /api/chat
  keeps `ORG_ONLY` (the AccessContext) from access.py — unchanged.
- requirements.txt: `pinecone==7.3.0`, `pinecone-plugin-assistant`,
  `pinecone-plugin-interface`, `langchain-pinecone==0.2.13` REMOVED
  (langchain-openai/langchain-community STAY — embeddings + loaders).
  The CI audit job re-runs (the scanned surface changes — mandated).
- CI (ci.yml): the test step NAME mentions "Pinecone mocked" — cosmetic
  comment update; NO functional CI change (CI never had Pinecone).
- docker-compose.yml: no Pinecone env to remove (verified); comments
  referencing Pinecone updated.
- Verify scripts: b3.sh still carries a READ-ONLY rag-v2 exact-id
  check — REMOVED (zero Pinecone API calls from the repo, per
  instruction). The golden wrapper's PINECONE_API_KEY blanking
  (DECISION 2's structural guard) becomes vestigial — REMOVE the blank
  + its proof line; the wrapper's own header note updated. The other
  five scripts were already cleaned at P7.4.
- Docs: README (rollback-window mentions become post-removal facts),
  .env.example (the PINECONE block + VECTOR_STORE comment), docs/
  dev-testing.md, docs/backend-design.md §A7/§A9.1 (the metadata-token
  scheme recorded as history), docs/pgvector-design.md §12.4 + Status.
- app/rag/state.py + app/services/access.py + app/rag/workflow.py +
  app/services/documents.py + app/cli.py: COMMENT-ONLY updates (their
  Pinecone mentions are historical notes), no behavior.
- CLAUDE.md: the Pinecone test-safety rules ("Tests write to Pinecone
  ONLY in the namespace multi-user-test…") collapse to a single line:
  no Pinecone exists in the product; the rule is retained as history.
  DECLARED constitution edit — flagged for Farhad's visibility.

DECISION FOR FARHAD (default recorded; answer at the plan review):

1. **`add_documents` / `delete_document_vectors` seams** — RECOMMENDED:
   `add_documents` STAYS as a thin stateless forwarder in
   vectorstore.py (construct PgVectorStore → add_chunks; same
   signature) because three routes call it and ~15 offline tests patch
   exactly that name — keeping it removes ALL churn from the upload
   tests with zero branching. `delete_document_vectors` DIES (P7.2
   removed its last production caller; only dead tests reference it).
   Alternative (rejected): delete both and rewire every caller/test to
   construct PgVectorStore directly — churn without behavior.

SUB-STEPS (one commit each; the offline suite is GREEN after every
commit — removals are DECLARED contract changes, never red-green):

P10.0 — preflight probes (read-only): the suite at 534/3 both modes;
`grep` proves the Pinecone surface matches the survey above (no
stragglers outside the die-list); the CI audit job green at the parent
commit (the before-picture for the dependency removal).

P10.1 — the adapter + dispatcher death (the big commit):
- vector_backend.py: the adapter + factory deleted; vectorstore.py:
  the Pinecone bodies deleted; get_retriever reduced; the
  add_documents forwarder per the DECISION above; delete_document_vectors
  removed.
- Tests DECLARED-DIED with their subjects: test_vectorstore_contract's
  Pinecone leg + fakes + the factory-selection test; test_retrieval_acl
  + test_access_resolver's fake-index ACL/token tests (the P7.1 pinecone
  opt-ins included); test_retrieval_seam's two pinecone pool gates; b4's
  ORG_ONLY_FILTER/_pinecone_add_documents/_chunk_id pins;
  test_ingest_ids' derived-chunk-id pins (pgvector identity is the
  (document_id, chunk_index) PK — no derived ids exist). The chat
  context-spy pins and the upload/ingest patch points SURVIVE unchanged
  (the forwarder keeps the seam name).
- conftest H8: the removed settings' pins removed (declared).
- config.py: the five settings removed; the production validators and
  the H7 settings-audit test re-verified green.
- Full suite BOTH modes; commit+push+CI.

P10.2 — retrieval.py deletion + dependency removal:
- app/services/retrieval.py DELETED; its importers (the dead test pins)
  already gone from P10.1; scripts/mutation/run-g1-mutations.sh's
  ORG_ONLY_FILTER anchor noted STALE-SINCE-P5 in place (the harness is
  superseded by run-pgvector-mutations.sh and is NOT run — running it
  would PATCH-FAIL by design; recorded, not fixed, in P10 scope).
- requirements.txt: the four Pinecone pins removed; the CI audit job
  re-run (mandated: "the scanned surface changes") — green recorded.
- ci.yml comment + docker-compose comments.
- Full suite BOTH modes; commit+push+CI.

P10.3 — docs + scripts sweep + CLAUDE.md amendment:
- README/.env.example/dev-testing.md/backend-design §A7/§A9.1/
  pgvector-design §12.4+Status sweeps (the rollback-window language
  becomes the closing record; §8.3's post-P10 rollback path quoted).
- b3.sh's read-only rag-v2 probe removed; the golden wrapper's
  PINECONE blank-guard removed (with its header note); ZERO
  "pinecone" strings remain under scripts/ (grep-gated check).
- CLAUDE.md's Pinecone test-safety rules collapsed (declared above).
- The zero-Pinecone grep gate: `grep -ri pinecone` over app/ scripts/
  requirements*.txt .github/ returns ONLY historical-comment matches in
  docs/ — pinned by a new test (tests/test_no_pinecone.py: an
  import-surface test asserting `import pinecone` fails and no
  app-module references the names — the permanent guard that the
  removal cannot silently regress).
- Full suite BOTH modes; commit+push+CI.

P10.4 — evidence + PROGRESS + STOP:
- docs/evidence/pgvector-p10-evidence.md: the removal inventory (every
  deleted symbol/test/dependency with its commit), the DECLARED
  removals table, the audit-job before/after, the grep-gate output, the
  suite numbers per step, the operator's external-disposal note (his
  action, zero repo calls), the rollback posture (post-P10: git revert
  + re-embed from uploads/ — §8.3).
- PROGRESS.md entry. STOP: Farhad reviews the P10 evidence; P8
  (copy/replace + orphan CLI + M-V8/M-V9) and P9 (hybrid) start only on
  his go, in his chosen order.

NOT IN P10: P8/P9 work; any .env edit (operator-owned); any Pinecone
API call (the external project is his to delete or ignore); deleting
tests whose subject SURVIVES; the stale run-g1-mutations.sh harness
(recorded as superseded, not repaired).
