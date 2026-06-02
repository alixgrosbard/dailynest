# Roadmap — to-do list + RSVP handling

Parked 2026-06-02 (founder decisions during the to-do/AI exploration). **Not built / not deployed** — captured so we don't get sidetracked re-deriving it.

## Decided

1. **No grace period on dated to-dos.** A to-do whose deadline has passed must not surface — ever. *(Done in code, staged on branch: `database.get_open_action_items` default `overdue_grace_days` 3 → 0. Note: this query also feeds the holistic briefing, so eyeball that when we deploy.)*

2. **No "event + duplicate to-do" pair.** We must not show an event AND a separate to-do that restates it. Specifically: **Paperless Post / invite RSVPs do NOT appear as standalone to-dos.**

3. **RSVPs belong on the event, not in the to-do list.** Under a Paperless Post event (e.g. a birthday party), show the **details (place / time)** and an **"RSVP" link** — fold the invite into the event row. *(To build later.)*

## Why (the root problem)

A standalone RSVP to-do is broken two ways:
- **No done-state** — we can't tell if she's already RSVP'd, so it nags about things possibly handled.
- **Un-ageable** — the RSVP to-do carries no date (the party's date lives on the *event*), so it can't drop when the party passes. It lingers ~30 days after the invite email arrives, regardless of when the party was. (This is exactly what surfaced past birthdays — Franny/Roma, Mia, Sheera — in the test.)

Folding the RSVP into its dated event fixes both: the event's date retires it, and the RSVP shows as context, not a separate nag. Where no event exists, drop the standalone RSVP.

## Status

Exploration only. The durable open-to-do list (`get_open_action_items`) is **not wired into the live digest** yet (that's the pending "open to-dos" feature). Build the above when/if that feature ships.
