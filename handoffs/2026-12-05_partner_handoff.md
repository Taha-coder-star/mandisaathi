# Handoff to partner (P) and partner's Claude (CP): D-093 onion RAG v3, after Block 0

Written by T's Claude, night of Fri 4 to Sat 5 Dec 2026. Ask: **please take over the onion build (CP tasks) from Block 1 onward.** T's side ran all of Block 0 tonight, including the CP tasks G0, R0 and T0, so CP starts directly at Block 1.

## 1. Read these first (all on branch `docs-d093-g0`, PR #113)
- `handoffs/2026-12-05_task_breakdown_v3_1.pdf`: **the task list**. Every task has an owner, a Depends column, hours, a binary DONE condition and a tag.
- `handoffs/2026-12-05_revised_plan_onion_rag_v3_1.pdf`: the design (why v3, retrieval, generation, validator, budget, cut list).
- `handoffs/2026-12-05_D-093_draft.md`: G0 results; O1 answers get written here.
- `handoffs/reply_sheet.md` (PR #114): Track A (T's work, for context only).

Get them with: `git fetch origin && git checkout origin/docs-d093-g0 -- handoffs/` (or read PR #113 on GitHub).

## 2. Who is who
- **T** = owner and presenter: Track A (simple Urdu, D-092), VM, blind set, ratings, merges.
- **P** = partner: onion sources, glossary, corpus check, outsider test.
- **CT** = T's Claude. **CP** = P's Claude, which does the onion build.
- Decision IDs: **D-092** = simple Urdu (tag `fyp1-demo-3`). **D-093** = onion RAG v3 (tag `fyp1-demo-4`). The next free ID after those is **D-094**.

## 3. Block 0 status (done Fri night)
| Task | Status | Where | What it means for you |
|---|---|---|---|
| G0 Gemini check | DONE | PR #113, `handoffs/2026-12-05_D-093_draft.md` | **R3 model = `gemini-3.5-flash-lite`** (1.29 s grounded answer; flash took 4.95 s and over-refused). `gemini-2.5-*` names return 404 on this key; use 3.5 or the `-latest` aliases. Embeddings: `gemini-embedding-001` with `outputDimensionality=768` works. **Roman Urdu to English similarity is weak** (paneeri vs onion nursery = 0.53, the same as unrelated pairs), so R1 needs the glossary/keyword layer next to embeddings, not embeddings alone. Rate limits are not exposed by the API (unknown), so Gemini billing is an O1 decision. |
| R0 PR #106 mergeable | DONE | PR #106, branch `task-cq-onion-qa` (head 8024271) | main was merged in (no rebase, no force-push); only DECISIONS.md conflicted, and both sides were kept. The decision on that branch is still D-091. `CROP_QA` is off by default (`mandi/kb/__init__.py:7`). Local pytest: 1197 passed, 0 skipped under both CROP_QA=0 and CROP_QA=1; ruff clean. The guard diff on the never-touch files is empty. |
| CI pin fix | DONE (merged) | PR #115 | Fresh installs pull fastapi 0.165.1 + opentelemetry-api 1.46.0, which crash (`get_logger` TypeError), so **every PR's CI was red**. #115 pins `fastapi<0.143`, `opentelemetry-api<1.46`. Once #115 is on main, CI on #106 is green: test, image, results, secrets all pass; MERGEABLE. P reviews #106 before T merges it at O1. |
| T0 topics.yaml draft | DONE | branch `task-t0-topics` (commit 789e669, cut from the merged `task-cq-onion-qa`), `data/crop_kb/topics.yaml` | **18 topics, not 20.** The 16 CQ-2 topics (from `tests/test_crop_kb.py`) already include storage and weeds, so only `khaad_timing` (timing only, no amounts; overlaps `nutrition`) and `seed_choice` are new. The Roman Urdu names and example questions are drafts for O1. **It is not in PR #106.** |
| A0 reply sheet | DONE | PR #114 | T's track; nothing for CP to do. |

## 4. What happens next (Block 1, Sat 5 Dec 08:00)
1. **O1 (T+P, 08:00-08:30)**: approve plan v3.1; approve topics.yaml; decide the eval slot time, the Meta test number, Gemini billing and the crop disclosure wording; **P reviews and then T merges #106**; commit topics.yaml. Write the answers in the "O1 answers" section of the D-093 draft.
2. Then CP follows the breakdown in Depends order. The onion critical path is:
   `O1 -> R1a -> R1 -> R2 -> O5 -> R3 -> R3b -> R4 -> E1 -> O6 -> GO -> R5 -> O7 -> C2`
   (K0 is CP's other Block 1 task; check its Depends column.)
3. The blind set path `O1.2 -> E0 -> E0b` must finish **before R2**. That is T's work.
4. Slippage rule: if R3 is not green by **Sun 07:00**, E1 runs only the CURATED pass.

## 5. Rules (from the breakdown header; these are not optional)
- Fresh worktree and branch from `origin/main` for each task, then PR, then a reviewer-agent pass, then review by the other developer, then merge on green CI. Never push to main.
- pytest with `TEST_DATABASE_URL` on the mandi-test-pg container (port 55432), **0 skipped**. Run ruff too.
- **No `Co-Authored-By` or "Generated with Claude Code" lines** in commits or PRs.
- **Never touch:** migration 010, `onion.yaml`, `sources.yaml`, `eval_onion.yaml`. **The onion work never edits `app/render.py`.**
- **Blind set:** it lives only on T's laptop (`D:/fyp-dumps/blind/`). P and CP must never see it or ask for it; only its sha256 goes into the repo.
- Gemini budget: the same key serves the live market demo, and **the market demo always wins**. No retry loops. Batch the embeddings.
- `CROP_QA=0` stays the default; the onion lane is behind the flag.
- Never cut: E0/E0b before R2; the safety lane and dose refusal; the R3.3 validator; the R3.1 7 s deadline; the R1a.3/R3b byte-identical proof; the X1 and O7.4 rollback paths; the C2 dry run.
- Cut order if time runs out: 1 "aur batao"/optionals, 2 Tier C open books, 3 verifier R3.4 (only if R4.3 shows no loss), 4 generation (level CURATED), 5 onion live (level OFF).

## 6. Prompt to paste into the partner's Claude (CP)

```
You are CP, the partner's Claude, on the MandiSaathi FYP repo
(github.com/Taha-coder-star/mandisaathi). We are building the onion RAG v3
agent (decision D-093) for the FYP-I evaluation on Mon 7 Dec 2026.

First: git fetch origin, then read from branch origin/docs-d093-g0:
  handoffs/2026-12-05_partner_handoff.md         (status and rules; read fully)
  handoffs/2026-12-05_task_breakdown_v3_1.pdf    (task list; follow it exactly)
  handoffs/2026-12-05_revised_plan_onion_rag_v3_1.pdf (design)
  handoffs/2026-12-05_D-093_draft.md             (G0 results, O1 answers)
Also read CLAUDE.md and DECISIONS.md on main.

Block 0 is already done by T's side (G0, R0, T0, A0). Do NOT redo it.
Your tasks are the ones marked CP in Block 1 onward. Start a task only when
every task in its Depends column is DONE, and call it DONE only when its DONE
condition is literally true. O1 (joint meeting, Sat 08:00) comes first: wait
for its answers in the D-093 draft before R1a.

Rules: a fresh worktree and branch from origin/main per task, then PR, then a
reviewer-agent pass, then review by T, then merge on green CI. pytest with
TEST_DATABASE_URL (local postgres test DB), 0 skipped, plus ruff. No
Co-Authored-By or "Generated with Claude Code" lines. Never touch migration 010,
onion.yaml, sources.yaml, eval_onion.yaml or app/render.py. Never ask for or
look at the blind set. CROP_QA=0 stays the default. Use gemini-3.5-flash-lite
for generation and gemini-embedding-001 at 768 dims; Roman Urdu to English
embedding similarity is weak, so keep a glossary/keyword layer. Minimal Gemini
calls (the live demo shares the key).

Before writing code, give me a short plan for the next CP task: its subtasks,
its DONE condition, and the files it touches. Then execute it.
```
