# School-change capture — September session addendum (founder ask 2026-07-11)

Founder: "schools change (Lucie's is), camps and summer programs may not be
known until right before summer. The September session needs to do something
about capturing any school changes."

Stale school data is a silent-drop machine: the scanner's school-token tier,
sender bindings, grade-attribution veto, and kid routing all key off
children.school / children.grade. A kid who switched schools quietly loses
coverage of the NEW school's mail (unknown sender, no binding) while the OLD
school's list mail keeps arriving and keeps being attributed. This addendum
gives the already-planned ~Aug 18 grade-advance batch a second job.

## 1. The grade-advance email doubles as the school confirm (build this)

When the admin-triggered grade-advance batch runs (~Aug 18), do not advance
silently. Send each household ONE branded email, per-kid rows:

    Jack — now 4th grade at Riverside School      [That's right]  [Update]
    Lucie — now 1st grade at PS 87                [That's right]  [Update]

- [That's right] = signed one-tap confirm (writes school_confirmed_at).
- [Update] = signed link to the kid edit page (the refresh's kid card page).
- No response = grades advance anyway (current plan), school left as-is but
  UNCONFIRMED — feeds §3's nudge.
- Copy voice: calm capable friend, no em-dashes, no exclamation points.

## 2. Detect the change we can already see (shadow first)

The inbox tells us when a school changed before the parent does. Signals,
all existing infrastructure:
- sender_kid_signals / sender_kid_bindings: a NEW school-ish domain
  accumulating signals for a kid whose registered school domain's mail is
  fading.
- Welcome-packet language in subject/body from an unknown .org/.edu sender
  ("Welcome to", "New Family", "class placement", "teacher assignment")
  naming a registered kid.
When both fire: surface a card in the digest footer + the new home:
"We're seeing mail from Dwight School for Lucie. Did her school change?"
[Yes, update it] [No]. SHADOW FIRST per house rules: log candidates for 2
weeks (kind='school_change_candidate' in digest_quality_events), review
precision with Alix, then turn the card on. Never auto-change
children.school — the parent confirms; a wrong school swap poisons routing.

## 3. The freshness loop (ties to the design refresh)

The refresh's kid cards (DESIGN_REFRESH_BRIEF.md Part 2 item 2) carry the
seasonal nudge: Aug 15-Sep 15 "New school year — still Riverside?", Apr 15-
May 31 "Summer plans set? Add a camp." One-tap [Yes] writes the freshness
timestamp; [Update] opens the kid page. The §1 email and §2 detector write
the same timestamp, so a confirmed kid never gets nagged.

## Sequencing
§1 must land before the Aug 18 batch (hard date). §2 shadow can start any
time (pure logging). §3 ships with the design refresh. Log every step in the
Production Log; the §1 send is founder-approved copy before it goes out.
