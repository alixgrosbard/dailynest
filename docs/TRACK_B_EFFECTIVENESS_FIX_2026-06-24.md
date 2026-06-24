# Track B fix — make the camp-marketing guard actually catch the leak

**Date:** 2026-06-24
**Problem (verified):** the `CAMP_MARKETING_GUARD` is *safe* (registered/detected camps never yield; yields are recoverable) but **inert on the real leak**. Tested against the actual leaking strings, `_is_camp_marketing` returns **False**:
- `frontdesk@theartfarms.com` — "Week 1 Start, Theme: Time Machine" → not a marketing sender, no promo tokens
- `no-reply@mygym.com` — "Summer Camp: Space Explorers" → same

So flipping the flag yields nothing and the Art Farm / MyGym spam still leaks. The guard relies on `is_marketing_sender(sender) OR promo-subject`, and these vendors are on neither path. **The guard needs a positive signal for camp-shaped BROADCAST marketing.**

The hard constraint (the trap): whatever signal we add must NOT drop a real camp. The existing guard already protects this — it only yields **weak-trigger** (sender/logistics) includes, and a **registered/detected** camp is never yielded. So any new marketing signal inherits that protection: an enrolled family's camp fires via the strong trigger and is spared.

---

## Recommended fix — broadcast detector (durable, no list to grow)

The leaking items have a tell the real camps don't: the **same (title, date) goes to many families, for NONE of whom is that sender their enrolled/detected camp.** A real camp's first-day email also goes to many families — but those are the camp's *enrolled* families, so for a meaningful share of them the sender IS a detected/registered camp.

**Signal:** a camp-shaped, weak-trigger email is *broadcast marketing* if `(normalized_title, date)` appears for **≥ K distinct users** (K≈5) **AND** for ~none of them is the sender their detected/registered camp.

- Catches Art Farm, MyGym, **and** platform-sent promo (NYC Elite via `iclasspro.com`) and future vendors — no vendor list to maintain (avoids the conditional-venue treadmill the codebase hit with `_VENUE_DOMAINS`).
- Implementation: a small nightly aggregation (mirror the `learned_marketing` / `sender_bindings` cron pattern) that writes broadcast `(sender, title-stem)` signatures to a table; `_is_camp_marketing` consults it. Or compute it in the marketing-learn job already running.
- Recoverable (yields to the hidden footer), and the registered/detected protection still spares any family that actually enrolls.

This is the principled interim. The **durable** fix remains the judge's relevance gate (it decides "is this my kid's camp or a solicitation" semantically, per-item, no signatures) — the broadcast detector is the stopgap until the judge consumer ships.

## If you need something tonight — curated vendor stopgap (explicitly temporary)

Add a small, **confirmed-repeat-offender** set, consulted only on the weak-trigger/never-enrolled path:
```python
# STOPGAP (2026-06-24): known camp-MARKETING vendors whose broadcast promo leaks
# via Tier 1.5. Consulted ONLY when the include is weak-trigger (sender/logistics)
# and the camp is NOT this family's registered/detected camp — so an enrolled
# family is spared by the existing 'registered'/'detected' never-yield rule, and
# a yield is recoverable (hidden footer). Do NOT grow this; the durable fix is the
# broadcast detector + the judge. Platform domains (e.g. iclasspro.com) are
# DELIBERATELY excluded — they host real programs too.
_CAMP_MARKETING_VENDOR_DOMAINS = frozenset({
    "theartfarms.com", "mygym.com", "thelittlegym.com", "mmanewyorkcity.com",
})
```
Wire into `_is_camp_marketing`: also return True if the sender's registrable domain is in the set. **Caveats to state in the code + to the founder:**
1. **Cold-start:** a family genuinely enrolled in one of these but who hasn't registered/detected it yet would have their *real* first-day email recoverably-hidden until detection catches up. Recoverable, but real.
2. **Platform senders excluded:** NYC Elite (`iclasspro.com`) is NOT caught by this list — only the broadcast detector catches platform-sent promo.
3. Strictly temporary — every domain added is debt; prefer the broadcast detector.

---

## Tests (must cover the ACTUAL leaking strings — the current test doesn't)
The team's `test_camp_marketing_guard.py` uses a promo-worded Art Farm subject, so it passes without exercising the clean-titled leak. Add:
```python
# FIRES on the real broadcast leak (clean titles, non-promo subjects)
assert _is_camp_marketing("frontdesk@theartfarms.com", "Week 1 Start, Theme: Time Machine", "") is True
assert _is_camp_marketing("no-reply@mygym.com", "Summer Camp: Space Explorers", "") is True
# SPARES real operational camp mail (the trap)
assert _is_camp_marketing("heatherglassman@gmail.com", "Camp Walden - Attention White Plains, NY Bus Families!", "Bus drop-off begins Monday, Week 1") is False
assert _is_camp_marketing("info@thegreenschool.org", "Camp Welcome Letter and Forms - register by 6/1", "riding waiver, medical form") is False
# An ENROLLED family's Art Farm mail is NEVER yielded (fires via 'registered'/'detected', not the weak path) — assert at the guard level, not _is_camp_marketing
```

## Before flipping `CAMP_MARKETING_GUARD`
1. Confirm the chosen signal (broadcast or vendor-list) makes `_is_camp_marketing` return True for the real Art Farm/MyGym strings — re-run the before/after on Heather + Allison and confirm the "Week N Theme" rows move to the hidden footer.
2. Confirm Neha's Walden + Allison's Green School/HCD rows are untouched.
3. Confirm a registered/detected Art Farm family (if any exists) keeps their real Art Farm mail — query for any user with Art Farm registered/detected and verify their digest is unchanged.
