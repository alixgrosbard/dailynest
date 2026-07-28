# Session handoff, July 28, 2026 (paid-acquisition funnel + copy truth)

Paste this whole file as the opening prompt for the next session. It is written
to be read cold, with no access to the prior transcript.

## The goal, and the clock

**The product goal: build the most accurate parenting tool on the market, and
have it accurate before the school email starts arriving.**

Accuracy is not a feature of DailyNest, it is the entire product. A parent hands
over her inbox because she is trusting us to be right about her kid. One wrong
date, one item tagged to the wrong child, one permission slip we silently
dropped, and she is back to reading every email herself, except now she is also
paying us. A digest that is 90 percent right is not 90 percent of a product. It
is a product she cannot rely on, which is worth close to nothing. Wrong is worse
than missing, and missing is worse than noisy.

**The clock is real and it is short.** These are the actual start dates in our
paid geos, taken from `_school_year_underway()` in `web_server.py:1849`, not
from the calendar:

- Atlanta: August 3
- Dallas and Nashville: August 11
- Los Angeles: August 12
- Northeast: around September 3

Today is July 28. Atlanta is six days out. The volume of real school email
begins in under a week, and it ramps through August. Everything that is wrong in
the extraction pipeline right now will be wrong at scale, on real parents, in
the middle of a paid acquisition push, starting in six days.

**What that means for how you prioritize.** This session was funnel and copy work,
signup, pricing, and removing claims the product could not back up. That work was
necessary because ads are already spending, but it is not the mission. The
mission is accuracy: the scanner deciding correctly what is kid-related, the
parser extracting the right date and the right child, the digest showing the
right thing to the right parent. If you find yourself choosing between polishing
a surface and fixing an extraction defect, fix the extraction defect. Read
`docs/CONVERGENCE_PLAN.md` before any pipeline work, and lead status reports with
the weekly accuracy number rather than a list of things you fixed.

## The standard: triple check everything

Alix asked for this explicitly and it is the direct lesson of this session. Do
not report anything as true, working, live, or fixed on the strength of one
observation.

For anything you are about to tell her, verify it three independent ways where
three exist. A change is not shipped because you committed it, it is shipped
because the running site serves it. A claim in copy is not true because it sounds
plausible, it is true because you traced it to the code path that produces the
behavior. A fix is not working because the test passes, because the test may be
asserting the wrong thing, which is exactly what happened here: four test files
were pinning false strings in place and the suite stayed green for weeks.

The three checks that caught real problems today were reading the code path,
grepping the HTML the production server actually returned, and running the
classifier on the literal input string before putting it in a mockup. Each one
caught something the other two would have missed.

When you cannot verify something, say so in those words. "I have not confirmed
this" is always acceptable. Stating something as fact and being wrong is not,
and it happened twice today. Both are documented below so they are not repeated.

## Who you are working for and how she works

Alix, founder of DailyNest, non-technical on paid media and deliberately so. She
has a full-time job and two kids. She gives broad goals and iterates. She does
not want detailed specs up front, she wants you to start building and then
redirect you. When she says "fix it" or "that's wrong," just fix it and do not
explain what went wrong unless she asks.

Two rules she has enforced repeatedly and will enforce again. Instructions to
her must be plain numbered steps with click paths, a time cost, and a one-line
why. And no em dashes anywhere in any output, ever. Use commas, periods, or
parentheses. This applies to code comments, commit messages, customer copy, and
chat replies alike.

Her verification standard is the load-bearing one: never say "done" without
proof. For a deployed app that means confirming the public URL serves the change,
not that the commit exists. This session broke that rule once and it cost trust.
See "Two things I got wrong" below.

## The single most important lesson from this session

**Do not trust that a commit is live. Check the running site.**

`https://dailynest.io/health` returns the deployed commit SHA:

```
curl -s https://dailynest.io/health
{"commit":"65b09b5602a0","database":"ok","status":"ok"}
```

Compare it to `git rev-parse origin/main`. They are frequently different. Render
processes deploys sequentially and several other Claude sessions are pushing to
this repo concurrently, so a push can sit unbuilt for ten to twenty minutes
behind someone else's. Today a commit from yesterday had never deployed at all
and I told Alix it was live. It was not.

Poll pattern that works:

```
want=$(git rev-parse --short=7 origin/main)
for i in $(seq 1 16); do
  c=$(curl -s --max-time 25 https://dailynest.io/health \
      | python3 -c "import sys,json;print(json.load(sys.stdin).get('commit','')[:7])")
  echo "$(date -u +%H:%M:%S)UTC deployed=$c"; [ "$c" = "$want" ] && break; sleep 40
done
```

Expect intermittent 502s and empty responses during the restart. That is normal
and resolves in two to six minutes.

## Deploy state as of this handoff

Deployed and verified live: `65b09b5`. My last functional commit was `4aeaf60`
and it is included. All work described below is on `main` and confirmed serving
on the production site by grepping the actual returned HTML, not inferred.

The working branch in the local checkout is `overnight/judge-shipready`, whose
local tip has since been advanced by other sessions. This is a SHARED checkout.
Never run `git stash`, `git reset`, or a tree-wide `git checkout --` here. That
rule exists because a stash-stack shift once wiped another session's uncommitted
work. Save state with local commits only.

Before any push, check ET time. Any push deploys and restarts the worker, so it
is never "just docs." Digests fire on per-user schedules with a 7 AM ET cluster.

## What shipped today

**`13e9fa3`, the monthly versus annual choice, the highest-value fix.**
Every visitor arriving from the live Meta ads was being committed to the $240
individual annual plan with no opportunity to choose monthly. The ads point at
`/` with no plan parameter. The hero CTA and the nav "Get Started" button were
hardcoded to `auth_login` and ignored the pricing toggle entirely, because the
toggle JS only ever rewrote the pricing-card button far down the page. With no
plan in session, `billing._resolve_price_id(None, None)` falls through every
branch and returns `STRIPE_PRICE_ID`, the annual price. Nothing between the
homepage and Stripe displayed a price or asked a question.

The fix puts the cadence selector on `templates/onboard/schedule.html`, the last
screen before checkout and the only place cold ad traffic could ever see the
decision. It reads the cadence from the FORM POST rather than the Flask session,
which also closes a second bug: Safari ITP evicting the session between the
landing page and checkout would silently rebill a monthly chooser as annual. A
third bug was found while testing the fix itself: a stale `signup_plan='monthly'`
from the landing toggle would override a later switch to annual, so the code now
clears it. `tests/test_signup_cadence.py` has 15 tests covering all nine cadence
paths, session loss, stale-session override, and tampered form input.

**`bb4c19b` and `1eaf031`, capability claims the code does not deliver.**
The dashboard and the landing page both claimed SMS could answer questions, for
example "What time is Jack's soccer practice this weekend?" and "it answers from
your family's own plan." The actual behavior is `sms_inbound.REPLY_QUESTION`,
which reads "I can't answer questions quite yet, that's coming soon." Both are
removed. Also removed: "Tap 'Who's got it?' next to any event," which instructed
a control that renders in no live surface, replaced with the real co-parent
capabilities. Also fixed: `texting_signup.html` advertised "Picture day" as a
night-before text trigger, and picture day matches nothing in
`sms_moments._GEAR_PATTERNS`, so that promised text would simply never send. It
now says "Spirit day," which does fire.

**`4aeaf60`, the homepage texting mock.**
"Snap the flyer" was lifted from a competitor and three tests already asserted
it should be gone everywhere while it sat live on the homepage. At Alix's
direction it is now labeled "Text on the go" and shows a typed message,
"Remind me that Ethan's library books are due Friday," replying "Got it. Added:
Ethan's library books due Friday." Both halves were verified against real code
before being written: `sms_inbound._looks_like_question()` returns False for that
sentence so it routes to capture rather than the refusal, and the reply matches
`sms_inbound.REPLY_ADDED`, which is `"Got it. Added: {title}."`

Test count is 6,904 passing, 490 skipped, 0 failing.

## Two things I got wrong, stated plainly

Repeat neither.

First, I told Alix the SMS copy fix was live when it had never deployed. I had
confirmed the push, not the running site. This is exactly what her verification
standard exists to prevent.

Second, and worse because it was alarmist, I told her the false SMS claim was
being read by "every person clicking your ads." I had not checked which page
variant production actually serves. It serves the R2 homepage layout, on by
default since 2026-07-19 via `_homepage_r2_active()`, and that layout drops the
card containing the false claim. The fix was still correct, because the claim
returns the moment anyone flips the `HOMEPAGE_R2` kill switch, but the urgency I
asserted was invented. When you catch yourself about to describe something as
live and urgent, go read the served HTML first.

## Landmines and non-obvious facts discovered today

**Tests were pinning the lies in place.** `test_landing.py`, `test_home_v4.py`,
`test_preview_page.py`, and `test_back_to_school_landing.py` all asserted that
false or stale strings were PRESENT. That is why the suite stayed green while
the homepage advertised a capability the product refuses. When you remove a false
claim, expect a test to fail, and invert it rather than deleting it.
`tests/test_no_false_capability_claims.py` now asserts ABSENCE and binds the
homepage mock to the real classifier and reply template, so drift fails loudly.

**The live digest row renders exactly three controls: `+ Calendar`, `Hide`, and
`See email`.** Verified inside the `_is_new_variant()` branch of both
`_v2_render_action_row` (digest_sender.py ~10614) and `_v2_render_event_row`
(~11723). `Edit` and `Who's got it?` are computed in the code and then never
emitted. `Dismiss` was renamed to `Hide`. Any copy that teaches Edit or the
assignment picker is describing a product that does not exist.

**`CLAUDE.md` is stale about the dashboard.** It says `dashboard_v3.html` is live
for all users. It is not. The only dashboard template rendered anywhere in
`web_server.py` is `home_v4.html` (line ~3634). `dashboard_v3.html` and
`dashboard.html` are dead files. This matters because the assignment picker only
exists in `dashboard_v3.html`, which is why "Who's got it?" is unreachable.

**Forward-in has NOT shipped.** `forward_in.py` is dark behind
`FORWARD_IN_ENABLED`, default off. A subagent asserted it had shipped and was
wrong. Any "coming soon" label on forward-in is accurate and should stay.

**Subagents are useful but must be verified.** Two audit agents this session
produced genuinely valuable findings and also at least one confident falsehood
each. Treat their output as leads, not conclusions. Every claim in this document
was re-derived directly from code or from the live site.

## Ship-blockers before the first bell, found by querying the log, not by memory

These came out of the Notion Production Log, not out of anyone's head. Alix
should not be the index of open work. Query the log at the start of every
session: `Needs verification = YES` or `Status = Verifying` or `Status =
Insight` against data source `1d889967-162c-40b5-9aec-e5140265dda3`. Insight
rows are the dangerous ones, because they record a known problem with no fix
attached.

**A. The fall-check email cannot send itself, and school starts in six days.**
`/admin/fall-check-email` in `web_server.py:20418` is admin-trigger-only.
Verified: `grep fall_check scheduler.py drip_scheduler.py render.yaml cron_*.py`
returns nothing. Nothing fires it. It is the email that asks each parent to
confirm their kid's grade and school for the fall, and its own docstring says
the founder fires it BEFORE the Aug-18 grade-advance batch. If nobody clicks it,
every family's grades go stale and the grade-mismatch filter starts hiding real
items from real kids in September. This is the single highest-value unclicked
button in the product. It mutates nothing, so it is safe to fire.

**B. The reconnect email is built, branded, and switched off, so token death is
silent churn.** `reauth_rescue_enabled()` in `email_service.py:619` reads
`REAUTH_RESCUE_ENABLED` and defaults to OFF. The pause and resume logic is
unconditional and correct, only the notification is gated. So when a customer's
Google token dies, their digests stop and they are told nothing. They conclude
the product broke and leave. The email exists. It is one Render env var.

**C. The accuracy number exists and it is bad.** The 2026-07-28 log entry "Meg
September baseline" records **56 percent recall, 37 percent precision**, with
catch-all labels dominating. Against the stated goal of the most accurate
parenting tool on the market, that is the real starting line. Any session that
reports progress without moving this number is reporting motion, not progress.

**D. We cannot currently trust our own date measurements.** The log entry "Dates
with no provenance" records that `date_authority` is NULL on nearly every item,
so a `WRONG_DATE = 0` result is not evidence of correctness, it is evidence of
absent instrumentation. Fix the measurement before trusting any date accuracy
claim.

**E. The meta-pattern, logged 2026-07-28: "the right fixes are built, tested,
and left switched off."** There are roughly 110 dark flags in this codebase and
only about two are flip-ready. Building another dark fix is usually not
progress. Before writing new code, check whether the fix already exists behind
a flag and what is actually blocking the flip.

**F. Founder-action items that have been sitting.** Three likely orphaned Stripe
subscriptions found 2026-07-17, Deepshikha-class, predating the fix, still
flagged as needing founder action. And the Google OAuth verification check.
Neither can be done by a session.

## Open items, in priority order

**1. The drip email rewrite. Waiting on Alix's decision, not on work.**
The full recommendation with replacement copy is already written at
`docs/handoffs/EMAIL_FLOW_REWRITE_2026-07-28.md`. The problem: drip 8, the
day-two "How to use your digest" email, teaches four buttons and three of them
are wrong. It teaches Edit and "Who's got it?", which do not exist, and calls the
third "Dismiss" when the live button says "Hide." It never mentions "See email,"
which does exist. The co-parent drip is worse, because its entire premise is
per-item assignment, so the whole email sells a feature we do not have. The
recommended replacement sells what we actually have: add them as a recipient, or
connect both inboxes so it stops mattering which parent the school emailed.
Do not ship this silently. Drip copy is editorial and mirrors to the `Email
drips` Notion database, data source `4cb17bc4-08a7-4195-9422-66e2db625b30`. Ask
her whether she wants it written into `drip_emails.py` directly or into Notion
for her to edit first.

**2. Notion Production Log entries for today. Owed and not yet written.**
Protocol in `CLAUDE.md` requires an entry per shipped change, created with
`notion-create-pages` against data source `1d889967-162c-40b5-9aec-e5140265dda3`.
Today needs at least three: the cadence fix (`13e9fa3`), the copy truth pass
(`bb4c19b` plus `1eaf031`), and the homepage mock (`4aeaf60`). Type is
`Fix shipped`, Status `Shipped`, and titles must lead with the customer problem
because she browses these in a table view. She has asked twice before why this
was not happening. Do it early, not at end of session.

**3. Alix's truncated sentence. Ask her.**
In an earlier message she wrote "There is also often" and the message cut off
mid-sentence. It was part of a list of errors she found walking the signup flow.
I asked twice and never got an answer. Ask once more, directly, because it is a
defect she saw with her own eyes and we still do not know what it was.

**4. Google OAuth verification. Only she can do it.**
Confirm the consent screen shows "In production" rather than "Testing," then walk
the signup in incognito on a phone. An unverified-app warning at sign-in would
waste everything the ads are buying. This has been open for several days.

**5. Photo capture is no longer shown anywhere on the homepage.**
Replacing the flyer mock removed the only place it appeared. Texting a flyer
photo is real, in beta, and a good demo. If she wants it back, add a third mock
alongside the existing two rather than replacing either.

**6. The "Who's got it?" section headline and mockup still reference the dead
control** on the non-R2 landing variant. I fixed the instruction sentence but
left the headline and the visual mock, because rewriting a whole marketing
section is her call. Either re-expose the picker somewhere real or rewrite the
section.

**7. Lower priority: the "Apple" false positive** in scan-preview classification,
still unfixed and known since earlier in the week.

## Live campaign context you need

Meta ads are live and spending, Instagram placement, targeting Southern metros by
zip code. Zip keys like `US:30004` are deterministic. City keys require lookup and
silently mis-resolve, which already happened once when a city key resolved Atlanta
to Los Angeles and was caught only by reading the targeting back from Meta after
writing it. Always read back after write. Creatives are immutable, so an edit
means a new creative and a new ad, and activating a parent entity does not
activate its children.

## Standing conventions worth restating

Migrations live inline in `database.py:_init_db()` using `CREATE TABLE IF NOT
EXISTS` plus try/except column adds. Admin routes gate on
`request.args.get('key') == os.environ.get('ADMIN_KEY','')` and fail closed. Do
not reformat unrelated code in `web_server.py`, which is roughly 22,000 flat,
grep-able lines and should stay that way. There is no staging environment, so
test locally first. The convergence plan at `docs/CONVERGENCE_PLAN.md` governs
pipeline priorities and its rule moratorium is in force: no new scanner tier,
filter, or guard without deleting one first.

## First five minutes of the next session

Read `docs/CONVERGENCE_PLAN.md` and this file, in that order. Run `curl -s
https://dailynest.io/health` and compare it to `git rev-parse --short
origin/main` so you know what is actually deployed before you claim anything.
Run the suite with `python3 -m pytest tests/ -q`, which takes about three
minutes and should report 6,904 passing.

Then query the Notion Production Log for every row where `Needs verification`
is YES or `Status` is `Verifying` or `Insight`, against data source
`1d889967-162c-40b5-9aec-e5140265dda3`. Do this EVERY session. The
ship-blockers section above was built that way and it surfaced four things
no one was tracking. Never make Alix remember open items for you.

Then clear what is cheap and owed: the three Notion Production Log entries
for today, and the two questions for Alix (the drip rewrite decision and her
truncated sentence).

Then get onto the mission. The open items listed above are surface work and
housekeeping. None of them make the product more accurate, and accuracy against
real school email in six days is what actually decides whether this works. The
highest-value thing a fresh session can do is measure where extraction is wrong
today, on real inboxes, and fix the largest class of error rather than the
loudest anecdote. Ask Alix what the current weekly accuracy number is and where
she is seeing it break. If nobody is measuring it, that is the first thing to
build, because you cannot improve what you are not counting, and there are six
days before the volume arrives.
