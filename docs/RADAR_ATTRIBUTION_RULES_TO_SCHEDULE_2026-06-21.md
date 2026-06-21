# Radar — Universal attribution rules to schedule (2026-06-21)

Founder directive: these are **whole classes**, not per-instance patches. Each is
a GENERAL rule keyed on **structure or semantics**, never a hardcoded
camp/school/title. Each degrades safely (does the harmless thing when unsure)
and needs a **generalization test on a non-camp example** before it ships.
Resolver-level. May run alongside or after A1. Tracked here so they're built as
universal rules, not patched per-instance.

## Rule #3 — Parent-level items lose the kid pill (completes Invariant #7)

**Problem (real data):** "Committee Co-Chair Orientation", "Grade Chair / Class
Parent Orientation", "P+T Volunteer Fair" are tagged to a kid (Jack), but they
are the PARENT's role, not the child's.

**Universal rule:** detect parent/governance/volunteer-role events — committee,
co-chair, class parent, PTA / P+T, booster, fundraising, volunteer fair, parent
orientation, room parent, etc. — by the **parent-role semantics**, and render
them with **no kid pill** (the title carries it).

**Key on:** parent-role semantics (the email is addressed to the parent acting in
a school/org role), NOT specific title strings. Must work for any school's
PTA / booster / room-parent structure.

**Safe fallback:** if genuinely unsure whether it's parent-level or kid-level →
**no pill** (title carries it) rather than a wrong kid. Wrong-kid is the harm to
avoid; no-pill is the safe degrade.

**Generalization test (non-camp):** a sports **booster club** volunteer night and
a **PTA** fundraiser must both render with no kid pill.

## Rule #4 — Relevance gate for non-kid leaks

**Problem (real data):** "Apple product ready for pickup — Repair #R696497332"
appeared in On Your Plate. It's a personal repair, nothing to do with the kids.

**Universal rule:** an item with **no connection to a kid, school, program, or
kid-relevant org** is personal/commercial noise that leaked in → drop it
**recoverably** (footer, one-tap restore), never silently.

**Key on:** "does this have a kid / school / program connection?" — NOT a sender
denylist. So it catches a parent's dentist, an Amazon delivery, an Apple repair,
anything, without enumerating senders.

**Safe fallback:** if relevance is **ambiguous, KEEP it** (recoverable-drop only
when there is clearly no kid/school/program tie). Under-dropping is harmless;
dropping a real kid item is not.

**Generalization test (non-camp):** a parent's **dentist appointment** and an
**Amazon delivery** both recoverable-drop; a school nurse email stays.

---

Built and proven separately (this same session): #1 multi-kid merge, #2
recurring-series compression. See the Production Log.
