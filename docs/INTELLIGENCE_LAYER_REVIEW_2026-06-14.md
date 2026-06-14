# DailyNest — Intelligence Layer Review (Dismiss + LUP)

**Date:** 2026-06-14
**Scope:** Read-only review of the two "intelligence" behaviors on production `main` @ `62575737`: **Dismiss** ("I clicked Dismiss → this never shows again") and **LUP** (Learned User Patterns — the system that learns which senders/activity-types a user finds unimportant and hides them). Goal: confirm the layer is still intact, and flag what could break it — especially the upcoming Radar cutover.
**No code changed by this document.**

> **Live runtime state (verified 2026-06-14 via `/admin/lup/status` + `/admin/lup/activity-type-distribution`):**
> - **Aggregator healthy:** last run 2026-06-14 03:01, 48 users, 12,738 items in window, **0 failed, 0 stuck**, p95 541ms.
> - **Taxonomy OK:** `other_pct` 4.3% (action_items) / 3.4% (pending_events); both `taxonomy_health: OK`.
> - **⚠️ Patterns by state: 1,097 observed, 0 candidate, 0 active.** Only **Active** patterns hide anything, so **LUP filtering is currently a no-op fleet-wide** — it is learning but hiding nothing for anyone (see new §1a). This is consistent with the early-June "0-active fleet-wide" note; nothing has matured in the weeks since first eligibility.

---

## TL;DR (plain version)

**Your intelligence layer is intact and correct on the live system today.** Dismiss reliably makes an item never reappear, and the LUP machinery (learning + render-time filtering) is wired correctly and runs cleanly nightly. The design is sound. **One live caveat (verified 2026-06-14):** LUP currently has **0 active patterns** (1,097 observed, 0 promoted), so the *filtering* arm hides nothing in production right now — it's learning but not yet acting (see §1a). Worth understanding why nothing has matured; it also means the cutover risk below is, for the moment, dropping a feature that isn't firing yet.

**The risk is the Radar cutover, not the current code.** The new engine, as built today, would **silently regress all of it**:
1. **LUP filtering doesn't exist in the Radar path at all** — learned hiding would just stop. Items a user trained DailyNest to hide would reappear, with no error.
2. **The Radar email is read-only (no Dismiss/+Calendar buttons)** and there are **no dismiss routes for Radar items** — so after cutover the learning loop goes dark (no new signals) *and* users can't dismiss.
3. **The legacy→Radar status sync is one-way and fragile** — some already-dismissed items can leak back as visible.

None of this is live yet (Radar is founder-only shadow). But **these are cutover blockers for the intelligence layer**: they must be fixed before Radar serves any customer, or the rebuild trades a working brain for a prettier-but-forgetful one.

There's also one **Track A fragility** worth fixing for its own sake (below): "never again" works today but rests on an implicit contract that a future refactor could break.

---

## 1. How it works today (and why it's healthy)

### Dismiss (Track A — live)
- User clicks Dismiss → routes `/event/<id>/dismiss` and `/action/<id>/dismiss` (`web_server.py:6476`, `6753`) set the row's dismissed state in `pending_events` / `action_items`, keyed by a **signed token bound to `(user_id, item_id)`** — so a leaked link can't dismiss someone else's item. ✅
- Auditable (`dismiss_signals` table) and **reversible** (`/event/<id>/undismiss`, `/action/<id>/undismiss`). Not permanent-and-silent. ✅
- The same dismiss action **feeds LUP** via `log_dismiss_signal` — this is the learning input. ✅
- The +Calendar confirm also feeds LUP a *positive* signal (`log_engagement_event('calendar_added')`, `web_server.py:4892`) so a thing you usually add-to-calendar isn't wrongly learned as unimportant. ✅

### LUP (Track A — live)
- Nightly aggregator (`lup_aggregator.py`, `cron_lup_aggregator.py`) scores patterns from the signals; the math **constants in code match LUP.md exactly** (8 thresholds + `RECENCY_HALFLIFE_DAYS = 90`, floor 0.05). ✅
- The `sender_domain` firewall holds — `_validate_feature_type` raises (not `assert`, so it survives `-O`), and `score_features` short-circuits. ✅
- Four math protections are present in `score_item` (never hide high-priority / urgent=high / deadline-within-window / registered-kid-match). ✅
- Render-time filtering at `digest_sender.py:_lup_filter_for_render` (`3805–3864`, called at `3688` + `12869`) logs **every** drop via `_lup_log_filtered_item` — no silent-drop path. ✅
- Kill switch `LUP_FILTERING_ENABLED` is checked **before** the allowlist; `_lup_user_in_allowlist` returns True for all (universal rollout, dead-but-parked frozenset kept for rollback). ✅

**Verdict on today's system: solid.** Dismiss is well-designed, LUP is healthy and auditable. The concerns below are about *preserving* this, not repairing it.

## 1a. Live finding — LUP is learning but hiding nothing (0 active patterns)

Verified 2026-06-14: **1,097 observed patterns, 0 candidate, 0 active.** Only Active patterns are applied at render time, so **today LUP filtering hides zero items for every user**, even though the aggregator runs cleanly nightly and the signals are accumulating.

Why this matters two ways:
- **It de-risks the cutover concern in the short term:** §3's "Radar silently drops LUP filtering" is currently dropping a no-op. There's a window where the Radar can ship *without* LUP filtering and lose nothing observable — but that window closes the moment patterns start maturing, and the *learning* gap (§4) still bites immediately.
- **It raises a more pressing question than the cutover:** why has nothing reached Candidate/Active in ~3 weeks of eligibility (first-Active eligibility moved to ~5/23)? Either (a) correctly conservative — signal density per `(user, feature)` simply hasn't crossed the promotion threshold yet, which is plausible and fine; or (b) promotion is **stuck** — a threshold/cooldown/gate bug silently preventing Observed→Candidate→Active. **Suggested check:** in `lup_aggregator.py`, trace the Observed→Candidate promotion path against a real high-dismiss `(user, feature)` and confirm the math can actually cross the threshold with current constants; confirm `dismiss_signals` volume per feature is non-trivial. If it's (a), document the expected time-to-first-Active so "0 active" stops looking like a bug. If it's (b), that's the highest-value intelligence-layer fix on the board — the whole learning loop is dark.

---

## 2. Problem A — Track A dismiss "never again" is correct but fragile (fix for its own sake)

**What's true today:** after `add_pending_event` / `add_action_item` resolves a dedup match, `main.py` immediately re-checks `is_event_dismissed()` / `is_action_dismissed()` (`main.py:2219`, `528`) and filters the item out. That's the safety net that makes re-scans and follow-up emails not resurrect a dismissed item.

**Why it's fragile:** the dedup queries (`database.py:4836`, `5285`, `5308`) **deliberately match dismissed rows** so they can return the correct existing ID — and rely on the *caller* to then check dismissed-ness. This is an **implicit contract**:
- If someone "optimizes" the dedup query to add `AND dismissed_at IS NULL` (a very natural-looking change), the dedup stops matching the dismissed row, a fresh un-dismissed row gets created, and **the dismissed item resurrects.** This is a latent **CRITICAL** regression waiting for a well-meaning refactor.

**Suggestion:** make the contract explicit instead of implicit. Either (a) have the dedup methods return *both* the resolved ID and an `is_dismissed` flag so the caller can't forget the second query, or (b) add a regression test that asserts "re-inserting a dismissed item's source email does not make it reappear" so the landmine is guarded. Low effort, removes a P0-class trap. (Also covers the related, already-fixed fuzzy-dedup-resurrection case — keep that test.)

**Minor / LOW:** dismiss can propagate across a render-time *cluster* (dismiss one → dismiss the bundle), and the dismiss route trusts the signed `also` list without re-checking the items are truly related. Clustering is conservative (theme-anchored multi-word only), so risk is low, but it's a footgun if clustering ever loosens.

---

## 3. Problem B — the Radar cutover silently drops LUP **filtering** (CRITICAL)

This is the big one.

- **LUP filtering exists only in `digest_sender.py`** (`_lup_filter_for_render`). It runs at render time on the legacy path.
- **The Radar path has zero LUP.** Grep of every `radar_*.py` for `lup | learned_pattern | should_hide | get_active_patterns | filtered_items` → **no matches.** `radar_preview.run_preview` pulls `get_radar_items_for_user(status='active')` and hands them straight to `radar_brief.build_brief`, which (correctly) does no semantic filtering.
- **Consequence at cutover:** every Active learned pattern simply stops being applied. Items a user trained DailyNest to hide reappear. No error, no log line — because the Radar never consults LUP.

**Where it should live:** *not* in `radar_brief` — the brief should stay a dumb projection. LUP is a *resolution/status* decision ("this user finds this kind of thing unimportant"), so it belongs in the **resolve step**: after resolving, evaluate each `active` radar item against `learned_patterns.should_hide_item(...)` and set a **new status `hidden(reason='learned_pattern')`** rather than hard-dropping it (a status keeps it recoverable + auditable, honoring the never-silently-drop bar). **Reuse** the existing `learned_patterns.should_hide_item` + `_lup_log_filtered_item` and the four math protections — do not reimplement them.

---

## 4. Problem C — Radar starves the learning loop (CRITICAL)

- `radar_brief.py:48` declares **"v1 is READ-ONLY: no Edit/Dismiss/Calendar affordances"** — its only link is "See email."
- There are **no dismiss/done/hidden routes for `radar_items`** by `item_id`. The status updater exists (`database.py:update_radar_item_status`, `10332`) but **nothing user-facing calls it**; radar items only get `dismissed` from non-user contexts (boilerplate auto-dismiss, critic, legacy sync — `radar_resolver.py:955/974/1744/1899`).
- Dismiss and +Calendar are *exactly* the interactions that emit `log_dismiss_signal` / `log_engagement_event`. So a read-only Radar email means **after cutover, LUP gets no new evidence** — patterns fossilize and slowly go stale — **and users can't dismiss at all.**

**Where it should live:** before Radar serves anyone, its rows need Dismiss and +Calendar affordances wired to the **same** `web_server.py` routes that already log the LUP signals (or new routes that replicate the two write-backs and also call `update_radar_item_status` by `item_id`). Reusing the existing routes makes the learning feed survive "for free." The entity-id dismiss is the part the Radar genuinely *improves* (dismiss-by-entity can't bury an unrelated item) — but only once the routes exist.

---

## 5. Problem D — legacy→Radar status sync is one-way and fragile (MEDIUM)

`radar_resolver.py:sync_status_from_legacy` (`1713–1751`) mirrors legacy dismiss/done/hidden onto radar items each run. Gaps:
- **One-way.** Dismiss on the live digest → syncs to radar. Dismiss on radar → no reverse path. At cutover, when the legacy digest stops running, the sync stops and radar status freezes.
- **Observation-link dependent.** It only fires for items with `obs_links`; items created via the old durable-store path (no observations) are skipped → their legacy-dismissed status never reaches the radar.
- **Race / conservative bias.** "Never hide on a guess" means a dismiss that lands before its observation exists leaves the radar item `active` → a previously-hidden item shows up.

**Net:** the sync is a shallow mirror, fine for shadow, **not** a cutover guarantee. Once Radar is the source of truth, dismiss must be written directly to `radar_items` (Problem C), not synced from a legacy table that's going away.

---

## 6. Cutover gate for the intelligence layer (the checklist)

Before Radar serves **any** customer (parallels the resolver deletion gate):

- [ ] **LUP filtering reimplemented in the resolve step**, setting `status='hidden'(reason='learned_pattern')`, reusing `learned_patterns.should_hide_item` + `_lup_log_filtered_item` + the four math protections.
- [ ] **Radar rows have Dismiss + Done + (+Calendar)** affordances, wired to routes that (a) call `update_radar_item_status` by `item_id` and (b) emit `log_dismiss_signal` / `log_engagement_event` so learning continues.
- [ ] **Parity check on the founder account:** same *hidden count* and same *dismissed count* in the Radar brief as in the live digest, for a few days. Any "was hidden, now visible" item is a blocker.
- [ ] **Learning-signal continuity:** dismiss a Radar item → confirm a row lands in `dismiss_signals` → confirm the next aggregator run sees it.
- [ ] **Don't depend on `sync_status_from_legacy` post-cutover** — dismiss writes go straight to `radar_items`.
- [ ] **Track A fragility fix shipped** (Problem A): explicit dedup-returns-dismissed contract or the regression test.

---

## 7. Smaller items
- **LUP.md doc drift:** the "What's deferred" table still lists "Cron run-id resumability" as deferred (`LUP.md:284`), but it shipped (`307ddc5`). Remove it so the doc stops claiming a shipped protection is missing.
- **Genuinely still deferred (backlog):** `activity_type_source` audit column; Active-state exposure hysteresis (instant demote below threshold can oscillate); 60-day re-promote cooldown after revoke; rate-limit + dedup on `/admin/notify`; "aggregator didn't run at all" heartbeat alert.
- **Run the three ADMIN_KEY runtime checks** (top of doc) to close the live-state gaps before sending this externally.

---

## Appendix — verified facts (how checked)

| Claim | Evidence |
|---|---|
| Dismiss keyed by signed `(user_id, item_id)`; auditable + reversible | routes `web_server.py:6476/6753`; `dismiss_signals` table; undismiss routes |
| "Never again" relies on caller re-checking `is_*_dismissed` after dedup | `main.py:2219/528`; dedup deliberately matches dismissed at `database.py:4836/5285/5308` |
| LUP math constants match LUP.md | `lup_aggregator.py:361–368`, half-life `42–56` |
| sender_domain firewall raises (not assert) | `learned_patterns.py:166–172`; short-circuit `lup_aggregator.py:418–422` |
| LUP filter logs every drop | `digest_sender.py:3848/3856`; called `3688/12869` |
| Kill switch before allowlist | `digest_sender.py:3824` |
| Radar path has zero LUP | grep all `radar_*.py` → no `lup/learned_pattern/should_hide/...` |
| Radar email read-only, no dismiss routes for radar items | `radar_brief.py:48`; `update_radar_item_status` `database.py:10332` has no user caller |
| Radar items dismissed only by non-user code | `radar_resolver.py:955/974/1744/1899` |
| Status sync one-way, obs-link dependent | `radar_resolver.py:1713–1751` |
| Learning signals fed only by legacy routes | `web_server.py:4892/6354/6476/6753/6843` |
| Aggregator clean nightly (48 users, 0 failed/stuck, p95 541ms) | `/admin/lup/status` 2026-06-14 |
| Taxonomy OK (4.3% / 3.4% other) | `/admin/lup/activity-type-distribution` 2026-06-14 |
| 0 active + 0 candidate patterns (1,097 observed) → filtering is a no-op today | `/admin/lup/status` 2026-06-14 |
