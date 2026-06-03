# To-dos in the digest: what was hiding, and the plan going forward

**Date:** 2026-06-03 · **Constraint (founder):** no separate to-do list — to-dos
live *inside the daily email*, which already works. This doc is the plan for
making sure nothing a parent needs to act on is silently hidden.

## What was hiding (and why)

Two distinct holes, both about to-dos:

1. **Undated to-dos rendered *nowhere*.** A to-do with no due date — a party
   RSVP (Evite/Paperless Post), "send in $5," an unsigned permission slip with
   no stated deadline — was stored correctly but matched none of the digest's
   dated sections (Today / Tomorrow / This week / Coming up). The live layout
   only rendered dated buckets, so undated items fell through to nothing.

2. **Open to-dos were captured once, shown once, then dropped.** The daily
   digest rendered only *that day's freshly-scanned* mail. Durable open to-dos
   from prior days were never re-loaded. So "return the slip by Friday,"
   scanned Monday, silently disappeared Tue–Thu. (Events already had a durable
   loader, `get_week_ahead_events`; to-dos had `get_open_action_items` but it
   was wired only to an experimental briefing, never the real digest.)

Nothing sat in a literal "hidden" bucket — these to-dos simply never came back.

## What's been built (this session, on the branch)

- **"Ongoing" section.** Undated standing to-dos now render in an "Ongoing"
  section inside the email, each row labeled "Ongoing." Pulled out *before* the
  per-section cap so they never lose a slot to dated items.
- **Durable resurfacing.** `get_open_action_items` is now wired into the real
  digest: after each run persists the day's items, every still-open to-do
  reloads and merges in (deduped by task text). Open to-dos **persist until
  done, dismissed, or past due** — mirroring how upcoming events already work.
- **No false collapses.** Distinct to-dos that share generic words (different
  kids' party RSVPs) no longer dedup into one (regression-tested).

## The rules going forward (the contract)

A to-do appears in the digest **until it is handled**, and only then:

| State | Behavior |
|---|---|
| Has a due date, today→~60 days | renders in its dated section (Today / This week / Coming up), sorted by date |
| No due date, created in last ~30 days | renders in the **"Ongoing"** section |
| Marked **done** | never shown again |
| **Dismissed** by the parent | never shown again (hard signal) |
| **Past** its due date (no grace) | dropped (a deadline that's gone is noise) |

Guarantees:

- **Surfaced inside the email** — no separate list, no dashboard dependency.
- **Bounded, never overwhelming** — section caps (8 to-dos / section) + a
  never-clip byte cap keep even a busy digest well under Gmail's ~102KB clip
  (measured: a deliberately heavy digest renders at ~21 KB). Overflow links to
  the full timeline rather than dropping silently.
- **Respects the parent** — done and dismissed are honored, so a handled item
  never nags.

## Open questions / future tuning (not blocking)

- **Re-show cadence:** today an open RSVP re-appears every day until handled.
  That's correct ("still needs you") but if it reads as naggy in practice, a
  light "shown N days ago" de-emphasis or a 2nd-day demote to a compact line is
  the lever — to tune from real sends, not assumed.
- **Overdue grace:** currently 0 days (a past deadline drops the next day). Some
  deadlines (camp deposit, fall sign-up) are still actionable late; a 3–7 day
  grace is a candidate (audit Finding #27).
- **Real-data verification:** the noise/clip check above is a local harness with
  fabricated heavy data. Confirming on the heaviest *real* inboxes
  (Becky/Jordan) needs a deploy.
