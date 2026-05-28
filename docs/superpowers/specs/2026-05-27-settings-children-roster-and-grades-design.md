# Settings → Children: roster confirmation, inline grades, bulk-dismiss

**Date:** 2026-05-27
**Status:** Approved, ready for implementation plan
**Author:** Alix + Claude

## Background

In May 2026 we made the kid roster a near-requirement during onboarding (`templates/onboard/children.html`):

- New "I've added all my kids" checkbox, required before Continue.
- A de-emphasized "I'll add my kids later" skip link below.
- When the checkbox is submitted, `db.mark_roster_confirmed(user_id)` stamps `users.roster_confirmed_at`.
- That timestamp is then used downstream to (a) soften the Settings suggestions copy and (b) kill the digest's Kid Discovery banner (commit `02e6f9b`).

The corresponding Settings → Children page (`templates/settings_children.html`, route at `web_server.py:2956-2976`) was not updated to match. Three gaps result:

1. **No way to confirm the roster from Settings.** `mark_roster_confirmed` is only called from `onboard_children_continue` at `web_server.py:1817`. A user who took the "I'll add my kids later" skip path can never confirm their roster later, so they stay in the louder discovery state forever — the digest banner keeps appearing and the suggestions copy stays urgent.
2. **Grade-nudge card is a dead-end.** The "One quick add: your kids' grades" card at `settings_children.html:12-19` is pure prose with no call-to-action. The parent has to figure out they need to click Edit → scroll → grade dropdown → Save, per kid.
3. **No clean exit from the suggestions card.** If 3 names are surfaced and none are theirs, the only path is "Not my kid" on each row, individually. There's no one-tap "all of these are noise" button.

## Design

Three independent changes, all on `templates/settings_children.html` + supporting routes / DB methods.

### A — Roster confirmation control

Rendered directly under the page header, above the existing kids list. Three states:

- **0 kids:** hide the control entirely. The Add Child form below is the right call-to-action; "I've added all my kids" with zero kids reads as nonsense.
- **Has kids, not yet confirmed (`roster_confirmed_at IS NULL`):** coral-bordered card mirroring the onboarding visual at `templates/onboard/children.html:97-117`. Single checkbox + submit button. Submitting POSTs to `/settings/children/confirm-roster`, which calls `db.mark_roster_confirmed(user_id)` and redirects back with a flash confirmation.
- **Already confirmed:** subdued single-line status below the header — *"Roster confirmed [Month D, YYYY] · Mark incomplete"*. The "Mark incomplete" link POSTs to `/settings/children/unconfirm-roster`, which clears `users.roster_confirmed_at` and redirects back. This gives parents of new babies a self-serve path back into the louder discovery state.

### B — Inline grade pickers

Remove the "One quick add: your kids' grades" card entirely (`settings_children.html:12-19`). Replace it with an inline grade `<select>` rendered on each kid row where `child.grade is None`, placed below the existing keywords / activities lines on the row.

Behavior: parent picks a grade from the dropdown → form auto-submits via 1-line JS (`onchange="this.form.submit()"`) → page reloads with the grade saved and the inline picker removed (since `child.grade is not None` now). Server route: `POST /settings/children/<child_id>/set-grade` — single-field update only. Don't reuse the existing `update_child` route, which expects every field.

### C — Bulk-dismiss button in the suggestions card

Add a button row at the bottom of the suggestions card (`settings_children.html:21-59`), inside the existing card so it sits below the per-suggestion rows. Behavior varies by state:

- **Unconfirmed:** primary blue pill — *"None of these are mine — my roster's complete."* One POST atomically (a) stamps `roster_confirmed_at` and (b) bulk-dismisses every currently-pending discovered-kid suggestion for this user. This kills both the suggestions card and the digest discovery banner in a single tap.
- **Confirmed:** subdued secondary button — *"Ignore all."* Just bulk-dismisses; no re-stamp.

Server route: `POST /settings/children/dismiss-all-suggestions` — accepts optional form field `confirm_roster=1` to combine the two actions. Single endpoint handles both modes.

## Files touched

- `templates/settings_children.html` — rewrite the grade-nudge block (delete card, add inline pickers in kid rows); add roster-confirm block above the kids list; add bulk-dismiss button row to the suggestions card.
- `web_server.py` — add four routes:
  - `POST /settings/children/confirm-roster`
  - `POST /settings/children/unconfirm-roster`
  - `POST /settings/children/<child_id>/set-grade`
  - `POST /settings/children/dismiss-all-suggestions` (accepts `confirm_roster=1`)
  - Modify the `settings_children` GET route at `web_server.py:2956-2976` to pass through a formatted `roster_confirmed_date` string for the confirmed-state status line.
- `database.py` — add two methods:
  - `unmark_roster_confirmed(user_id)` — clears `roster_confirmed_at`.
  - `dismiss_all_discovered_kids(user_id)` — bulk UPDATE marking every `pending`-status row for this user as `dismissed`.
  - No new DB method for grade — the existing `update_child(child_id, grade=N)` at `database.py:2723` already supports a single-field grade update via `**kwargs`. The new grade route just calls that.

No schema migration needed. `users.roster_confirmed_at` already exists from the onboarding work (`database.py:443-456`).

## Out of scope

- Re-prompting for roster confirmation when a user adds a kid *after* having confirmed. Silent — adding a kid via the Add Child form doesn't touch `roster_confirmed_at`.
- Changing the existing `update_child` route or the per-row Edit panel.
- Touching the onboarding flow itself.
- Migrating existing users — `roster_confirmed_at` stays NULL for users who haven't confirmed; the new Settings UI will give them a path to confirm at their own pace.

## Testing notes

Manual QA flow (no automated tests for `settings_children` route currently exist, so this stays manual):

1. Brand-new user, 0 kids, unconfirmed → roster-confirm card hidden; Add Child form is the focal CTA.
2. User with 2 kids, unconfirmed → roster-confirm card visible above kids list, coral border; clicking the checkbox + submit stamps the timestamp and the page reloads showing the subdued confirmed status line.
3. User in confirmed state → "Mark incomplete" link clears the timestamp; coral roster-confirm card reappears.
4. User with a kid missing a grade → inline grade picker appears in that kid's row; selecting a grade auto-submits, page reloads, picker is gone.
5. Suggestions surfaced, unconfirmed → "None of these are mine" button stamps timestamp + clears the card.
6. Suggestions surfaced, confirmed → "Ignore all" button clears the card without changing confirmation state.

## Risks / things to watch

- **Race condition on auto-submit:** if a parent rapidly changes a grade dropdown twice, two POSTs land. Idempotent — both write the same column, last write wins. Acceptable.
- **`mark_roster_confirmed` already supports empty rosters** per the docstring at `database.py:2052-2069`, but we intentionally hide the control when `children` is empty in Settings (we'd rather they add a kid first). Edge case: if a parent removes their last kid after confirming, the confirmed-state status line stays visible — that's fine, they've still confirmed there are no kids to track.
- **Discovery banner in digests** is gated on `roster_confirmed_at` per commit `02e6f9b`. C's "None of these are mine" button reaches that banner indirectly by stamping the timestamp. Verify the banner actually disappears on the next digest after a Settings confirm.

## Settled decisions

1. Inline grade picker auto-submits on change — no per-row Save button.
2. "Mark incomplete" link stays in the confirmed-state status line so parents-of-newborns have a self-serve undo.
3. Single `/dismiss-all-suggestions` endpoint with a `confirm_roster=1` flag rather than two separate endpoints.
