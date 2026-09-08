# Letter ledger: what happened on 2026-09-02, and where it stands

Written for Alix and for the next session. Plain words. Times in ET.

## The goal

One daily letter that does what "connect my Gmail to Claude and ask it to
find the important kid stuff" would do: every important kid item, nothing
junk, and the same item does not change or vanish from one morning to the
next. Accurate and beautiful. That is the whole objective. Everything below
is an attempt at the third part (memory) that kept tripping over the first
two (admission).

## What the original Ledger was

The problem it was built for was measured first (W1, late August): across
six families, 27% of the rows in one morning's letter were gone the next
morning with nobody tapping anything. Alix's own account: 4 of 16 rows gone
overnight, and 5 rows came back under a different child's name.

The idea (W2 + W3, Aug 27-28): give each family one permanent list of
facts. Day one, the normal Digest 2.0 writer reads the inbox once and opens
the list. Every day after, the writer sees only the mail it has not read
plus the standing list, and answers "what changed" with small edits (add,
update, complete, remove), each one quoting the email it came from. Code
checks the quote is really in that email. Nothing on the list is rewritten
unless an edit proves it. The engine never merges two rows (Betty's three
identically named health forms, Alix's four Pre-K days). It renders to disk,
emails nobody, and every night compares its letter to the letter that
actually shipped. The go/no-go was written down: rows saved vs mistakes
frozen; 7 to 1 ships.

W4 (PR #294, merged as dark code the night of Sep 1) put a live path on top:
build the letter hours before the family's slot, freeze the bytes, mail
exactly those bytes; parent Hide/Undo on stable row ids; kid Google Calendar
notices and the published school calendar as sources; corrupt memory set
aside instead of trusted; HIGH/LOW confidence per row. Founder-only,
default off, and it stayed off. The merge condition was: rerun the shadow
with the fixed comparison parser and hand-grade the results.

## The shadow test results, in order

- Aug 26 to 27 replay of two delivered letters: 16 then 20 rows; 12 the same
  both mornings; 4 of 16 gone; 5 changed child. This is the baseline.
- Aug 29 and 30 reports (old code): 33 ledger rows vs 17 and 22 shipped; 11
  and 15 matched. On Aug 29 the writer returned zero edits despite 14 new
  emails, so 5 rows in the real letter were never admitted. The comparison
  could not tell "the writer forgot it" from "the checker hid it."
- Aug 31 and Sep 1: the comparison parsed zero rows out of the shipped
  letter. Instrument broken, not evidence.
- Sep 2, 1:20am ET, forced shadow on the merged #294 code. Grade D.
  51 ledger rows vs 30 shipped, 19 exact matches. 14 school-calendar rows
  through June 2027. An expired OTC medication form and a 20-minute reading
  task still showing. An H&M delivery, Cocoon swag, a Moke rental, a GOAT
  delivery estimate. HIGH rows whose evidence was one of our own letters.
  Twin baseball pickups. Homecoming missing.
- PR #308 (this session; merged and deployed 11:07am ET): five fixes. A
  60-day window for what prints, with the rest carried in memory. Overdue
  to-dos retire after three days. A code floor for deliveries, rentals and
  swag that never touches a row naming a kid, a school, or kid gear. Our own
  letters can never be evidence. Word-for-word twins from one email fold to
  a survivor. Plus a wider nightly read (every night since the last run)
  and a one-link rebuild of the old memory. Two review passes found eight
  more gaps; all fixed. Whole test suite: 16,772 pass; the three failures
  are the same three that fail on main or only under parallel workers.
- Sep 2, 12:41pm ET, Cursor rebuilt Alix's memory from May 1 on #308.
  Grade C+. 370 emails read, 13 minutes. 37 open rows (26 due, 11 carried).
  Homecoming back with date, time and source. June 2027 gone. But two
  August 5 forms at the very top (aging ran before the seed existed);
  Yom Kippur and Indigenous Peoples' Day printed twice (email row plus
  calendar row); the Link Family picnic, the Sep 14 basketball class and
  the Oct 17 Harvest Festival missing (the delivered letter had them from
  the store; the May-1 read hit the model cap and dropped 49 of 369
  emails); one baseball row undated and generic; 13 minutes is not a fleet
  build; the scorecard counted the delivered letter's own repeats.
- PR #314 (this session; merged and deployed 1:48pm ET): six fixes. Age
  again after seeding. One closure is one row whatever said it (calendar
  attaches to the email row; a writer add of a calendar fact corroborates
  instead of duplicating). Opening memory from the family's stored rows
  plus one week of mail instead of the May-1 read. Twins fold only on
  identical words. Scorecard folds delivered repeats only past what the
  ledger carries and strips display clocks. Ledger suites: 494 pass.
- Sep 2, 2:13pm and 2:19pm ET, Cursor ran Becky and Nora on the #314 code
  (PR #312 added them to the consent list). Becky C+: 35 rows vs 22
  shipped, 19 matched, strong recall, too noisy (stale camp follow-ups,
  repeated portal tasks). Nora D: 69 rows vs 21 shipped, 64 of them LOW,
  Robinhood and Southwest marketing in a kid letter, school dates repeated.
  The four school dates she had reported missing (first day, Field Day,
  MEA, picture retake) all came back. The store seed I added in #314 copied
  each family's stored rows in raw, junk included; that is most of Nora's
  64 LOW rows.

## Where it stands

Memory works: forgetting is solved (Homecoming, Nora's four dates). What
fails is the front door: what gets admitted to the list. Every fix today,
mine included, was another rule stacked on the model, and Alix named the
loop: "why can't this be as simple as connecting Gmail to Claude and asking
it to find the important kid stuff." Cursor's conclusion on #312 was one
shared confirmation-and-identity stage before rendering. Alix's is stop
adding rules.

Agreed direction: keep the memory, delete the gates. One writer gets the
inbox plus yesterday's list, we render exactly what it returns, nothing
edits it afterward. Build that as the shadow and grade it against the
delivered letter.

Still open, not code: the school-calendar web fetcher needs a second
review before any account beyond Alix; the undated baseball row needs the
run's log; the 7-to-1 number (rows saved vs frozen wrong) has never been
measured on three clean nights.

Boards: Cursor Tasks has cards for #308 and #314 (Done, on the site);
Production Log has rows for both; Roadmap has the rebuild-and-three-nights
row.

## For the next session: how to work

- Talk to Alix like she is five. Answer first, a few short lines, no
  play-by-play. No file names, flag names or code in chat. Times in ET.
- Write code through a Sonnet subagent (Agent tool, model `sonnet`). Keep
  the main session for reading, deciding and grading; hand the typing to
  Sonnet with a tight brief and check its diff. This saves tokens.
- Grade only the delivered Resend HTML, never logs or the text part.
- Deploys are batched and never inside a send window (7am ET and 7pm ET
  waves). Check the deploy-safety page first.

## Notion pages to update and review

- Cursor Tasks (what is in flight): create a card BEFORE code, move it to
  Review when a PR exists, Ship when merged, Done and "On the site" when
  the deploy is live. Today's cards: "Fix the five things the D-graded
  ledger shadow got wrong" (#308) and "Fix what the rebuilt ledger shadow
  (C+) got wrong" (#314), both Done.
- Production Log (what landed): one row per shipped change, plain words,
  status Verifying until a real night proves it. Today's rows: the #308
  row and the #314 row, both Verifying with "needs verification" on.
- Roadmap (what we intend): tick Done when something ships; add a row for
  anything named and not done. Today's row: "Rebuild Alix's ledger shadow
  from May 1, run three clean nights, hand-grade the frozen-wrong column"
  (P1, This Week). Read it before starting: it also lists the
  school-calendar fetcher review.
- Review before touching the design: PR #294 (the architecture and the
  four W3 reports), PR #308 and #312 comment threads (the D and C+ grades,
  Becky and Nora results, Cursor's conclusion), and the plan doc
  `docs/plans/2026-08-28-ledger-w3-shadow-engine.md` (bottom two sections
  are today's findings tables).
