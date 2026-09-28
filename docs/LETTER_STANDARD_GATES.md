# Per-family switches that change what a letter says

Companion to `LETTER_STANDARD.md`, 2026-09-27. The standard says one set of
rules for every family. Below is every setting in the code that makes one
family's letter different from another's, with a call on each. Only the
first group is doing anything today; the rest either sit behind a switch
that is off, or only touch the old pre-one-brain letter nobody gets.

Live switch values can only be read on `/admin/flags`; this list is from
the code. Where it says "off", that is the code's default, not a reading.

## Changing letters right now

| Setting | What it does | Who | Call |
|---|---|---|---|
| Written preferences for three families (`PREFERENCE_SENTENCES`) | Adds family-specific instructions to the writer: staff names private, which camp label to use, keep Spencer | Alix, Frances Fontaine, Jordan Kafenbaum | **Make it fleet-wide as data.** Any family can have preferences; store them per family (from "Tell DailyNest") instead of hard-coded for three. Until then keep, since removing them makes those three letters worse. |

## Founder-only, behind a switch that is off

| Setting | What it does | Call |
|---|---|---|
| Sunday week view (`WEEK_VIEW_ALLOWLIST`) | Mon-Sun list on Sundays | **Delete.** The Sunday planning panel every family gets replaced it. |
| Adaptive "Coming up" (`ADAPTIVE_COMING_UP_ALLOWLIST`) | Wider look-ahead when quiet | **Delete.** The one-brain letter has its own 30/60/90-day rule for everyone. |
| Conflict heads-up (`conflict_heads_up.FOUNDER_ALLOWLIST`) | Asks the writer for time clashes | **Delete.** The one-brain letter never shows them, so it only changes the founder's prompt. |
| Jordan's 3K rule (`_JP_3K_HEDGE_EMAILS`) | Pins "3K" items to Julian | **Delete.** The one kid-tag rule every family gets decides this. |
| Ledger-built letters (`letter_ledger_live.FOUNDER_SCOPE`) | A different engine for the founder | **Delete.** The standard and its nightly number are how an engine proves itself now; reopen only if a new engine beats the number for the whole fleet. |
| "Fail closed" list (`one_brain_strict_for`) | Nothing: no code calls it | **Delete.** |

## Everyone by default, but one setting away from splitting families

`DAY_HIGHLIGHTS_ACCOUNTS`, `WEATHER_LINE_ACCOUNTS`, `SUNDAY_PLANNING_ACCOUNTS`,
`SCHOOL_CALENDAR_ACCOUNTS`, `ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS`,
`ONESHOT_CLAUDE_CHECK_ACCOUNTS`. Each can narrow a feature to named
addresses. **Delete all six narrowers** (keep each feature's own on/off
switch). If any is set in Render today, some families are getting a
different letter; `/admin/flags` shows it.

## Only reach the old letter (no family gets it)

`digest_worth.TEST_ALLOWLIST`, `PROMPT_VARIANT_ALLOWLIST`,
`EVENT_CLUSTER_ALLOWLIST`, `CAP_PRIORITY_ALLOWLIST`,
`DIGEST_LAYOUT_REFRESH_ALLOWLIST`, `ASSEMBLY_CONTRACT_ALLOWLIST`,
`EDITOR_FOUNDER_ALLOWLIST`, `COMPACT_SCHOOLWIDE_ALLOWLIST`,
`NEEDS_YOU_ALLOWLIST`, `DATE_PROVENANCE_ALLOWLIST`,
`HEALTHFORMS_UNSTICK_ALLOWLIST` (module unused), and the constants kept
after their features went to everyone (`LUP_DIGEST_ALLOWLIST`,
`GENERAL_SCHOOL_ALLOWLIST`, `SUBJECT_VOICE_COHORT`, `HERO_HORIZON_COHORT`,
`NEW_LAYOUT_ALLOWLIST`, `TODO_SURFACE_FOUNDER_ALLOWLIST`,
`MEMBERSHIP_ORG_ALLOWLIST`, and the rest named in the audit).
**Delete** in one cleanup change; none of them reaches a letter.

## Not the letter

Shadow copies, measurement consent, first-letter timing, recovery, dress
rehearsal, SMS, calendar connect, dashboard layout, billing. Out of scope.

## Patches the standard makes redundant (next change, after sign-off)

- `letter_grader.py` (the Aug 25 report card): replaced by
  `letter_standard.py`; the dress rehearsal moves over, then it goes.
- The nightly spot-check's own repeat and to-do-placement checks in
  `digest_qa_checks.py`: same rules, now graded on every letter.
- The old v2 evening filter and row hygiene: they never ran on the
  one-brain letter; the standard's date rules replace them there.
