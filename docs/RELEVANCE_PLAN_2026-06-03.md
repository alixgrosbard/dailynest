# Plan: killing the nonsense — relevance, vagueness, and over-capture

**Date:** 2026-06-03 · **Context:** first customer churned + chargeback over digest quality.
**Goal:** a Google-grade digest — every line concrete, correctly attributed, no duplicates, no mess — without ever hiding something that matters.

---

## 1. What "nonsense" actually is (from Samantha, Meg, Laura, Anne, Hazel)

The digest over-captures from school newsletters, then tries to clean up with ~15 render-time filters. The failures fall into five buckets:

| Bucket | Real example | Why it happens |
|---|---|---|
| **Vague fragments** | "First week", "Term 2 starts", "Full Season ends", "Cupcake pickup" | the parser extracts every dated-ish bullet, including contentless ones |
| **Adult / community noise** | galas, fundraisers, "wine down", adult chess opens, store craft "parties" | not the child's life, but it's in the same email |
| **Wrong division / grade** | "College Process" / "HS Report Writing" shown to a 1st-grader's family | newsletters are all-divisions; we attribute the whole thing |
| **Mis-attribution** | all-school "Coffee with the Principals" tagged "Charlie + Louie" | an all-school event gets attributed to every kid at the school |
| **Duplication** | same event twice (kid copy + Family copy), or one email → event + restated to-do | copies arrive from this-run parse + the durable store + over-attribution |

The common root: **we decide relevance and attribution in fifteen places, after the fact, with brittle keyword rules.** Patches fight each other (a closure hidden by the grade guard; a Family twin re-added by the completeness floor). That's the architecture that lost the customer.

## 2. The principle: judge relevance ONCE, then demote — never silently delete

Two complementary layers, not fifteen:

- **Deterministic floor (fast, safe, always on):** the unambiguous calls — school-wide closures are always kept; a grade RANGE that covers the kid matches; exact-title duplicates collapse; dismissed topics stay dismissed; far-future to-dos sort into Coming Up. These are now correct (shipped tonight).
- **AI quality check (the judgment calls, holistic):** the "does this make sense?" Opus pass over the *assembled* digest + the family (kids, grades, schools). It catches what rules can't reason about: "this is all-school, not Charlie's," "this fragment is vague," "these two are the same thing," "you hid something important." Shipped tonight, gated + env-off, ready to enable.

**The cardinal rule: demote, don't delete.** Every item has a home:
- **High relevance → full row.** Grade/division/school/activity match; concrete + dated; closures & logistics.
- **Low relevance but real → compact "More from [school]" tier.** Small text, one line each (`Title · date`), placed *lower* in the email — **not** behind a "+N more" link (per founder). This is the schoolwide block, generalized.
- **Noise (adult/community, vague) → recoverable "We hid…" footer.** One tap to restore. Never gone.

Nothing a parent might need is ever silently dropped — it's just ranked.

## 3. A single relevance signal (replaces the scattered rules)

One function, `relevance(item, family, now)`, returning a tier (`full` / `compact` / `hidden`) + reason, from signals we already compute:

- **Kid match:** grade (range-aware), school binding, division band, activity name, explicit kid prefix → `full`.
- **All-school logistics:** closure / no-classes / all-division / dismissal → `full`, attributed **Family** (never a specific kid).
- **All-school community** (principals coffee, all-school dinner, community talk): `compact`, **Family**.
- **Concrete + dated** but not clearly this family's: `compact`.
- **Vague fragment** (no concrete content, generic timeline placeholder) OR **adult/community** OR **wrong division**: `hidden`.

The AI check is the tie-breaker for the genuinely ambiguous middle; the deterministic tiers handle the rest. The score is a *ranking*, not a gate — it chooses the tier, it doesn't erase.

## 4. Staged rollout

- **Phase 1 — done tonight (live):** deterministic root fixes — school-wide-closure keep, range-aware grade match, kid/Family de-dup collapse, date-ordering, quoted-reply strip, single-item headline names the event, rising-grade year phrasing. Plus the AI quality check, built + tested + shipped **gated + OFF**.
- **Phase 2 — next (enable + measure):** flip `QC_QUALITY_CHECK_ENABLED=1` for the allowlist (Alix, Samantha, Meg, + Laura/Anne once emails are added); watch their next digests turn clean; widen the allowlist as it proves out. In parallel, **generalize the compact "More from [school]" tier to all users** (currently gated to one) and fix its "Schoolwide at [name]" label on forwarded senders.
- **Phase 3 — move relevance upstream:** have the parser extract *with* relevance + attribution in mind (whose event? concrete? this family's division?), so we stop over-capturing at the source instead of mopping up. This is the path to the "Google example" — eventually a single grounded model pass produces the digest (the `generate_holistic_briefing` prototype), with the deterministic completeness floor guaranteeing no near-term real item is ever lost.
- **Phase 4 — durable infra:** the canonical-item layer (one stored item per real-world thing, so kid/Family/multi-source copies can't diverge) + a persisted `qc_decisions` audit table to measure precision/recall of the AI check and tune it.

## 5. Guardrails (non-negotiable)

1. **Never silently delete a real item** — drop/demote routes to a recoverable footer; the AI check has a circuit breaker (discards any response that would remove ≥4 items AND >40% of the digest).
2. **Dismiss is final** — the AI check is told never to resurface a dismissed topic.
3. **Grounded** — every AI decision must cite a source email; no fabrication.
4. **Staged, never blind** — env kill-switch + allowlist; the deterministic pipeline is untouched when the check is off.
5. **Measured on the known-bad accounts** before widening.

## 6. What I need from you

- **Laura's + Anne's login emails** to add them to `QC_ALLOWLIST`.
- A **go** to flip `QC_QUALITY_CHECK_ENABLED=1` in Render (it's safe — gated, reversible, fail-open). Then we watch and widen.
