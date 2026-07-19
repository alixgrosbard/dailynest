# External Review Brief E — The Blank-Sheet Design Challenge

Paste this entire document into a fresh chat with an external AI model.
Connect it to `github.com/alixgrosbard/dailynest` if you can, but IMPORTANT:
tell it to complete PART 1 *before* reading any of our code, so its design
isn't anchored on our choices.

## Who is asking

I'm the non-technical founder of DailyNest: a paid product (~50 families,
$240/year) that connects to a parent's Gmail, reads school and activity
email, and sends one daily digest of events, to-dos, and schedule changes.
Recently added: parents can text a photo of a flyer to our number, or
forward any email to save@dailynest.io, and it lands in the digest. No app,
no device. Audience: working parents of kids 5-12, mostly mothers, US
suburbs. The back-to-school surge (late August through September) is the
make-or-break season.

I don't want a critique of my product yet. I want your product.

## PART 1 — Design it yourself (before looking at anything of ours)

You have world-class engineers, current AI models, and 12 months. Design
the best possible "parenting chief of staff" product for this audience.
Answer concretely:

1. **Product shape:** What surfaces does it live on and why? What does the
   parent see daily, weekly, September 1st? What does it deliberately NOT
   do?
2. **Architecture:** How does information get in (email? photos? school
   platforms? voice? partner's inbox?), how is it understood (one model
   pass? multiple? how do you make extraction trustworthy?), and how is
   quality measured and enforced day to day? Be specific about how you
   would make wrong dates and silently-missed events structurally
   impossible rather than merely rare.
3. **The household problem:** Two parents, unequal load, one often never
   signs up. How does your design handle that?
4. **Trust:** An AI reads the family's email. How do you design (not just
   word) the product so a skeptical 2026 parent trusts it?
5. **Business:** What do you charge, how do you justify it, and what's the
   September go-to-market in one paragraph?

## PART 2 — Now read ours, and tell me what we're missing

Now examine the repo (or, without repo access, this summary: Flask +
SQLite-migrating-to-Postgres single-worker service; Gmail scan → a
keyword/tier pre-filter cascade → Claude-based extraction (events,
to-dos, schedule changes, bring-items) → per-kid attribution with grade
guards → filtering/suppression layers incl. an AI relevance judge → one
daily HTML email digest; SMS photo capture and email forward-in feed the
same extraction; a replay simulator grades accuracy weekly; a
"convergence plan" mandates measurement, grounded date-spans, rule
consolidation, and a rule moratorium).

Key files if connected: CLAUDE.md (system map), docs/CONVERGENCE_PLAN.md,
docs/MARKET_RESEARCH_MEMO_2026-07.md, smart_scanner.py, claude_parser.py,
digest_sender.py, sim_september.py, sms_inbound.py, forward_in.py.

Answer:

6. **Delta:** Where does your Part-1 design differ most from what we
   built, and which of those differences actually matter for the next 90
   days versus the next 3 years?
7. **Blind spots:** What did we plainly not think of — product features,
   failure modes, growth mechanics, data advantages we're sitting on and
   not using?
8. **Kill list:** What should we stop doing or delete entirely?
9. **The one bet:** If we can only build ONE major thing beyond what
   exists before September, what is it and why?

## Required output format

Part 1 as a compact design doc (the shape a strong staff engineer would
sketch, not marketing). Part 2 as four sections (Delta / Blind spots with
a ranked table / Kill list / The one bet). Concrete over conceptual;
every recommendation must say what to DO, not what to "consider."
