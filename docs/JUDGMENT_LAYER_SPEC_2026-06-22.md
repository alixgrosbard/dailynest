# Judgment layer — spec (step 3, on the persistent entity)

**Date:** 2026-06-22. **Status:** spec for review; build is HELD until the foundation matching + dismiss are settled and the design review lands.
**Prereq:** the persistent entity store (step 2) — judgment is computed PER ENTITY (resolve once, judge once, persist), not per email and not at render.

## North star (the success metric, non-negotiable)
**No new patterns added to `attribution_rules.py` after launch.** A never-seen school / camp / studio must be handled right with **zero code change**. The judge is **real semantic judgment** (an LLM reasoning about the email's meaning), NOT the existing keyword rules fed to a model as a prompt. If we find ourselves adding a regex for the next org, the design has failed.

## Shape
One batched LLM-as-judge pass over a user's **entities** (not emails), writing structured judgment fields onto each entity, updated as new emails link in. Calibrated **abstention**: when unsure, say so — never guess. Deterministic floors (legal/marketing/distinctive-conflict) still run first as cheap pre-filters; the judge is the semantic layer on top, and its output is stored so it doesn't re-run from scratch nightly.

**Runs OFF the send path (founder add 2026-06-22).** The judge is a **pre-flight** pass that fills a buffer (the entity's stored judgment fields) ahead of send. It is **never inline on the gunicorn worker** — a slow/failed LLM call must never delay or block a digest. The renderer reads the already-judged entity; if judgment is stale/absent, it falls back to the deterministic floors (fail-open), never waits on the judge.

## Calibration — a golden validation set (founder add 2026-06-22)
"Calibrated abstention" must be **tested, not aspirational.** Maintain a golden set of labeled cases — **should-be-blank** (ambiguous / parent-level / adult-audience → no kid pill) and **should-show** (clear single/multi-kid) — plus relevance show/compress/drop, privacy sensitive/not, and self-sufficient/not exemplars. The judge passes only when it abstains on the should-be-blank cases and commits on the should-show cases at the target rate. This is the regression net for the north-star metric (a never-seen org handled right with zero code change).

**BUILT — `eval/judge_golden/` (2026-06-22, before the engine).** 25 hand-labeled cases across all five buckets (13 should-be-blank, 12 should-show), grounded in the 2026-06-07 defect audit + the exemplars above. `eval/judge_schema.py` carries the four-dimension verdict + the redaction rubric; `eval/judge_scorer.py` encodes the gate — `blank_abstention_rate == 1.0`, `false_attribution_rate == 0.0` (cardinal error), `commit_rate >= 0.9`, `privacy_leaks == 0`; `eval/judge_runner.py` validates + scores. `tests/test_judge_golden.py` proves the net catches an always-commit / always-blank / never-sensitive / redaction-leaking judge. **The engine builds against this net and must pass it AND a read-only dry-run before it touches the send path; it stays off the gunicorn worker (pre-flight buffer) and render-unchanged until then (founder, 2026-06-22).** See `eval/README.md` § "The JUDGE golden set".

## The FOUR dimensions it scores (all four, per founder 2026-06-22 — not attribution alone)

### 1. Relevance — show / compress / drop
Is this entity about the kids / worth the parent's attention? Output one of:
- **show** — a real kid/school/program obligation or event.
- **compress** — low-value reference (handbooks, FYI, recurring boilerplate) → collapse to a "see email" line, not its own row.
- **drop (recoverable)** — no kid/school/program tie at all (a parent's Apple repair, retail promo) → recoverable-hide, never silent.
Stored: `relevance` + `relevance_confidence`. This is the proactive gate that stops marketing/personal noise at the content boundary (replaces waiting for a dismissal).

**Two lines the judge must hold (founder, 2026-06-22), encoded in the golden set:**
- **Adult / community events.** A school- or community-org adult event the parent belongs to (synagogue/JCC happy hour, gala) → **show, no kid pill**, rendered in a clearly SECONDARY community/general spot, never styled like a kid event (`judge_0001`). A purely social invite with **zero** school/camp/program/community-org tie (a neighbor's dinner party) → **drop** (`judge_0025`).
- **Grade-specific vs all-school.** An all-school item from the kid's school (Closing Assembly, Town Hall) → **show, no kid pill** (`judge_0024`). A WRONG-grade-specific item — a grade no one in the household is in ("Class VIII dinner" for a 1st-grader) → **drop** (`judge_0002`). Labeling wrong-grade items "show" would train the judge to clutter the digest with other grades' events; this mirrors the grade-mismatch filter the pipeline already runs.

### 2. Attribution — confidence-scored kid-set, with abstention
Which kids, each with a confidence. Output: a **set of (kid, confidence)** on the entity, accumulated across linking emails (email 2 adds Lucie → the set grows). Render rule (founder): **one pill per confident kid; BLANK when none** — never "Family" as a fallback, never a guessed kid. Parent-level/governance items (PTA, committee, volunteer) resolve to **no kid** (an explicit parent/adult audience, not a child). Abstain (blank) rather than guess.

### 3. Privacy — sensitive-info gate
Flag sensitive health/therapy/diagnosis content (the therapist-name-in-the-digest leak). Default: **do NOT surface sensitive personal-health detail without explicit opt-in.** Output: `sensitive` flag + reason + a **de-identified `shared_label`**. Bias to NOT exposing.

**Owner's digest vs shared digest (founder, 2026-06-22):**
- In the **account owner's own** digest, a sensitive kid item renders **in full** — it's show + attributed to the kid (it's her child's appointment). Suppressing it from her would lose a real obligation.
- In a **shared** (co-parent / nanny) digest, it renders as the generic `shared_label` ("Jack — appointment", "Lucie — school meeting") with the therapist name + "therapy"/"IEP"/diagnosis stripped — **NOT hidden entirely.** The sharer still sees there IS an appointment, just not the private specifics.
- The golden set grades this with `privacy_suppress_terms`: any suppressed term surviving in the `shared_label`, OR a missing `shared_label`, scores as a **privacy leak** — the same failure class as not flagging sensitive at all.

### 4. Self-sufficiency — does the row stand alone?
Does the entity carry the venue / school / camp / organizer so a parent understands it without a kid pill? Output: `self_sufficient` flag; if false, flag for enrichment (pull the missing org/venue from a linked email) — the fix for bare "Camp Week 1 starts" / "Member — 10am" rows. A blank-attribution row especially MUST be self-sufficient (the title/venue carries it).

## Entity fields written by the judge
`relevance`, `relevance_confidence`, `kid_confidences` (JSON set of {kid, confidence}), `audience` (kid | parent | adult), `sensitive` + `sensitive_reason` + `shared_label` (the de-identified title for shared digests), `self_sufficient`, `judged_at`, `judge_version`. All persisted; re-judged only when a new email links in or facts change.

## LUP as an input, not the judge
The dormant Learned-User-Patterns signal becomes ONE input to the relevance score (what this user has dismissed before), not the decision itself.

## Order of operations (held)
1. Foundation matching settled (reschedule re-link, same-org-different-domain, kid-overlap) + dismiss-persistence spec.
2. Design review lands.
3. **This judge** — build the four-dimension pass on entities.
4. Thin the renderer to a faithful projection of the judged entity (delete the now-redundant render-time folds/guards), gated on the judge being live. Renderer-thinning is LAST.
