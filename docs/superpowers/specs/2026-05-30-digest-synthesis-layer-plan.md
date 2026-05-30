# DailyNest Digest Synthesis — Best-and-Final Plan (2026-05-30)

> Produced by a 10-agent design workflow: 4 senior-engineer designs (backend, email-UI,
> prompt/anti-hallucination, product) → 5 adversarial reviewers (62 holes: 6 critical,
> 22 high, 31 medium, 3 low) → synthesized best-and-final. Goal: make the digest read like
> a person briefing you (group related items + add a grounded "why"), matching Google's
> daily summary, building on DailyNest's already-strong attribution.

## 1. What we're building
Today the digest is a flat list of labels ("Jack — RSVP for Chess Tournament"). We add two
things: **grouping** (related to-dos collapse under one heading like "ECFS school RSVPs") and
a **"why" line** under items surfacing the one useful detail buried in the email ("Party
begins 2:00 PM at 109 W 27th St"). Every word is copied verbatim from the actual email —
never invented — and if anything is uncertain, we show nothing extra and the digest looks
exactly like today.

## 2. How it works
- **One new pass, run LAST** — after every pass that can move/drop/re-attribute/merge/cluster
  an item (dismiss filters, sanity re-attribution, the DB-sourced "coming up" reload,
  clustering, dedup). It annotates the **exact rows the parent will see**. This fixes the
  fatal flaw all 4 designs shared (they assumed the item list freezes right after extraction
  — it does not).
- **Annotate-only** — the pass may write back exactly two things: a `why` line on an item and
  a group `heading` over items. It cannot add, remove, re-date, or re-attribute anything.
- **Model** — one Claude call per digest (not per item), pinned explicitly to current Sonnet
  (not the older fallback the code silently uses).
- **Grounding (anti-hallucination core)** — the model must return, with each "why", the exact
  sentence it copied. Code (not the model) verifies that sentence is a word-for-word substring
  of the source email; no/!match → drop the "why". Every proper noun in a why/heading is
  checked against the source (closes the Aurora/Anaya wrong-name bug class). **A missing "why"
  is fine; a wrong one is unacceptable — bar = "present in source, or omitted."**
- **Fail-open ×3** — whole pass wrapped (error → today's plain digest); hard ~25s timeout;
  each why/heading validated independently.
- **Gate fails CLOSED** — defaults OFF if anything's wrong ("off" == byte-identical to today).
  Deliberate: every other allowlist here decayed to "on for everyone"; this one won't by accident.

## 3. What it looks like in the email
Grouping = a **header row over sibling rows in the same outer table** — no nested tables, no
bordered card (fixes the Outlook/Word hazard). Heading reuses the existing section-eyebrow
style (Nunito uppercase coral) with a known-good Outlook fallback.

```
  TODAY
  ─────────────────────────────────────────────
  COMPLETE SCHOOL RSVPS · ECFS        (group heading — Nunito coral eyebrow)

   [Jack]  Shabbat Dinner RSVP
           Party begins 2:00 PM at 109 W 27th St.     (why — copied from email)
           Edit · Dismiss · Who's got it? · See email

   [Jack]  NYC Pride March permission slip
           Cards go to teachers Friday; finish today. (why)
           Edit · Dismiss · Who's got it? · See email

   [Jack]  Before-School Music sign-up
           (no detail in the email → no why line; renders clean)
           Edit · Dismiss · Who's got it? · See email
  ─────────────────────────────────────────────

   [Lucie] Chess Tournament                           (ungrouped — exactly as today)
           RSVP by Tue.
           + Calendar · Edit · Dismiss · See email
```

Grouping is **within one date section only** — cross-date super-groups are structurally
unbuildable at the render layer and would orphan headings across sections. Task clusters
(near-term RSVPs) group within Today; a related event next week stays in its own section.
This matches what Google actually does.

## 4. MVP vs. later
**v1 — ship the "why" line first, as its own flag.** ~80% of the perceived gain, per-item (no
fragile cross-item logic). Includes: one synthesis call run last, current Sonnet, quote-grounded
"why" on Today/Tomorrow/this-week rows (events AND actions), a real byte guard, the replay
harness. We do NOT reuse the old `description` field (months of unaudited paraphrases) — new
quote-grounded `why` channel. At most one synthesis subtitle per row (a "Bring:"/"To-do:" line
wins); suppressed on "Looking ahead".

**v2 — grouping, behind a separate flag.** Action-family RSVP super-heading as a conservative
deterministic pass (shared source email + 2+ members + shared kid-or-school); headings
**assembled from grounded fields** (school short-name + activity type), never free-authored.

**Cut entirely:** cross-section grouping, nested group cards, time estimates ("15 min"),
per-item DB caching of why lines, any relocation of the existing event-clustering layer.

## 5. Rollout + verification
**The ramp gate is a replay harness, built before any non-founder sees it:**
1. Pull last ~30 days of real parsed data + source emails for the 5 friendlies.
2. Run synthesis offline against them (a few dollars, no staging).
3. Dump every (heading, why, exact source sentence, source email) into one HTML review sheet —
   100–200 real triples across all user types.
4. Founder reviews in one sitting. **Any single invented detail = halt and tighten before ramp.**
   Harness also reports "why" hit-rate per email-length bucket (long newsletters yield sparser
   whys — honest expectations, not a cherry-picked example).

**Gated sequence:** founder → 5 friendlies → all 47; the "why" flag ramps ahead of grouping.
A startup log line states exactly which emails synthesis is active for.

**Success signal (honest):** qualitative-win feature, not a metrics mover (78% open, ~19
clickers, dead dashboard). Cheap real signal: tag each dismiss/track event with `had_why`;
a *rising* dismiss rate on with-why rows is an automated hallucination smoke alarm. Plus a
one-tap "this why was wrong" link in the founder build.

## 6. Critical/High holes — and how the plan resolves each
- **"Frozen item set" is false (items dropped/re-attributed/reloaded-from-DB downstream).** →
  Synthesis runs as the very last step before render, on the final bucketed lists.
- **7-AM convoy / single web worker melts at scale.** → Jitter send times; moving sends off the
  single worker is the prerequisite for scaling past the 47 (flagged, not solved here);
  synthesis is one timed call, first thing skipped under load.
- **Adding fields to the parse call worsens truncation of real items.** → Synthesis is a
  SEPARATE later call; the load-bearing extraction JSON is untouched.
- **Reusing raw `description` ships unaudited text; actions have no such field.** → Rejected;
  new quote-grounded `why` for both.
- **No byte guard exists (phantom caps cited).** → Real guard ships same change: measure encoded
  HTML, threshold ~85KB (Gmail clips on MIME-encoded size, +10–30% over raw); over → shed whys,
  then headings, then tighten caps — never an item, never the footer. Validated vs. the known
  historically-clipped digest.
- **Cross-section group unbuildable at render.** → Intra-section grouping only; hero demo works.
- **Wrong cost/latency baseline (verifier is ~30 serial calls).** → Re-baseline on a real heavy
  digest; synthesis is one call, hard timeout, run concurrently with discovery, skipped above an
  item band (heavy days GROUP + cap number of whys instead of skipping the whole pass).
- **Older model in prod; validators only as safe as the model.** → Pin current Sonnet; the
  verbatim-quote substring gate is model-independent and non-negotiable.
- **Date-token validators miss a wrong location/instruction.** → Verbatim-quote-substring gate
  for ALL whys.
- **Orphan heading if a member is dropped after the heading is emitted.** → Headings computed
  from surviving rendered rows only; a heading renders only if 2+ members survive, else flat.
- **Proper nouns reopen Aurora/Anaya.** → Every proper noun checked vs. source; unverified → flat.
- **Render-time re-attribution flips kid after synthesis.** → Runs last; whys forbid kid names
  (pill shows the kid); headings derive any kid reference from final attribution.
- **Affordance links break if items re-keyed.** → Annotates the live dict in place; existing IDs
  untouched.
- **Gated allowlists decay to "on for everyone".** → Replay harness is the gate; gate fails
  closed; ramp tied to a written checklist, not a silent edit.

### Medium/Low (grouped)
Rendering: no nested tables (header row + siblings); reuse eyebrow style (Outlook fallback); one
subtitle per row with precedence; one centralized grouping rule (cluster badge suppressed inside
a group); single date-suppression fn (every row keeps a visible date). Pipeline: no caching of
free-text whys in v1; grouping is one deterministic, idempotent pass on the final list reading
clustering's output (not recomputing/relocating it). Prompt: truncated-middle → fail-to-absent;
same canonical body used to feed and to validate the quote.

## 7. Cost, effort, honest remaining risks
- **Cost:** ~$0.02–0.05/digest (one current-Sonnet call), lower with prompt caching. At 47 users,
  negligible.
- **Effort:** Medium. v1 (why line + byte guard + replay harness) is the bulk of the value at the
  lower end of medium; v2 (grouping) is the riskier higher-effort half, independently flagged.
- **Honest remaining risks:** (1) the convoy/single-worker scaling problem is real + pre-existing
  — this plan ramps safely to 47; thousands needs sends moved off the web worker first;
  (2) long newsletters yield sparse whys (truncated middle) — accepted as fail-to-absent;
  (3) Outlook can't be verified pre-ramp (no staging) — mitigated by the boring no-card design;
  (4) a subtly-wrong paraphrase that is a verbatim substring is the residual hallucination floor —
  mitigated by "See email" always present + the founder "this why was wrong" reporter.

## Implementation anchors (for the engineer)
Synthesis pass: immediately before `DigestSender` construction in `main.py:run_digest_for_user`
(~after `_pre_send_sanity_check`); render hooks in `digest_sender.py` `_v2_render_event_row` /
`_v2_render_action_row` (why subtitle) + byte guard in `generate_and_send`; gate fn modeled on
`_dismiss_enabled` but **fail-closed**.
