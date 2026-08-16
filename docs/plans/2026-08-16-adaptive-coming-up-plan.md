# Digest 2.0 Adaptive Coming Up — plan for review

**Status:** plan only. No implementation in this PR. Flag stays off. No deploy.

Alix signed the product on 2026-08-16. Source of truth while building:
[Cursor Task card](https://app.notion.com/p/3be4f2f99ec581d6868bf003346ebf87).
Sister [Roadmap row](https://app.notion.com/p/3bd4f2f99ec5815fa396f8ca8eca8ea9).

This document is the implementation plan another session should review before
code lands. It pokes holes in the signed card, then locks numbers and file
touch-points.

## What to build (plain English)

Coming Up is the “later this month” part of the briefing.

- If today is already a long list, only look 30 days ahead so Gmail does not
  chop the bottom.
- If it is a quiet week, look further (60, then 90) so the email does not look
  empty.
- Today and this week always stay.
- Never invent items.

## Holes in the signed plan (read these first)

These are real. The build still follows what Alix signed, with the smallest
corrections so the code does not lie.

### 1. “Long at 30” will hide Mason-class soccer on a typical Alix morning

2.0 was raised to 60 days because Mason’s Multi-Sport died at 31 days. Adaptive
ON starts at 30 and only walks to 60/90 when Coming Up is **short**. Inverse of
the signed short test (`< ~8 Coming Up rows` AND `< ~40KB`) means **≥8 Coming
Up rows in the next 30 days → day 31 never renders**, even if the email is 20KB
and nowhere near a Gmail clip. That is the “where did soccer go” sunset risk,
on the busy inbox this work is for.

Plan: implement the signed rule anyway (8 AND 40KB to look further). Do **not**
add a silent enrolled/camp exception unless Alix overrides on this plan. The
flag exists so she can look at a real briefing before anyone feels this.

### 2. ~40KB is not Gmail’s clip line

Real numbers in [`digest_qa_checks.py`](../../digest_qa_checks.py):

- encoded clip **102,400**
- raw HTML clip **74,200**
- renderer ceiling **71,608** (`HARD_FIT_CEILING`)
- soft budget **61,608**

40KB is only “well under.” Use **40,000 raw bytes** as the *expand* headroom.
Use **`HARD_FIT_CEILING` (71,608)** as the *trim* line. Do not pretend 40KB is
the clip.

### 3. “Use existing hard-fit / Coming Up cap / +N more” does not work on 2.0 today

[`digest_sender.py`](../../digest_sender.py) skips the entire never-clip ladder
when `_is_oneshot_render()` (Jordan’s after-school vanished behind a trim,
2026-08-14). `COMING_UP_CAP` is **30**, not 8. The count-cap “+N more” is empty
unless `CAP_PRIORITY_ENABLED`.

We will **not** turn the 1.0 ladder back on (tier 3 trims this week). Adaptive
ON gets a **Coming-Up-only** farthest-first trim, never today / this week / ≤14d.

### 4. Quiet 90 only works if Remember can see day 61–90

Render-only 90 cannot invent store items. [`get_week_ahead_events`](../../database.py)
is hardcoded `+61 days`. Remember filters at
[`REMEMBER_EVENT_HORIZON_DAYS = 60`](../../oneshot_digest.py). Flag ON must
widen **Remember + that fetch** to 90.

Do **not** change the default 61-day window (1.0 dashboard / parser still use
it). Do **not** widen conserve (that force-injects far enrolled rows onto long
weeks).

### 5. Safety-gate mismatch is already a 2.0 bug with the flag off

Renderer uses 60 for oneshot; [`generate_and_send`](../../digest_sender.py)
always passes `today+30` into the gate. Dates 31–60 that fail to render are
wrongly treated as “beyond horizon, expected empty.” Closing this does **not**
change HTML. Stamp the horizon the renderer actually used on **every** 2.0
send, flag on or off.

### 6. 2.0 does not have a “Coming Up” section in the email

New layout merges this week + later into **Later**
([`alix_7am.html`](../../tests/fixtures/oneshot_2026_08_14/alix_7am.html)).
“Coming Up rows” means items dated **after this calendar week**, not Later rows
(those include this week). Today + this week never enter the adaptive list.

### 7. Two-pass HTML is required

Bucket time cannot know final size. Render at 30, then maybe re-render at 60,
then 90 (guarded, max two extra passes). Same recursion shape as
compact/hard-fit, with its own flag so we cannot loop.

No disagreement with: keep today/this week; never invent rows; 2.0 only; flag
default OFF; don’t touch parser/judge/promoters; don’t flip the flag; don’t
deploy.

```mermaid
flowchart TD
  start[2.0 render] --> flag{ADAPTIVE_COMING_UP_ENABLED}
  flag -->|OFF| h60["Horizon 60 as today"]
  flag -->|ON| h30[Render horizon 30]
  h30 --> short{"Coming Up less than 8 AND HTML less than 40KB?"}
  short -->|yes has 31-60| h60b[Re-render 60]
  short -->|yes has 61-90| h90[Re-render 90]
  short -->|no| clip{"HTML over HARD_FIT_CEILING?"}
  h60b --> short
  h90 --> clip
  clip -->|yes| trim["Trim Coming Up farthest-first never drop 14d or this week"]
  clip -->|no| stamp[Stamp actual cutoff into safety gate]
  h60 --> stamp
  trim --> stamp
```

## Locked numbers

- Flag: `ADAPTIVE_COMING_UP_ENABLED` (bool, default OFF, not chained). Code also
  requires `_is_oneshot_render()` so a stray env flip cannot move 1.0.
- Base horizon: **30**
- Walks: **60**, then **90**
- Expand if: Coming Up (post-week) **< 8** AND raw HTML **< 40,000**
- Trim if: raw HTML **> HARD_FIT_CEILING**
- Never drop: today, this week, anything due in **≤14 days**
- Flag OFF oneshot: keep hardcoded **60** (current). Flag OFF 1.0: keep **30**.
- Sunset: retire once ON two clean weeks with no “where did soccer go”
  reports, then this is the only 2.0 path.

## Where the code changes

New module [`adaptive_coming_up.py`](../../adaptive_coming_up.py) (small,
testable; same pattern as `civic_content.py` / `clue_attribution.py`):

- `enabled()` — env at call time
- Constants above
- `choose_horizon(as_of, post_week_dates, html_bytes, current_horizon, max_horizon=90)`
  — pure: stay / walk 60 / walk 90 / stay-and-trim
- `coming_up_in_band(rows, as_of, lo, hi)` — nearest first
- `trim_farthest(rows, as_of, keep_within_days=14)` — never returns a drop of
  ≤14d; may return “still over, nothing left to trim” (today-whale; ship
  oversized, same as 2.0 today)

[`digest_sender.py`](../../digest_sender.py):

- Replace the two hardcoded oneshot `60`s (`_v2_bucket_items` ~16173,
  late_actions ~22631) with `self._render_horizon_days` (default: 60 if oneshot
  else `DIGEST_RENDER_HORIZON_DAYS`).
- Adaptive ON: start at 30. After HTML assembly, walk or trim via the helper;
  re-render at most twice; Coming-Up-only trim with an honest “+N more”
  signpost (do not call compact / hard-fit / this-week tiers).
- Stamp `_render_horizon_date` from the **final** horizon. `generate_and_send`
  ~4145 passes that into the gate instead of always `DIGEST_RENDER_HORIZON_DAYS`.
  Flag-off oneshot therefore passes **60**, which closes today’s mismatch
  without changing bytes.

[`oneshot_digest.py`](../../oneshot_digest.py):

- Keep `REMEMBER_EVENT_HORIZON_DAYS = 60` (existing tests pin this).
- Flag ON: Remember filters and the week-ahead fetch use **90**. Conserve stays
  60 for enrolled / 0 otherwise (do not force-inject 61–90).
- `adaptive_coming_up_enabled()` lives in the new module; oneshot just calls it.

[`database.py`](../../database.py) + [`database_pg.py`](../../database_pg.py):

- `get_week_ahead_events(..., horizon_days=61)` — default unchanged. Oneshot
  Remember passes `91` when the flag is on. Measurement-parity: both backends,
  same default.

[`web_server.py`](../../web_server.py) `_KNOWN_FLAGS`: register next to the
other 2.0 flags with the sunset comment.

[`CLAUDE.md`](../../CLAUDE.md): one flag blurb, sunset included.

[`docs/DIGEST_THAT_WORKS_2026-08-14.md`](../DIGEST_THAT_WORKS_2026-08-14.md):
one short note that Coming Up is size-adaptive behind this flag. Do not add a
scanner tier. Do not edit the frozen
[`alix_7am.html`](../../tests/fixtures/oneshot_2026_08_14/alix_7am.html) bar.

## Tests (`tests/test_adaptive_coming_up.py`)

Reuse the [`test_oneshot_layout.py`](../../tests/test_oneshot_layout.py) sender
harness (oneshot + new variant + pinned 2026-08-14 7am).

- Flag unset and `=0`: HTML identical to current 2.0 (60-day Mason-class row at
  day 31 **stays**; day 75 **absent**). Also `enabled()` false.
- Flag on, long: many post-week rows inside 30 days + a day-45 row → day 45
  **absent**; today/this week intact.
- Flag on, quiet: 1–2 post-week rows, HTML tiny, items at day 45 and day 75 →
  both **present**. Empty after 90 → no invented rows.
- Flag on, clip: 0–30 already over `HARD_FIT_CEILING` → farthest Coming Up
  dropped first; a ≤14d row **survives**; today/this week **survive**.
- Safety gate: oneshot flag-off passes cutoff = today+60; adaptive 90 send
  passes today+90; a zero-render pile on day 45 is **not** exempt when cutoff
  is 30, **is** exempt when cutoff is 30 and the date is 45 (existing hold-92
  shape, with the real date).
- Flag registered exactly once in `_KNOWN_FLAGS`.
- `get_week_ahead_events` default still stops ~61 days; `horizon_days=91`
  includes day 75.

Do not flip the flag. Do not `trigger_deploy`.

## Implementation checklist (not done in this PR)

- [ ] Add `adaptive_coming_up.py` (flag, 30/60/90 chooser, farthest-first trim,
      never-drop ≤14d) and register `ADAPTIVE_COMING_UP_ENABLED` in
      `_KNOWN_FLAGS` + CLAUDE.md sunset
- [ ] Wire `digest_sender`: oneshot flag-off stays 60; flag-on starts 30 then
      walk/trim; stamp real cutoff into safety gate (also fix flag-off 2.0 gate
      30-vs-60 mismatch)
- [ ] Flag-on Remember + `get_week_ahead_events(horizon_days=91)` so quiet 90
      can see store items; do not widen conserve or the default 61-day fetch
- [ ] `tests/test_adaptive_coming_up.py`: flag-off identical, long, quiet,
      clip, never-drop ≤14d, gate cutoff, flag registry, DB window
- [ ] Implementation PR + Cursor Task card (Link, Where it is). No flag flip,
      no deploy, no Roadmap Done until live

## Out of scope

- Old parser / judge / promoter pile
- 1.0 (non-2.0) customers
- Flipping the flag
- `trigger_deploy`
- Inventing rows to fill a quiet day
- Dropping today / this week / ≤14d items to save bytes
- Ticking the Roadmap row Done until this is on the site
