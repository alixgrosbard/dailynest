# External Review Brief D — Validate (or refute) the Convergence Plan

Paste this entire document into a fresh chat with an external AI model. If
your model can connect to GitHub, connect it to
`github.com/alixgrosbard/dailynest` and tell it to read the files named
below; if not, this brief is self-contained enough to reason from.

## Who is asking and why

I'm the non-technical founder of DailyNest, a paid product (about 50
families, $240/year) that reads parents' school email via Gmail and sends
one daily digest of events and to-dos. For FOUR MONTHS I have been in a
cycle: I find errors (wrong dates, missing events, cut-off text), my AI
engineering team patches them, tells me not to worry, and then I find new
errors. I have spent heavily on fixes, reviews, and rebuilds that did not
end the cycle. This week I demanded a plan that ends it structurally.

My team produced `docs/CONVERGENCE_PLAN.md` (in the repo; also summarized
below). **Your job: assume this plan will fail like everything else did,
and tell me exactly how.** I am paying for skepticism, not reassurance. My
team does NOT get to see your instructions in advance; they will receive
your findings afterward.

## The plan, summarized

1. MEASURE: a "simulator" (`sim_september.py`) replays real historical
   school emails through the live pipeline offline and an AI grading pass
   scores every email: correctly extracted? correct date? correct kid?
   visible in the digest? I get one weekly accuracy number with a
   breakdown (missed event / wrong date / wrong kid / missed task /
   hallucinated item). Wrong-date > 0 is treated as an incident.
2. GROUND (ships first): every extracted date must carry a quoted source
   span from the email, mechanically verified; no verified span means the
   item goes to an "ask the parent" tray instead of the digest. Goal:
   wrong dates become architecturally impossible rather than rare.
3. SHRINK: the ~40 hand-written filter rules that accreted over 4 months
   (fossil-numbered tiers like 2.05, 2.1, 6.5, 6.7 in `smart_scanner.py`)
   get consolidated to ~3 triage rules, with deletions justified by
   shadow A/B against the same replayed traffic.
4. ISOLATE: database migration (SQLite to Postgres), a second worker, and
   a staging environment so deploys stop being experiments on customers.
- Governance: a moratorium (no new filter rule without deleting one), a
  stall clause (number flat two weeks = plan goes under founder review),
  and a reporting rule (status must lead with the number, never "fixed,
  don't worry").
- Exit criteria: accuracy >= 95% with zero wrong dates for 4 consecutive
  weekly runs, zero founder/customer-reported incidents for 30 days, rule
  count halved and frozen, and 100% of shipped dated items span-verified.

## Key files if you have repo access

- `docs/CONVERGENCE_PLAN.md` — the plan itself
- `sim_september.py` — the simulator/scoreboard
- `smart_scanner.py` — the ~40-rule filter cascade (the "tower")
- `claude_parser.py` — the extraction mega-prompt and validators
- `date_provenance.py` — the span-verification machinery
- `digest_sender.py` — rendering, hidden-items recovery, the judge hooks
- `docs/qa/SEPTEMBER_AUDIT_FINDINGS.md` — 12 confirmed silent-drop bugs
  found by an internal audit this week
- `eval/judge_golden/` — the graded test fixtures

## The questions I need answered, ranked

1. **The scoreboard grades AI with AI.** The simulator's grader is itself
   a language model judging another language model's extraction. What are
   the systematic blind spots of that arrangement, and what would make the
   number read 95% while I keep finding real errors by hand? (Context:
   this exact week, all 5,800 automated tests were green while my manual
   spot check of 4 digests found 4 real problems.) What cheap human-audit
   loop would you add, and how big must it be to trust the number?
2. **Can the number be gamed accidentally?** The span-gate can achieve
   "zero wrong dates" by shunting anything uncertain into an ask-the-
   parent tray. What stops the digest from becoming empty and useless
   while the metric looks perfect? What SECOND metric must sit beside
   accuracy so the pair can't both be fooled at once?
3. **The simulator replays history.** What failure classes never appear in
   replayed history (brand-new senders, new school-year formats,
   attachments and images, seasonal novelty), and how should the plan
   cover them?
4. **Governance is self-enforced.** The same AI team that wrote the
   moratorium enforces it. Where does that break under incident pressure,
   and what enforcement mechanism survives that doesn't depend on me
   policing engineers I can't audit?
5. **The exit criteria.** Could all four be met while the product still
   loses customers? What's missing — a perceived-quality measure, a
   customer-report rate, a "digest usefulness" measure? Be specific about
   how you'd measure those with ~50 families.
6. **Anything the plan doesn't say.** What would a staff engineer at a
   serious mail/assistant product flag as the unstated risk here (single
   founder as only human verifier, one shared codebase mutated by
   multiple AI sessions concurrently, no staging until phase 4, SQLite
   under a single web worker today)?

## Required output format

A ranked findings table: # | Failure mode | Concrete scenario | Evidence
from the repo (file/line if you have access) | Amendment that closes it.
Then a one-paragraph verdict: does this plan, as written, end the cycle —
yes with amendments (list the mandatory ones), or no (say what to do
instead). Reject any temptation to reassure me; findings without concrete
scenarios are noise.
