# Another machine's summary is never evidence

**Owner: Cursor, with Claude.** Alix, 2026-08-28: *"seems worth building.
work with Cursor in a PR. fight it out until it's perfect and you've
proven it's a good idea, no negative consequences."*

---

## What happened

Google Labs runs a daily-brief assistant that emails a summary of a
person's own Gmail back into that same Gmail. Alix has one
(`alixgrosbard+cc@gmail.com`).

On 2026-08-27, nine minutes before her briefing was written, it
resurrected a thread from **July 12** and stated that a Theme Day was
happening that day. We read that as school mail and repeated it. She got
a briefing telling her Lucie had a Theme Day. There was no Theme Day.

The same email is where the invented **Sep 4 last-day-of-camp** date came
from.

## Why the shipped fix does not close it

`ROUNDUP_NOT_A_SOURCE` exists and `roundup_source.is_roundup` correctly
returns True on this email. But the undate logic only fires when the
round-up does **not** name the thing. A confident, *named* claim — which
is exactly what this assistant produces — passes straight through.

PR #184 established this. `roundup_source.py` had zero lines changed in
the 2026-08-27 ship. **This bug is still live.** The Production Log row
that said otherwise has been corrected.

## The second finding, which is the reason this is P1 and not P2

Reading what that assistant wrote to Alix, it was summarising **other
families' children by name** — Keza, Zoe, Oscar.

Most likely explanation, and it is a hypothesis rather than something
proven: we send Alix shadow copies of other families' letters so she can
check them. Those land in her Gmail. The assistant reads her Gmail. So it
summarised other people's children back to her.

That means it is a loop we created, not a Google leak. **It also means
the two halves of a cross-family leak are already sitting in one inbox:**
we sometimes believe that assistant's emails, and that assistant
sometimes writes other families' children into them. Nothing has reached
a customer's letter. Nobody should want to find out how close it is.

## The fix we want — a principle, not a list

**A machine-written round-up is never primary evidence for anything.**

Not "unless it names the thing." Not "unless it looks confident." If the
only source for a row is another assistant's summary of the inbox, that
row does not carry a date, and does not carry a kid.

This is deliberately narrower in mechanism and wider in effect than the
current rule:

- **Narrower:** one principle, no growing list of senders or phrasings to
  maintain. Alix, 2026-08-28: *"anything new can appear"* — a sender list
  loses that race by construction.
- **Wider:** it covers the named case, which is the one that actually
  fired.

`roundup_source.is_roundup` is already a **shape** detector (brief-subject
+ assistant-marker + backlinks), not a sender list. That is the right
foundation and should not be replaced. What changes is what a positive
detection *means*.

## The argument to have — please push back on this

Claude's position is above. The honest counter-arguments, so this is a
real review and not a rubber stamp:

1. **Does this delete real content?** If a parent's only notice of a real
   event is that assistant's summary, we now show it undated instead of
   dated. Is undated-but-present the right trade, or should the row not
   render at all? Claude's view: keep it, undated — it matches the
   `COMMUNITY_NEWS_DEADLINE_GUARD` precedent and the north star (never
   filter plausible kid content). Contest it if you disagree.
2. **Is the shape detector precise enough to carry this weight?** Today
   a false positive costs a lost date. Under this change it costs the
   same, so the blast radius does not grow — but verify that, do not take
   it on trust. If `is_roundup` can fire on a genuine school newsletter,
   say so and that is a blocker.
3. **Is a forwarded round-up different from a received one?** A parent
   deliberately forwarding one to `save@` is telling us something. The
   `SMS_DEDICATED_EXTRACTION_PROMPT` reasoning applies: content a parent
   deliberately sent is a different question from content that just
   arrived. Probably an exemption; decide it explicitly.

## Definition of done

- Flag, default OFF, read at call time, registered, OFF byte-identical,
  stated sunset. House rule.
- A test built from **the real 2026-08-27 email**, not a paraphrase: the
  named Theme Day claim does not produce a dated row.
- A test that a genuine school newsletter is untouched.
- The three questions above answered in the PR thread, not silently.

## Explicitly out of scope

- The shadow-copy loop itself. Whether we should keep mailing Alix other
  families' letters is a separate question and hers to decide, not a
  code change to slip into this PR.
- Any change to what the writer ingests. This is about what a round-up
  is allowed to *assert*, not about excluding mail.

---

*Plan by Claude, 2026-08-28. Evidence: PR #184, and the corrected
Production Log row "Fixed the fake camp date… The false Theme Day is NOT
fixed."*
