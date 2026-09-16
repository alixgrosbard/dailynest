# September Readiness Plan

> **Historical plan.** Its Postgres tasks were retired on September 15, 2026.
> Use the Notion Codebase Cleanup project for current work.

Written 2026-07-18 by the advisor hub at Alix's direction: "build a plan to
make sure we're set up for success when school emails start rolling in. that
is the moment to spare NO cost in perfecting our product."

## Why September is the moment

The first two weeks of September are the highest-volume, highest-stakes
window of the year. Every one of our ~50 families gets, in a burst: phase-in
and orientation schedules, supply lists, forms and permission slips, new
teacher assignments, class lists, after-school signups, picture day, PTA
onboarding — from schools some kids have never attended before, for grades
every kid didn't have last week. This is exactly the email class that
produced this week's two incidents (Ramapo master schedule never parsed;
Lucie's pre-K phase-in hidden under her brother). What we miss in September
we miss for fifty families simultaneously, in their first impression of the
school year. What we get right compounds all year.

Working backward from Sep 2 (Tuesday after Labor Day): all fixes shipped and
soaked by Aug 25; grade advance fired Aug 18; external reviews digested by
Aug 8; simulation findings fixed by Aug 1. The heavy work happens NOW,
July 18–31, while volume is low.

## Track 1 — Full-pipeline audit (agent team, this weekend)

Walk one school email through every stage and enumerate, at each stage, what
can silently drop or mangle it: Gmail query → smart_scanner tiers →
claude_parser extraction → post-extraction validators (school routing,
grade guard, marketing filters, date sanity, judge) → dedup/persistence →
digest render → send. The Lucie incident was two safety systems composing
into a silent drop; the deliverable is a written filter-composition map:
every (filter × filter) pair that can interact, each marked safe / rescued /
hides-with-footer / SILENT, with every SILENT cell either fixed or
test-pinned. Also inventory every hide-reason and confirm each one surfaces
somewhere a parent can see (footer, Hidden page).

## Track 2 — External consultant reviews (Kimi pattern, launch this weekend)

Three independent outside-model reviews, run like the Kimi code-health
review that Alix rated highly. Each gets a curated brief + the relevant
source, and must return ranked findings with reproduction cases:

- **Parser/extraction review**: claude_parser.py prompt + rules 2a–2j +
  validators. Question: what school-email shapes will September bring that
  these rules mishandle? (Multi-kid class lists, PDF-only schedules,
  portal-link-only emails, table layouts.)
- **Attribution stack review**: school routing, sender bindings,
  grade guard + sibling rescue, blank attribution. Question: with every
  kid's grade changing and new schools appearing, where does attribution
  break first?
- **Filter/safety stack review**: every suppress/hide path (marketing
  tiers, judge, LUP, membership-org, grade guard). Question: which
  legitimate September email classes match a suppression pattern?
  (Room-parent Mailchimp blasts, PTA fundraisers that ARE actionable,
  school-photo vendors.)

Findings triaged by the hub, fixed by builders, each fix red-team-verified.

## Track 3 — September simulation (the highest-value item)

Replay last September's real school emails (founder + consenting friendlies,
via the existing forget-emails + rescan machinery, or offline through the
parser in dry-run) through TODAY'S pipeline, and grade the output against
what a perfect digest would have said. Every miss becomes a defect class
with a test. This converts "we think we're ready" into a measured hit-rate.
Target: >95 percent of dated school events extracted, dated correctly,
attributed correctly, visible. Run once in July, fix, re-run in August.

## Track 4 — Grade + school data correctness (DONE except firing)

Shipped 2026-07-18 (9dc6fcf, c103cfa): sibling-grade rescue ends the
wrong-kid hide class; the fleet was repaired (18 items, 4 families); the
Aug-18 grade-advance batch now chases the ~9 unknown-grade kids and missing
schools in its announce email. Remaining: Alix fires the batch ~Aug 18
(dry-run review, then execute + send). Follow-up during August: watch
replies and Settings edits, chase non-responders once.

## Track 5 — Infrastructure that must not buckle (mostly other sessions)

- **Postgres cutover** (dedicated session): complete BEFORE late August or
  freeze until October. A mid-September cutover is forbidden.
- **Second worker / job isolation**: single gunicorn worker means one slow
  request blocks all; revisit worker count when Postgres lands (SQLite was
  the constraint).
- **Backups armed** (waiting on R2 setup, founder queue) + one restore
  drill before Sep 1.
- **Deploy discipline**: docs/DEPLOY_PROTOCOL.md. From Aug 25 to Sep 15,
  main is in soak: emergency fixes only.
- **CI stays green**: zero new failing names; quarantine ledger only
  shrinks.

## Calendar

- Jul 19–20 (this weekend): Tracks 1 + 2 launch; Track 3 harness built.
- Jul 21–31: fix waves from Tracks 1–3; Postgres migration continues.
- Aug 1: Track 3 re-run; hit-rate reported to Alix.
- Aug 8: external-review findings all triaged, fixes shipped or declined
  with reasons.
- Aug 18: Alix fires grade advance (dry → review → execute + send).
- Aug 25: soak begins; only emergency pushes.
- Sep 2–15: watch window — morning report daily, hub on point for same-day
  fixes under the emergency exception.

## Cost stance

Per Alix: spare no cost on quality for this window. Multi-agent reviews,
external model consultations, and full-fleet simulations are all approved
spend. The constraint is care, not tokens.
