# Learned Marketing Senders — Design

**Date:** 2026-06-05
**Status:** Approved (brainstorm), implementing on `prep/dedup-family-clip`.

## Problem

Marketing leakage is suppressed today by a **hand-edited** tuple `_MARKETING_DOMAINS`
in `attribution_rules.py`. The 2026-06-04 cross-base audit added 4 cultural-venue
domains by hand. This doesn't scale and depends on a human noticing leakage.

Goal: **learn marketing senders automatically** across the user base, safely, so
the hand list stops growing — without ever dropping a sender that carries a kid's
real school/camp/enrolled content.

A naive "≥3 Family events from one email = newsletter" heuristic was already
**refuted** (it false-drops real school newsletters and enrolled-camp calendars).
The safe discriminator is the **enrolled-program interlock** + an **AI double-check**.

## Non-goals

- Per-user marketing learning (this is base-wide; per-user dismissal is LUP's job).
- Replacing/removing hand-curated entries (the learner only *adds*).
- Recoverable hide UX for learned senders (decision: scan-drop, gated by AI + the
  per-email kid-token guard below).

## Architecture

```
NIGHTLY (cron -> /admin/marketing-learn/run):
  aggregate per-sender stats across ALL active users
    -> INTERLOCK filter   (exclude any domain with a kid/school/camp tie anywhere)
    -> CANDIDATE pre-filter (Family-only + >=1 cheap noise corroborator)   [approach A]
    -> AI double-check     (per candidate; "clearly marketing? bias to KEEP")
    -> WRITE confirmed     -> learned_marketing_senders (status='active')
    -> NOTIFY founder       (email: newly-dropped senders + evidence)

RUNTIME (unchanged seam):
  is_marketing_sender / is_marketing_domain_strict
     = hardcoded _MARKETING_DOMAINS  UNION  active learned_marketing_senders
  scanner Tier 2.1 drop, BUT bypassed per-email when the email carries this
  household's registered school/camp/enrolled-activity token ("unless it's
  about my kid"). Applies to learned senders AND hand-curated VENUE entries.
```

## Components

### 1. Data model — `learned_marketing_senders`
- `domain TEXT PRIMARY KEY`
- `status TEXT` — `active` (dropping) | `cleared` (exonerated; sticky, never re-flag)
- `score INTEGER` — corroborator strength (for ranking/telemetry)
- `reason TEXT` — short human-readable why (e.g. "AI: museum public-programming")
- `sample_subjects TEXT` — JSON list, evidence for the founder email/audit
- `user_count INTEGER` — distinct users it leaked to
- `first_flagged_at`, `last_evaluated_at` (UTC text)

CRUD in `database.py`. Migration inline in `_init_db()` (CREATE TABLE IF NOT EXISTS).

### 2. Aggregation + interlock + candidate filter (the "smarter" core)
Pure-ish function `compute_marketing_candidates(rows) -> [candidate]` over aggregated
per-domain stats so it is unit-testable. Stats per sender domain (across all users):
- `total`, `family_events`, `named_kid_events`, `user_count`
- `has_school_binding` — any user's `learned_senders.classification LIKE 'school:%'`
- `has_enrolled_tie` — any kid's `camp`/activity token matches the sender/subjects,
  OR `named_kid_events > 0`
- `skip_user_count` — `learned_senders.classification = 'skip'` count
- `dismiss_count` — from `dismiss_signals` for this sender
- `max_events_per_email` — group by `source_email_id`

**INTERLOCK (hard):** exclude if `named_kid_events > 0` OR `has_school_binding` OR
`has_enrolled_tie`. (General form of "Guggenheim runs a day camp → never drop.")

**CANDIDATE pre-filter (approach A):** keep if `family_events >= K` (default 3) AND
≥1 corroborator: `skip_user_count >= M` (default 2) OR `dismiss_count >= 1` OR
`max_events_per_email >= 3`. Exclude domains already in `_MARKETING_DOMAINS`,
already `active`, already `cleared`, and camp-platform roots (`_CAMP_PLATFORM_ROOTS`).

### 3. AI double-check
`ai_confirm_marketing(domain, display_name, sample_subjects, stats) -> ('drop'|'keep', reason)`.
- Pinned `claude-sonnet-4-20250514` (CLAUDE.md convention).
- Prompt: "Is this sender a marketing / public-programming / editorial newsletter
  blast — NOT a school, camp, club, or a program a child is enrolled in? Evidence: …".
  **Bias to KEEP** (don't drop) when unsure. Fail-open = KEEP on any error.
- `keep` → write `status='cleared'` (sticky cache; don't re-AI nightly).
- `drop` → write `status='active'`.

### 4. Orchestration endpoint `/admin/marketing-learn/run`
Admin-gated (`ADMIN_KEY`, fail-closed). Background-threaded + `&poll=1` (single-worker
caveat). Runs the pipeline, writes results, returns a JSON summary
(`candidates`, `newly_active`, `cleared`, evidence). Sends the founder a summary email
of `newly_active` (via the existing `/admin/notify` relay / Resend). `&dry=1` previews
without writing/dropping. Global kill switch env `LEARNED_MARKETING_ENABLED`
(default off until verified).

### 5. Runtime consumption + "unless it's about my kid" guard
- `is_marketing_sender` / `is_marketing_domain_strict` UNION active learned rows
  (cached in-process with a short TTL to avoid a DB hit per email).
- New `_VENUE_DOMAINS` subset (the hand-curated cultural venues) + all learned rows
  are **conditional**: the scanner skips the drop when the email body/subject carries
  one of the household's registered school/camp/enrolled-activity tokens (reuse the
  scanner's existing positive-tier token set). Keyed on the **enrolled-program token**,
  not a bare first name (avoids personalized-marketing false positives).
  Pure-commercial hand entries (DoorDash, Lego…) stay unconditional (no-op anyway).
- **Self-healing:** a now-relevant email passes the guard → extracted → produces a
  named-kid event → the nightly INTERLOCK removes the sender from `active` the next run.

### 6. Audit + reversibility
- `/admin/marketing-learn` — view the table + evidence.
- `/admin/marketing-learn/clear?domain=` — exonerate (set `cleared`, sticky). The
  founder's daily email is the backstop for the rare household that never registered
  the enrolled token.

### 7. Cron
`cron_marketing_learn.py` → hits `/admin/marketing-learn/run`. New `render.yaml` block;
**manual Render service creation** required (CLAUDE.md caveat). Daily ~04:00 UTC.

## Safety / failure modes
- **Interlock is the primary safety**; AI is the secondary gate; the per-email kid-token
  guard is the tertiary (and the un-blinding mechanism).
- AI fail-open = KEEP. Kill switch env var. `cleared` is sticky.
- Scan-drop blinding is mitigated by the per-email guard (self-heals) + daily email.
- No per-email AI cost (AI runs nightly per candidate sender only).

## Testing
- Unit: `compute_marketing_candidates` — interlock excludes named-kid/school/camp
  senders; pre-filter requires a corroborator; cleared/listed excluded.
- Consumption union + cache.
- The "unless it's about my kid" guard: a venue email with an enrolled token is kept;
  without it, dropped; personalized "Hi Emma!" without an enrolled token still drops.
- AI step mocked: keep→cleared, drop→active, error→keep.
- **Replay the real 2026-06-04 audit data** (`/tmp/spotcheck/da`): the 4 confirmed
  venue domains surface as candidates; `membershiptoolkit`/`parentsquare`/sports-club
  `ccsend`/`leagueapps` are excluded by the interlock; Guggenheim excluded (enrolled tie).

## Rollout
1. Ship code with `LEARNED_MARKETING_ENABLED` off.
2. Run `/admin/marketing-learn/run?dry=1` against live; eyeball candidates vs the
   manual audit (acceptance: matches, no school/club false candidates).
3. Flip env on; create the Render cron; watch the first founder email.
