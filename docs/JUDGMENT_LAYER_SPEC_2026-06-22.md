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

## The FOUR dimensions it scores (all four, per founder 2026-06-22 — not attribution alone)

### 1. Relevance — show / compress / drop
Is this entity about the kids / worth the parent's attention? Output one of:
- **show** — a real kid/school/program obligation or event.
- **compress** — low-value reference (handbooks, FYI, recurring boilerplate) → collapse to a "see email" line, not its own row.
- **drop (recoverable)** — no kid/school/program tie at all (a parent's Apple repair, retail promo) → recoverable-hide, never silent.
Stored: `relevance` + `relevance_confidence`. This is the proactive gate that stops marketing/personal noise at the content boundary (replaces waiting for a dismissal).

### 2. Attribution — confidence-scored kid-set, with abstention
Which kids, each with a confidence. Output: a **set of (kid, confidence)** on the entity, accumulated across linking emails (email 2 adds Lucie → the set grows). Render rule (founder): **one pill per confident kid; BLANK when none** — never "Family" as a fallback, never a guessed kid. Parent-level/governance items (PTA, committee, volunteer) resolve to **no kid** (an explicit parent/adult audience, not a child). Abstain (blank) rather than guess.

### 3. Privacy — sensitive-info gate
Flag sensitive health/therapy/diagnosis content (the therapist-name-in-the-digest leak). Default: **do NOT surface sensitive personal-health detail without explicit opt-in.** Output: `sensitive` flag + reason; a sensitive entity is suppressed from the shared digest (recoverable) or rendered with the detail redacted, per the opt-in policy. Bias to NOT exposing.

### 4. Self-sufficiency — does the row stand alone?
Does the entity carry the venue / school / camp / organizer so a parent understands it without a kid pill? Output: `self_sufficient` flag; if false, flag for enrichment (pull the missing org/venue from a linked email) — the fix for bare "Camp Week 1 starts" / "Member — 10am" rows. A blank-attribution row especially MUST be self-sufficient (the title/venue carries it).

## Entity fields written by the judge
`relevance`, `relevance_confidence`, `kid_confidences` (JSON set of {kid, confidence}), `audience` (kid | parent | adult), `sensitive` + `sensitive_reason`, `self_sufficient`, `judged_at`, `judge_version`. All persisted; re-judged only when a new email links in or facts change.

## LUP as an input, not the judge
The dormant Learned-User-Patterns signal becomes ONE input to the relevance score (what this user has dismissed before), not the decision itself.

## Order of operations (held)
1. Foundation matching settled (reschedule re-link, same-org-different-domain, kid-overlap) + dismiss-persistence spec.
2. Design review lands.
3. **This judge** — build the four-dimension pass on entities.
4. Thin the renderer to a faithful projection of the judged entity (delete the now-redundant render-time folds/guards), gated on the judge being live. Renderer-thinning is LAST.
