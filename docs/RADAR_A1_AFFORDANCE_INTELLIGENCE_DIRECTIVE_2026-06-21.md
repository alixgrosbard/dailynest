# Radar — A1 Directive: Affordances + Intelligence Layer (the real cutover blocker)

**Date:** 2026-06-21
**Why this is next:** Stage 1a is engine quality. A1 is what lets a human *use* Radar without losing what they've taught DailyNest. It's the **§A1 block** in `RADAR_CUTOVER_CHECKLIST_2026-06-21.md` and the **largest untouched chunk** — verified 2026-06-21: the Radar brief is still read-only (`radar_brief.py:48` "v1 is READ-ONLY: no Edit/Dismiss/Calendar affordances"), there are no user-facing dismiss/done/+cal routes for radar items, and LUP filtering has zero presence in the Radar path. Detail behind every claim: `docs/INTELLIGENCE_LAYER_REVIEW_2026-06-14.md`.
**Sequence:** after Stage 1a passes the real-data proof. Ahead of multi-kid labels.
**No code changed by this document.**

---

## The one-sentence version
Today, if a customer got Radar, they couldn't dismiss anything, the things they'd trained DailyNest to hide would silently come back, and the learning loop would go dark. A1 fixes those three before any customer sees it.

## What "done" means (the A1 acceptance gate)
A1 is done when, on the founder shadow:
1. The Radar brief renders **Dismiss + Done + (+Calendar)** on each item.
2. Dismissing a Radar item makes it **never come back** *and* lands a row in `dismiss_signals` that the next aggregator run sees.
3. The Radar brief's **hidden count and dismissed count match the live digest** for a few clean days (any "was hidden, now visible" item is a blocker).
4. Dismiss writes **straight to `radar_items`** — nothing depends on the legacy sync.

---

## Workstream 1 — Affordances on the brief (the buttons)
- Add Dismiss + Done + (+Calendar) to each rendered Radar row. The brief stays a **dumb projection** — buttons are links, no decision logic in `radar_brief.py`.
- Each button is a **signed link bound to `(user_id, item_id)`** — mirror the legacy security model (`web_server.py:6476`/`6753` already do this), so a leaked link can't act on someone else's item.
- **Effort weighting (grounded in real behavior — see `memory/digest_revealed_behavior.md`):** Dismiss is the high-value one — it's the learning input *and* the user's control. +Calendar is near-dead in real usage (most users never click it). Build +Calendar for completeness, but don't over-invest; put the polish into Dismiss.

## Workstream 2 — The routes behind the buttons
Each route does **two writes**, and that's the whole point:
- **Dismiss route:** (a) `update_radar_item_status(item_id, 'dismissed')` — acts on the *entity* (`database.py:10332`, currently has no user-facing caller); (b) emit `log_dismiss_signal` — so LUP keeps learning.
- **+Calendar/confirm route:** confirm the event **and** emit `log_engagement_event('calendar_added')` — the *positive* signal, so a thing you usually add-to-calendar isn't wrongly learned as unimportant.
- **Done route:** mark done + status write.
- **Reversible:** an undismiss path (legacy has `/event/<id>/undismiss`) — dismiss is never permanent-and-silent.
- **Reuse, don't reinvent:** wire to the same write-backs the legacy routes already use so the learning feed survives "for free"; the *new* part is the entity-level `update_radar_item_status` by `item_id`.
- **Bonus Radar genuinely improves:** entity-level dismiss can't bury an unrelated item (the legacy render-time-cluster dismiss footgun, review §2). This is a real upgrade, not just parity.

## Workstream 3 — LUP filtering in the resolver (NOT the brief)
- After resolving, evaluate each `active` radar item against `learned_patterns.should_hide_item(...)`; if it should hide, set **`status='hidden'(reason='learned_pattern')`** — a recoverable, auditable status, never a hard drop (honors never-silently-drop).
- **Reuse** `should_hide_item` + `_lup_log_filtered_item` + the four math protections (never hide: high-priority / urgent=high / deadline-within-window / registered-kid-match). **Do not reimplement them.**
- **Today this hides nothing** (LUP is 0-active fleet-wide). That's fine — the wiring must exist or it silently regresses the day a pattern matures. This is *plumbing now, inert now, required before cutover.*
- **Out of scope here:** whether to *enable* Active promotion (LUP revival / Phase C) is a separate product decision (cutover doc §C). A1 only requires the wiring.

## Workstream 4 — Stop depending on `sync_status_from_legacy`
- The legacy→radar sync (`radar_resolver.py:1713–1751`) is one-way and obs-link-dependent; it **freezes the moment the legacy digest stops running** at cutover. So the new routes write status **directly to `radar_items`**. The sync is fine as a shadow-phase mirror; it cannot be the cutover guarantee.

## Workstream 5 — Verification (the proof A1 works)
- **Parity on the founder account, a few days:** same hidden count + same dismissed count in the Radar brief as the live digest. Any item that was hidden and is now visible = blocker.
- **Learning continuity:** dismiss a Radar item → confirm a row in `dismiss_signals` → confirm the next aggregator run sees it.
- **Track A fragility fix (ship alongside):** make the dedup "never again" contract explicit — either dedup returns the `is_dismissed` flag so the caller can't forget the second check, **or** a regression test asserting "re-inserting a dismissed item's source email does not make it reappear." This is a latent P0: a well-meaning `AND dismissed_at IS NULL` added to a dedup query would resurrect every dismissed item (review §2).

---

## Build order inside A1
1. **Routes + entity-status writes (WS2) + buttons (WS1)** — this is what unblocks a human actually using Radar. Do it first.
2. **LUP-in-resolver (WS3)** — low risk today (inert), but required; build once buttons exist so the signal loop is testable end-to-end.
3. **Direct-write cutover (WS4)** + **verification (WS5)** — prove parity + continuity on the founder shadow before A1 is called done.

## What A1 is NOT
- Not LUP revival (enabling more aggressive hiding) — separate decision.
- Not multi-kid labels — that's the next engine item, after A1.
- Not a redesign of the brief — keep it a dumb projection; all intelligence lives in the resolver, all action in the routes.
