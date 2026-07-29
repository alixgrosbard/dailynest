# B5 — honest-copy before/after table (awaiting founder approval)

Prepared 2026-07-29 by the copy-prep review. NOTHING here is committed;
ship only after founder approval. Key render-reality finding: the three
daily closers are LATENT (the daily closer slot was retired 2026-05-09;
_v2_compose_daily_headline digest_sender.py:15905 always returns an empty
closer) — but the OLDER fallback set (CLOSERS_MORNING/EVENING,
digest_sender.py:1299/:1319) DOES render on v1 error-fallback days and is
worse. Recommendation: retire the fallback set to match v2 (no closer),
fix the latent strings anyway, and broaden the grep gate.

SECTION A — daily closers (latent, digest_sender.py:324-337)
325 "We've got you covered." -> "Here's your day."
333 "Nothing falling through." -> "Forward anything we should add."
334 "All accounted for." -> "That's what we found today."

SECTION B — fallback closers (LIVE on error days, :1299-1345)
Recommended: retire CLOSERS_MORNING/EVENING entirely (v1 fallback renders
no closer, matching v2). Itemized replacements exist in the session log if
the founder prefers keeping the set.

SECTION C — drip learning claims (TWO identical copies each)
drip_emails.py:622 AND :753 "DailyNest gets smarter every time you tap
it." -> "Tap to fix it."
drip_emails.py:628 AND :759 "DailyNest learns what to keep out of your
digest next time." -> "Tap it to clear it from your digest."

SECTION D — landing page
landing.html:1185 "One plan. Nothing missed." -> "One plan. One daily
briefing."
landing.html:1183 (v3) "One membership. Everything covered." -> "One
membership. Everything in one place."
landing.html:1217 "Nothing slips: permission slips, camp deadlines..." ->
"The stuff that's easy to miss: permission slips, camp deadlines..."
landing.html:706 "DailyNest learns who's worth watching from day one" ->
"DailyNest flags the new senders from day one"
landing.html:570 (optional) "reads it all" -> "reads across them"

SECTION E — FAQ + for_parents
faq.html:31 AND :82 "...to make sure nothing slips through." -> "...so we
catch the ones you care about most."
for_parents.html:10 AND :14 "Nothing slips through." -> "...so the
important stuff isn't buried."

OPTIONAL (low urgency): for_parents.html:5 "everything about your kids"
-> "on your kids' week"; settings_priorities.html:126 "never miss" ->
"always surface".

GUARD GATE: broaden banned pattern to include: everything covered |
reads (it|them) all | \blearns\b | never miss | nothing slipped |
zero loose ends — verified none of the replacements trip it.
