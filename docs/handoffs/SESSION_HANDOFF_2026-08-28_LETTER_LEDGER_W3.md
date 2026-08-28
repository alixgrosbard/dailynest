# Overnight, 28 August — the letter that remembers yesterday (W3)

## The short version

Built it. Tested it. Nothing is live and nothing sent.

The branch is `claude/letter-ledger-shadow-w3-sy0ck2`. It holds the engine
that starts from yesterday's list instead of writing the letter from
scratch every morning, plus 81 tests, plus a tool that measures any two
nights of real letters. The whole test suite is green — 15,055 pass,
none fail.

**Three things need you, in this order:**

1. Merge it.
2. Deploy in a quiet window (02:00–08:00 UTC). `curl
   https://dailynest.io/deploy-safety` first, as always.
3. Set `LETTER_LEDGER_SHADOW_ENABLED=1` in Render.

Then it runs itself: one turn a morning, on your account only, writing a
letter and a report to `/admin/letter-ledger`. Read three mornings of
those and W4 is the decision — your real letter comes from the list.

## What I found while testing, which matters more than the code

I compared your real letters from the 26th and the 27th. Every letter
carries a hidden id on each item, so I could line them up exactly — this
is not me guessing from titles.

**Five items came back the next morning under a different child's name.**
Nothing was tapped in between.

- First day of school — Lucie, then Jack
- The school building-access form — Lucie, then Jack
- The Link Family picnic — Lucie, then Jack
- Fall After School — Lucie, then Jack
- Yom Kippur, school closed — Lucie, then Family

Both kids are at ECFS, so for a school-wide item no single label is flat
wrong. That is not the point. The point is that an item moves between your
children overnight on its own, and you can't trust a label that does
that. It was invisible until now because the old way of measuring
counted those as items that had vanished.

**Then I checked whether it was just you. It isn't.** Same measurement on
Betty's and Mark Anfang's letters, same two nights:

- Betty: a soccer game moved from Mary to John. A tennis evaluation went
  from Mary to nobody.
- Mark: a Juilliard collaborative moved from Taylor to Jay. "No school,
  Labor Day" went from the whole family to Jay alone.

Across the three of you, **one item in five that survived the night came
back under a different child's name.** Yours are all school-wide items
where either label is arguable. Theirs are not — a soccer game belongs to
one kid, so on one of those two mornings the letter told them the wrong
one.

Separately, 4 of your 16 items disappeared overnight, in line with the
27% across the other families. So your account is ordinary on that axis.

I logged the finding in the Production Log and put the fix on the Roadmap.
The ledger may close it as a side effect: once an item's child stops being
re-decided every morning, it stops moving.

## One thing to know before you read the reports

When the shadow says an item was "gone overnight", it can mean two
things: the letter forgot it, or the letter wrote it and the second
reader hid it before sending. This test can't tell those apart, because
the shadow's own letter doesn't go through the second reader. The reports
say so on every line. Don't read the first numbers as a clean loss rate.

## What the engine actually does

- The first morning writes the whole letter once, to start the list.
- Every morning after asks one question: what changed? It only sees mail
  it has not already read.
- A day with no new mail and nothing to fix costs nothing — no call.
- It will only move an item if the answer quotes the real words from a
  real email, and only if that email is actually about that item. If it
  cannot prove it, yesterday's line stays exactly as it was.
- It never merges two items. Betty's three kids each have a form with the
  same name; you have four Pre-K days with the same name and the same
  kid. Those stay separate, and tests fail if they ever don't.
- Something you tapped away does not come back, and does not sneak back
  under a new name.

It is merged up to date with `main` as of this morning.

## What I could not do from here

No Gmail, no API keys and no production database in this session, so the
three real mornings have not happened yet. Everything else is proven: three
simulated days end to end through the real letter renderer, and the
comparison run against your actual delivered mail.

## Where things are

| | |
|---|---|
| Branch | `claude/letter-ledger-shadow-w3-sy0ck2` |
| Design | `docs/plans/2026-08-28-ledger-w3-shadow-engine.md` |
| Engine | `letter_ledger_engine.py` |
| Tests | `tests/test_letter_ledger_engine.py` (81) |
| Measure any two nights | `scripts/letter_ledger_replay.py` |
| Read the runs | `/admin/letter-ledger` |
