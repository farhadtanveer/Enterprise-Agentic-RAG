# pgvector golden-question gate — PASS (23/23)

Date: 2026-12-10. Wrapper: `bash scripts/verify/pgvector-golden.sh`
(commit history: introduced `455ef69`, wrapper fixes recorded below).
Task: docs/tasks/pgvector-p6.md P6.3c/P6.4; design DECISION #10: the
cutover gate is a fixed ≥20-question set with the EXPECTED SOURCE
DOCUMENT known in advance, top_k=4, pgvector ALONE, EVERY question must
retrieve its expected document (100%). Pinecone parity is optional and
was NOT run.

## Verdict

**GATE PASS: 23/23 questions retrieved their expected document in top-k
(DECISION #10 requires 23/23). Every expected document ranked 1/4.**
P7 (cutover flip) may proceed on Farhad's §12.3 review.

## Environment (DECISIONS 1/2/3 as mandated)

- ISOLATED SCRATCH database `rag_verify_golden`: created, bootstrapped
  (extension + the CI-parity two-role path: bootstrap-existing.sql +
  rls-bootstrap.sql), migrations to head as rag_owner, seeded, gated,
  DROPPED by the wrapper's EXIT trap. Post-run probe: no
  rag_verify_golden database, no rag-verify-golden container.
- ZERO Pinecone: the container ran with PINECONE_API_KEY blanked — the
  wrapper printed the live proof ("0 byte(s) of content"). No namespace
  was created; no Pinecone code path was reachable.
- Dev `rag` UNTOUCHED (DECISION 1): document_chunks 0 / documents 4
  BEFORE == AFTER (exact row probes). The dead rows notes.txt and
  bad%00name.txt were never touched.
- ZERO LLM calls. Embedding budget (the only model spend, disclosed):
  **17 corpus embeddings** (one per document_chunks row — 12 synthetic
  docs × 1 chunk + company_it_handbook.md 3 chunks +
  service_desk_runbook.md 2 chunks) + **23 query embeddings** (one per
  question) = **40 total**. The two failed wrapper attempts below spent
  ZERO embeddings (run 1 died at the host-side preflight; run 2 died on
  the FIRST embeddings call with a 401 — a rejected request bills
  nothing).

## Preflight record (the live check b451d37 moved out of the hermetic suite)

Both sample-KB files referenced by manifest.json EXIST on the operator
host and entered the scratch world BY REFERENCE (rows only; nothing in
uploads/ read beyond existence/size/checksum for the seeded rows, never
modified):

- `uploads/01a1cecd-6389-7aad-a0c2-60bae13f1358/01a1cecd-6389-7aad-a0c2-60bae13f1358.md` (company_it_handbook.md)
- `uploads/01a1cecd-7f02-769f-bc46-731e3bdf1f80/01a1cecd-7f02-769f-bc46-731e3bdf1f80.md` (service_desk_runbook.md)

## Corpus inventory (seeded world: 14 documents, 17 chunks)

| Document | Scope | Chunks |
|---|---|---|
| golden-pkm4700-datasheet.md (DE) | org | 1 |
| golden-pkm4800-datasheet.md (DE, near-collision of 4711) | org | 1 |
| golden-spare-parts-pkm4711.md (EN, parts table incl. GSK-220) | org | 1 |
| golden-wartungsanleitung-de.md (DE prose, GW-12) | org | 1 |
| golden-maintenance-plan.md (EN markdown TABLE) | org | 1 |
| golden-error-codes.md (EN, E-codes) | org | 1 |
| golden-fehlercodes-de.md (DE, F-codes — vocabulary overlaps error-codes) | org | 1 |
| golden-onboarding-hardware.md (EN checklist) | org | 1 |
| golden-versand-de.md (DE) | org | 1 |
| golden-vpn-token-de.md (DE — topic overlaps the handbook's VPN section) | org | 1 |
| golden-team-bereitschaft.md (DE) | **group** (golden-team) | 1 |
| golden-team-rota.md (EN) | **group** (golden-team) | 1 |
| company_it_handbook.md (real sample KB) | org | 3 |
| service_desk_runbook.md (real sample KB) | org | 2 |

Questions (questions.json, 23): 10 de / 13 en; 5 model_number (≥3), 2
table (≥2), 16 prose; 5 on the two real sample-KB docs (≥3); 21 org
context (ORG_ONLY) + 2 group context (the seeded golden-member's
identity — the ONLY group-aware identity; no admin, no unfiltered read).

## The gate table (verbatim from the run)

```
golden-question gate — 23 questions, top_k=4, backend=pgvector ALONE (zero Pinecone, zero LLM; query embeddings disclosed)
| id | lang | dim | ctx | expected | hit | rank | top titles |
|---|---|---|---|---|---|---|---|
| gq-001 | de | model_number | org | golden-pkm4700-datasheet.md | HIT | 1 | golden-pkm4700-datasheet.md, golden-pkm4800-datasheet.md, golden-spare-parts-pkm4711.md, golden-versand-de.md |
| gq-002 | de | model_number | org | golden-pkm4800-datasheet.md | HIT | 1 | golden-pkm4800-datasheet.md, golden-pkm4700-datasheet.md, golden-spare-parts-pkm4711.md, golden-versand-de.md |
| gq-003 | en | model_number | org | golden-spare-parts-pkm4711.md | HIT | 1 | golden-spare-parts-pkm4711.md, golden-pkm4700-datasheet.md, golden-pkm4800-datasheet.md, golden-onboarding-hardware.md |
| gq-004 | de | model_number | org | golden-spare-parts-pkm4711.md | HIT | 1 | golden-spare-parts-pkm4711.md, golden-pkm4800-datasheet.md, golden-pkm4700-datasheet.md, golden-wartungsanleitung-de.md |
| gq-005 | en | model_number | org | golden-pkm4800-datasheet.md | HIT | 1 | golden-pkm4800-datasheet.md, golden-pkm4700-datasheet.md, golden-spare-parts-pkm4711.md, golden-error-codes.md |
| gq-006 | de | prose | org | golden-wartungsanleitung-de.md | HIT | 1 | golden-wartungsanleitung-de.md, golden-pkm4800-datasheet.md, golden-fehlercodes-de.md, golden-spare-parts-pkm4711.md |
| gq-007 | de | prose | org | golden-wartungsanleitung-de.md | HIT | 1 | golden-wartungsanleitung-de.md, golden-fehlercodes-de.md, golden-maintenance-plan.md, golden-pkm4800-datasheet.md |
| gq-008 | en | table | org | golden-maintenance-plan.md | HIT | 1 | golden-maintenance-plan.md, golden-wartungsanleitung-de.md, golden-onboarding-hardware.md, golden-error-codes.md |
| gq-009 | en | table | org | golden-maintenance-plan.md | HIT | 1 | golden-maintenance-plan.md, golden-onboarding-hardware.md, golden-wartungsanleitung-de.md, service_desk_runbook.md |
| gq-010 | en | prose | org | golden-error-codes.md | HIT | 1 | golden-error-codes.md, golden-fehlercodes-de.md, golden-spare-parts-pkm4711.md, golden-onboarding-hardware.md |
| gq-011 | en | prose | org | golden-error-codes.md | HIT | 1 | golden-error-codes.md, golden-fehlercodes-de.md, service_desk_runbook.md, golden-spare-parts-pkm4711.md |
| gq-012 | de | prose | org | golden-fehlercodes-de.md | HIT | 1 | golden-fehlercodes-de.md, golden-error-codes.md, golden-pkm4700-datasheet.md, golden-versand-de.md |
| gq-013 | en | prose | org | golden-onboarding-hardware.md | HIT | 1 | golden-onboarding-hardware.md, company_it_handbook.md, company_it_handbook.md, service_desk_runbook.md |
| gq-014 | en | prose | org | company_it_handbook.md | HIT | 1 | company_it_handbook.md, company_it_handbook.md, company_it_handbook.md, service_desk_runbook.md |
| gq-015 | en | prose | org | company_it_handbook.md | HIT | 1 | company_it_handbook.md, company_it_handbook.md, company_it_handbook.md, golden-onboarding-hardware.md |
| gq-016 | en | prose | org | service_desk_runbook.md | HIT | 1 | service_desk_runbook.md, service_desk_runbook.md, golden-vpn-token-de.md, golden-onboarding-hardware.md |
| gq-017 | en | prose | org | service_desk_runbook.md | HIT | 1 | service_desk_runbook.md, company_it_handbook.md, golden-onboarding-hardware.md, service_desk_runbook.md |
| gq-018 | de | prose | org | golden-vpn-token-de.md | HIT | 1 | golden-vpn-token-de.md, golden-versand-de.md, company_it_handbook.md, golden-fehlercodes-de.md |
| gq-019 | de | prose | org | golden-versand-de.md | HIT | 1 | golden-versand-de.md, golden-fehlercodes-de.md, golden-pkm4800-datasheet.md, golden-pkm4700-datasheet.md |
| gq-020 | de | prose | group | golden-team-bereitschaft.md | HIT | 1 | golden-team-bereitschaft.md, golden-team-rota.md, golden-versand-de.md, golden-fehlercodes-de.md |
| gq-021 | en | prose | group | golden-team-rota.md | HIT | 1 | golden-team-rota.md, service_desk_runbook.md, golden-team-bereitschaft.md, service_desk_runbook.md |
| gq-022 | en | prose | org | company_it_handbook.md | HIT | 1 | company_it_handbook.md, golden-vpn-token-de.md, company_it_handbook.md, company_it_handbook.md |
| gq-023 | de | prose | org | golden-onboarding-hardware.md | HIT | 1 | golden-onboarding-hardware.md, golden-versand-de.md, golden-wartungsanleitung-de.md, golden-fehlercodes-de.md |

**GATE PASS: 23/23 questions retrieved their expected document in top-k (DECISION #10 requires 23/23)**
```

## Discrimination notes (what the gate actually exercised)

- Model-number near-collisions: PKM-4711-A vs PKM-4711-B vs PKM-4811-A
  questions each rank THEIR datasheet/parts list 1 — the alphanumeric
  tokens discriminate (gq-001..005).
- Cross-language vocabulary: the EN error-codes doc vs the DE
  Fehlercodes doc (gq-010..012) and the DE VPN-Token guide vs the EN
  handbook VPN section (gq-018, gq-022) rank the right doc 1 despite
  shared vocabulary.
- The table dimension (gq-008/009) and German §-prose (gq-006/007) hit
  rank 1 without any hybrid/rerank machinery — exact pgvector KNN only.
- Group context: the two golden-team questions run under the member's
  identity and rank the group docs 1 (gq-020/021) — RLS + the derived
  access predicate delivered them; ORG_ONLY questions never see them
  (pinned offline by the g-bad negative control in tests/test_golden_gate.py
  on the same shapes).
- The gate CAN fail: the deliberate-MISS red-run is pinned offline
  (test_deliberate_miss_fails_the_gate — §11.4 M-V10): a miss produces
  rank=null and GATE FAIL with exit 1.

## Honesty record: THREE wrapper runs to green (all script-side; NO app code changed)

1. Run 1 REFUSED at the host-side preflight: the manifest paths were
   extracted with host `python -c` whose piped stdout carries `\r\n` on
   Windows — every `[ -f "path\r" ]` failed although both files exist.
   The preflight refused exactly as designed. Fix: sed extraction +
   defensive CR strip.
2. Run 2 died at the FIRST backfill embeddings call: OpenAI 401
   `invalid_api_key`. Cause NOT an expired key (this key worked in
   P5.6's b2.sh): the .env value is QUOTED (`OPENAI_API_KEY="sk-…"`) —
   compose's dotenv parser strips the quotes, raw `sed` passed them
   through. The rejected request billed nothing. Fix: the wrapper's
   `env_val` applies compose dotenv semantics (one pair of surrounding
   quotes + CR stripped). The role passwords are UNQUOTED in .env
   (verified by pattern count, no values printed) — the bootstrap
   ALTER ROLE therefore wrote exactly the values compose interpolates,
   so no cluster state drifted.
3. Run 3: PASS end-to-end (the record above).
