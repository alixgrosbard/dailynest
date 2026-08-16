# Digest 2.0 Adaptive Coming Up — plan for review (revised)

**Status:** plan only. No implementation in this PR. Flag stays off. No deploy.

Plan PR: https://github.com/alixgrosbard/dailynest/pull/41
Cursor Task: https://app.notion.com/p/3be4f2f99ec581d6868bf003346ebf87
Sister Roadmap: https://app.notion.com/p/3bd4f2f99ec5815fa396f8ca8eca8ea9

**Alix signed a 30-day base on 2026-08-16. This revision cuts that piece.**
It was the only part that deletes content, and it does not buy the clip
protection it was named for. Needs her OK before code.

## Verdict on the review

Agree with the core: start at 60, bytes only, no 8-row gate, gate-mismatch
as its own unflagged PR, reuse tier 1 instead of a new trimmer, founder-first
allowlist, name the Mason test, reuse the shipped `dn-final-trim` signpost.

Disagree on three points (locked below): do **not** fall back to 30 after a
trim; do **not** unconditionally widen Remember/fetch to 91; the
school-calendar triple-stamp claim is overstated (instance cache already
prevents a second stamp) but we still must not re-render on every send.

## What changed vs the signed card

The card wanted: busy → stop at 30; quiet → walk 60 then 90; trim inside 30
if it already clips.

That knob is wrong:

- A 2.0 whale clips because of **today + this week** (jessanfang /
  held-three). Adaptive never-drops those, so a new horizon cannot fix the
  clip. The bypassed ladder at `digest_sender.py` ~24191 is the clip fix —
  specifically **tier 1 only** (`_v2_enforce_final_byte_budget`: rows beyond
  today+14d, farthest-first, camp-start reserve, honest signpost). Tiers 2–5
  stay skipped on 2.0 (tier 3 ate Jordan’s after-school).
- ≥8 post-week rows inside 30 days is a normal September, not “long.” On a
  25KB email that is nowhere near clip, a 30-day cap deletes Mason’s
  Multi-Sport at day 31 — the defect 2.0 was raised to 60 to fix.

Revised product:

1. **Typical inbox, flag ON = today’s 2.0** (horizon 60). One render pass.
2. **Quiet** (raw HTML under 40,000): walk render to **90**. No invented rows.
3. **Over `HARD_FIT_CEILING`**: run **tier 1 only** of the existing never-clip
   ladder. Do not drop the horizon to 30.
4. **Today-whale still over after tier 1**: ship oversized (same as 2.0
   today). Do not run tiers 2–5.

```mermaid
flowchart TD
  start[2.0 render] --> flag{ADAPTIVE_COMING_UP_ENABLED and founder}
  flag -->|OFF| h60["Horizon 60 as today"]
  flag -->|ON| render60[Render horizon 60]
  render60 --> quiet{"raw HTML less than 40KB and items exist at 61-90?"}
  quiet -->|yes| h90[Include 61-90 already in parsed events]
  quiet -->|no| clip{"raw HTML over HARD_FIT_CEILING?"}
  h90 --> clip
  clip -->|yes| tier1["Tier 1 only: drop farthest Looking Ahead beyond 14d, camp reserve, dn-final-trim signpost"]
  clip -->|no| stamp[Stamp actual cutoff into safety gate]
  h60 --> stamp
  tier1 --> stamp
```

## Locked numbers (revised)

- Flag: `ADAPTIVE_COMING_UP_ENABLED` (bool, default OFF). Also
  `_is_oneshot_render()`. Also founder-first frozenset; env
  `ADAPTIVE_COMING_UP_ACCOUNTS` may only **narrow** (same pattern as
  `CONFLICT_HEADSUP_ACCOUNTS` / `SCHOOL_CALENDAR_ACCOUNTS`).
- Default / busy horizon: **60** (current 2.0). **Never 30.**
- Quiet walk: **90**, only if raw HTML **< 40,000**.
- Trim trigger: raw HTML **> `HARD_FIT_CEILING` (71,608)**. Pass that budget
  into the existing function; do not use 1.0’s softer `FINAL_BYTE_BUDGET`
  (61,608) on 2.0 or we will hide Mason on a digest that is not clipping.
- Never drop: today, this week, ≤14d, and **school-calendar spine rows**
  (30-day notice promise).
- Flag OFF: byte-identical. Gate stamp (PR a) is the only unflagged behavior
  change, and it changes holds not HTML.
- Sunset: retire once ON two clean founder weeks with no “where did soccer
  go,” then widen off the founder frozenset, then make this the only 2.0 path.

## Can this hide an important event?

**Short answer: not on a normal morning. Yes, on a whale morning, for things
more than 14 days out.** We cannot promise “nothing important ever
disappears.” We can promise a short list that must never disappear, and we
can stop the two ways a quiet fill or a clip trim would accidentally eat
soccer.

**A normal 2.0 morning (flag ON, email under ~71KB):** same email as today.
Horizon stays 60. Nothing extra is hidden. Mason at day 31 stays.

**What this will not hide** (tests must pin these):

- Today, tomorrow, this week (tier 1 only looks at Looking Ahead /
  `_la_row_sink`, not `_tw_row_sink`).
- Anything due in 14 days or less.
- School-calendar spine rows (first day, no-school, the 30-day childcare
  notice).
- Any row the 60-day render already showed, just because we then walked to 90.

**What it can still hide — honest trade:**

On a **whale** (raw HTML over `HARD_FIT_CEILING`), tier 1 drops the farthest
Looking Ahead rows beyond 14 days, with a “+N more” sign. Those rows stay in
the store and the timeline. That can be soccer at day 31, a checkup at day
16, a form due in 18 days. Camp *start* dates trim last, not never.
Money/medical are not extra-protected (`CAP_PRIORITY_ENABLED` is off).
Adding more “never drop” rules puts the whale back over Gmail’s clip, which
silently cuts the bottom of the email. Signposted trim is the lesser hide.
Today 2.0 does not trim, so Gmail does that silent cut instead.

**Two accidental-hide bugs we must not ship:**

1. **Quiet walk must not steal from the 60-day set.** If adding day 61–90
   pushes over the ceiling, drop the new 61–90 rows first. Never trim a
   day-31 row that was already on the 60-day briefing to make room for day
   75. Invariant: the 90-walk’s 0–60 titles are a superset of the 60-day
   render’s titles.

2. **Intentional trim must not HOLD the whole send.** The safety gate treats
   “6+ rows from one email, same day, zero rendered” as a wall. Exemption
   (d) is only beyond the horizon. Tier 1 trimming a 6-row pile dated day 45
   can park the entire briefing. Fix: a `dn-final-trim` signpost is not a
   wall. Test: 6 far same-source rows trimmed → the check returns empty
   (do not rely on founder never-hold).

**PR (a) does not hide a row.** It can *hold* a send that currently goes out:
a 2.0 pile dated day 45 that failed to render for a non-horizon reason is
wrongly excused today. After (a) that is a real hold. Watch the first 2.0
mornings after (a) for extra parks.

**Remember 91 on a thin calendar** does not hide in the renderer. It can
crowd the model. That is why 91 is only when the 0–60 store is already thin.

## Three PRs

### (a) Gate mismatch — unflagged, first, no HTML change

`generate_and_send` ~4145 always passes `today + DIGEST_RENDER_HORIZON_DAYS`
(30). Oneshot render uses 60. Dates 31–60 that render zero rows are wrongly
excused as “beyond horizon.”

Stamp `self._render_horizon_days` from the same value `_v2_bucket_items` used
(60 if oneshot else 30) and pass that date into the gate. 1.0 unchanged.
Tests in `tests/test_unfolded_source_beyond_horizon.py` plus a oneshot caller
test: day 45 with cutoff 30 is **not** exempt; day 45 with cutoff 60 **is**
exempt if it did not render.

If adaptive is later reverted, this fix stays.

### (b) Tier-1-only never-clip for 2.0 — the actual clip fix

Today: `if self._is_oneshot_render(): pass` skips the whole ladder.

Change: when adaptive flag ON (founder), call
`_v2_enforce_final_byte_budget(..., budget=HARD_FIT_CEILING)` with a
**max_tier=1** (new kwarg, default current behavior so 1.0 stays
byte-identical). Do not call compact / hard-fit / this-week tiers.

Reuse shipped `<!--dn-final-trim-signpost-->` markup. Keep
`CAMP_RESERVE_PER_GROUP`. In the new Later layout, `_la_row_sink` is
looking-ahead only; this-week rows live in `_tw_row_sink` and tier 1 never
sees them.

This is **not** a new trimmer in `adaptive_coming_up.py`. A `dn-final-trim`
result must not count as `unfolded_source` (see hide-invariants).

### (c) Quiet walk 60 → 90 — bytes only

After the 60-day render, if HTML < 40KB and parsed events/actions exist in
days 61–90, include them nearest-first and **stop before the next row would
force a tier-1 trim of the 0–60 set**. If the 90-day re-render is over
ceiling, peel 61–90 first (farthest in that band), then send. The 0–60 rows
from the first pass stay. Guard the re-render: save/restore `_manifest_rows`,
`_manifest_render_id`, `_manifest_tray_items`, `_v2_rendered_op_rows`,
`_v2_rendered_op_items` the same way tiers 4/5 do. Do not rely on
`RERENDER_COUNT_RESTORE_ENABLED` being on.

**Remember stays 60 unless the saved calendar is already thin.**
Unconditional `get_week_ahead_events(..., 91)` is not render-only: it feeds
the brief prompt (`oneshot_digest.py:1168` and `:2048`). A busy inbox would
pay tokens for 30 days it then throws away, and the model could mention a
day-75 item in the summary or a conflict 80 days out.

Quiet-90 store fill: before the brief, if stored events in the next 60 days
are already few, *then* fetch through 91 and put those extra lines in
Remember. If the 60-day store is already full, Remember stays 60. Test: empty
61–90 band → Remember prompt **byte-identical** at the two fetch widths.

Do **not** widen conserve. Do **not** change `get_week_ahead_events` default
(61). Optional `horizon_days` param, both SQLite and Postgres.

`school_calendar.REMEMBER_HORIZON_DAYS` stays 60 unless that same
thin-calendar branch runs; spine rows are exempt from trim either way.
`NOTICE_HORIZON_DAYS = 30` is unchanged (that is the childcare-notice
promise, and we are no longer dropping render to 30).

## Disagreements with the review (locked)

**No fallback to 30.** “Trim, then consider falling back” reintroduces Mason
on the next byte of pressure. Tier 1 already drops farthest-within-60. After
that, a still-over email is a today-whale. Horizon 30 does not help.

**No unconditional Remember/fetch 91.** Only when the 0–60 store is thin.
Otherwise quiet-90 is items the model already emitted from today’s mail.

**School-calendar stamp:** `_school_calendar_assurance_lines` caches on the
sender instance and `_generate_html_v2` does not clear it, so a second pass
does not stamp again. Still: typical send is one pass (start at 60), and
re-render must keep that cache. Do not “fix” this by clearing the cache at
the top of `_generate_html_v2`.

**One flag for (b)+(c), two PRs total after (a).** Clip-trim and quiet-walk
are one product flip. Split PRs if she wants to land (a) now and (b)+(c)
after. Not three flags.

## Tests

- (a) Gate: oneshot cutoff is today+60; 1.0 stays today+30; hold-92 exemption
  uses the stamped date.
- Flag unset / `=0`: HTML identical to current 2.0.
- **Mason by name:** 8 post-week rows inside 30 days + Multi-Sport at day 31
  + ~25KB HTML → day 31 **stays**. Comment: this is the accepted invert of
  the signed 30-day cap, not an accident.
- Quiet: 1–2 post-week rows, tiny HTML, items at 45 and 75 already in
  `parsed_data` → 75 **present**. Empty after 90 → no invented rows.
- Clip: over `HARD_FIT_CEILING` with far Later rows → farthest >14d dropped,
  `dn-final-trim` signpost, ≤14d / today / this week / school-calendar rows
  survive. A 16-day medical row survives. A 6-row same-source pile that was
  trimmed does **not** `unfolded_source`-hold.
- 90-walk superset: every title in the 60-day HTML is still in the 90-day HTML.
- Thin vs busy Remember: empty 61–90 band → prompt identical; busy 0–60 store
  → fetch stays 61.
- Flag registered in `_KNOWN_FLAGS`; `enabled_for` founder-only; env may only
  narrow.
- `get_week_ahead_events` default still ~61 days.

## Out of scope

- Old parser / judge / promoters
- 1.0 customers
- Flipping the flag
- `trigger_deploy`
- Inventing rows
- Dropping today / this week / ≤14d / school-calendar spine
- Re-enabling byte-budget tiers 2–5 on 2.0
- Ticking Roadmap Done until live
