# The Digest North Star

**Written 2026-08-31, out of one new customer's first briefing.** Every
principle below is here because we broke it that morning and it cost
something real. Read this before building anything that decides what goes
into a letter.

> **The one sentence.** Go get every source the household actually has,
> prove each fact from the source, then show the reader the letter before
> it ships — never after.

The anchor case is Patricia Ryfa, who signed up at 8:58pm ET on 2026-08-30
as "Mimi", the grandmother on her daughter Kristen's household. Her
grandkids: Ellie (1st grade, Walnut Acres Elementary) and Ruby (Pre-K,
Walnut Acres Children's Center), Walnut Creek CA. She is referenced
throughout because a single real family exposed all ten failures at once.

---

## 1. The inbox is not the source. It is one source.

Patricia had **zero school emails**. Not a filter bug, not a scan window —
she is the grandmother, so school mail goes to her daughter. A pipeline
that reads only Gmail gives her rec-department flyers and a dentist
appointment, and calls it a briefing.

Her actual sources were the family's **shared Google Calendar** (which she
is on) and her schools' **published web calendars**. We were reading
neither.

**The question is never "what is in their Gmail." It is "where does this
family's information live."** For a grandparent, a co-parent, a nanny, or
any household member who is not the primary school contact, the answer is
usually not email.

## 2. Prefer sources that state facts over sources we must interpret.

Her calendar invitation says, in the subject line:

```
Updated invitation: Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm
on Tuesday (PDT)
```

Kid, start, end, recurrence rule. Nothing to infer, nothing to get wrong.
It is the highest-quality signal in this product, and **all four of her
captured calendar notifications produced zero events and zero to-dos.**

We spend enormous effort guessing which child a newsletter paragraph is
about while ignoring the one source that simply tells us. Rank sources by
how much interpretation they require, and wire the cheap ones first.

## 3. Two sources each hold half the truth. Read both, then reconcile.

The school's key-dates page says Fall Break is **Oct 5–12, no school**.
The children's centre's page says **Oct 5–9, centre OPEN**, and separately
**Oct 12, centre CLOSED**.

Neither is wrong. They answer different questions. Reading one and
shipping it produced a factually wrong date in a customer's letter, and it
was only caught because the founder sent a screenshot of the other.

The reconciled truth — and the only version that is useful — is: *no
school Oct 5–12; childcare open Oct 5–9 and closed Oct 12.*

**When two authorities cover the same window, the answer is the
intersection, not whichever page you opened first.**

## 4. Do not accept the first wall.

The elementary school's key-dates page is a link into Konstella. On
looking at it, this session concluded "behind a login, not
machine-readable" and wrote off Ellie's entire school calendar. **The
dates were published on the page.** Ten of them, including Picture Day,
Fall Break, two dress-up days and a teacher in-service.

"I could not get it" has to be a measured conclusion, not a first
impression. Before declaring a source unavailable: try the page itself,
try the print/short view, try the PDF, try the ICS, and only then say so —
and say so *out loud*, so somebody can check you.

## 5. Verify before you "fix."

The captured sample of her mail contained only *"Ruby Soccer @ Wed 5:05pm
– 5:50pm."* Her letter's lead row said *"Ellie Soccer Practice, 5:05pm,
weekly Tuesday."* That looks exactly like a sibling swap, and this session
was one command away from "correcting" it.

Searching her full inbox found Ellie's own weekly-Tuesday invitation. The
row was right all along. There are two separate soccer events, one per
child, on different days.

**A partial sample is not evidence of absence.** Confirm from the source
before overwriting something that is already correct. The cost of a wrong
"fix" is identical to the cost of the bug you thought you were fixing.

## 6. The second reader corrects. It never deletes.

The pre-send checker cut her letter from 20 rows to 6. One of the things
it threw away was a **real 2:50pm dentist appointment for Ellie**,
confirmed by a calendar invitation from her mother.

Losing a real event is worse than any duplicate, any clumsy title, any
slightly fat letter. The permitted moves are: blank a wrong name, drop an
unprovable date, fold a duplicate down to a surviving copy, hide something
recoverably into the Hidden footer. **The row survives.** A checker that
can delete is a checker that will eventually delete the appointment.

(`CHECK_RUBRIC_ENABLED` is the switch that makes a wrong-kid finding
relabel instead of remove. It was off in production until 2026-08-31.)

## 7. Unsure which child? Blank. Never "Family."

Founder directive, repeated many times before it was actually enforced:

> if the model isn't sure about which kid it is leave it BLANK. not
> family. BLANK. as long as it names the school or organization in the
> event title, its fine to leave the kid attribution out.

Two corollaries learned the hard way:

- **A name in the title must agree with the pill.** Blanking the tag on a
  row titled "Ellie Soccer Practice" is incoherent. Fix both or neither.
- **A stated age or grade band that fits exactly one child on the roster
  is a sound deduction, not a guess.** "Music Together, ages 0–5" is Ruby
  (Pre-K), not Ellie (1st grade). Deduce from stated facts; never from
  vibes.

## 8. Say the thing that changes her day.

"No school Oct 12" is trivia. "No school **and no childcare** Oct 12" is a
decision she has to make. Every closure row should answer *so what do I
do?*

This is also why her best row is not an event at all. It is
*"Pick up the girls and take Ellie to soccer practice, 4:30pm"* — her own
job, from a calendar event she is invited to, on the correct week. Her
invitation says *every 2 weeks on Tuesday*; observed occurrences Aug 11
and Aug 25 put the next one on **Sep 8, not tomorrow**. Getting the
cadence right is the difference between useful and actively misleading.

## 9. Show your work in the row.

Every school date in her letter carries its origin: *"From Walnut Acres'
published 2026–27 key dates."*

A date with no visible source is a date the reader has to independently
verify, which defeats the purpose of the product. Citing the source also
makes us correctable: if the calendar changed, she can tell us, and she
knows what to compare against.

## 10. Build early, read it, send those exact bytes.

Rendering at send time means **nobody ever sees what ships**. Every review
before that is a review of a different letter.

Two operational corollaries, both learned by hitting them:

- The build-and-review window must sit in the **quiet hours**. A first
  letter takes 30–50 minutes to build, and it cannot compete with the
  morning send wave on a single worker.
- There must be a way to **reject a parked letter and rebuild it without
  restarting the site.** Today that requires an environment change, i.e. a
  restart — at exactly the hour when a restart kills other families'
  letters mid-write. A parked letter you cannot discard is a parked letter
  you will ship against your judgement.

## 11. A curated fact must go into the STORE, not just into the letter.

This one was nearly shipped as a defect on the very morning the rest of
this document was written.

Twelve rows were hand-curated into Patricia's first letter — her family's
soccer and pickup schedule, and ten published school dates. They were
edited into the parked **HTML**. That made her Monday letter excellent and
would have made her Tuesday letter forget every one of them, because none
of them existed in `pending_events`. It is the same overnight-amnesia
class already measured at ~27% of rows lost across six families, except
self-inflicted and on the highest-value rows we had.

Founder, the same morning:

> we must do this comprehensive work with every new customer and the
> events must not get dropped — we know theyre right because you hand
> picked, wrote and reviewed the first Digest — that is important

**A hand-verified fact is the most reliable data in the system.** It has
been read, sourced and checked by a person. It deserves *more* permanence
than a model's extraction, not less. If curation only touches the render,
the best information we have is also the most fragile.

The rule: curate into the store (`/admin/add-event` and friends), let the
letter render from it. Editing the HTML is for presentation, never for
facts.

**And check what the store actually wrote.** Passing an empty child to
`/admin/add-event` silently persisted `child_name='Family'` on five
closure rows — the exact label §7 forbids, on rows that belong to no
single child. A day off school is not one kid's. They had to be converted
to blank afterwards. Verify the stored row, not the API's 200.

## 12. Know who is reading.

Patricia is a grandmother on pickup duty, not a mother managing a
household. Her most valuable rows are the ones naming *her* commitments.
A briefing should reflect the reader's role in the household, not assume
one role for everyone.

## 13. A new kind of customer means re-auditing every filter.

Her stored week came back with *Welcome to Medicare*, *Social Security 101
– Retirement and Medicare*, *Computer Basics (ages 50+)* and a zoo docent
volunteer session. The adult-content floor caught **zero of the four** —
it knew nanny-hiring, park stewardship, airline itineraries and
college-consulting webinars, because it was built for a 30-to-45-year-old
parent.

Her city parks-and-rec newsletter carries kid classes and senior classes
in one email, so both fall out of the same parse. When the audience
widens, the assumptions buried in every filter have to be re-checked, not
merely extended.

**And keep the bar where it is:** a needle must be a thing *no child
does*. Adult pickleball, beginner improv, a city tennis open and an
adaptive art class all stay in the letter, because a kid can plausibly do
each one and wrongly hiding a real kid item is the more expensive mistake.

---

## The three questions to ask of any digest change

1. **Could this remove something real?** If yes, it needs a floor, a
   recoverable path, or it should not ship. Removal is the only mistake we
   cannot apologise our way out of.
2. **Could this assert something we cannot prove from a source?** If yes,
   blank it, undate it, or leave it out — and prefer leaving the row in
   with less said over a confident row that is wrong.
3. **Will it still be there tomorrow?** A fact that lives only in one
   rendered letter is a fact we are about to lose.

## The first-letter checklist, for every new customer

This is the comprehensive pass. It is not a heroic one-off for one
grandmother; it is what a first briefing costs, and the wiring work exists
to make each line automatic rather than to skip it.

- [ ] **Enumerate the household's sources.** Their mail, the family's
      shared calendar, every school and childcare provider on file. Note
      which ones this member actually receives.
- [ ] **Read the shared calendar.** Invitations state the child, the time
      and the recurrence rule. Capture the rule, not one occurrence.
- [ ] **Fetch every school's published calendar.** Try the page, the
      short/print view, the PDF, the ICS. Do not stop at a login link.
- [ ] **Reconcile providers against each other** where their windows
      overlap (school break vs childcare open).
- [ ] **Confirm the geography and the roster make sense together.** A
      nickname on file ("Little Acres") may not be the provider's real
      name ("Walnut Acres Children's Center").
- [ ] **Persist every verified fact to the store**, then confirm the
      stored row — including that no closure got tagged to a child.
- [ ] **Build the letter early, read every row, fix it, park it.** Send
      those exact bytes at their slot.
- [ ] **Grade what actually shipped** from the Resend HTML, not a preview
      and not the plain-text twin.

## What this cost, for the record

One new customer's first morning required: two failed inbox reads, three
killed letter builds, a hand-repaired letter, a founder screenshot to
catch a wrong date, and a near-miss "correction" that would have put the
wrong grandchild on the headline row. She received a good letter. Nothing
about that was automatic.
