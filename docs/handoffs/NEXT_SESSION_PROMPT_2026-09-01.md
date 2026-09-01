# Copy-paste prompt for the next session

---

Read `docs/handoffs/SESSION_HANDOFF_2026-09-01_DELAYED_DIGESTS.md` first.
It is the full record of the delayed-and-lost-digest work from Sep 1 —
evidence, what shipped, what broke, what is still open. Everything below
assumes you have read it.

**Where things stand.** Customers were losing whole briefings, not just
getting them late. Letters were written at send time, writing takes
7–15 minutes, and the web service dies several times an hour, so any
letter in flight when it died was gone. Fixed by building every letter
4–5 hours early, checking it, parking it, and mailing those exact bytes
at the family's slot. Live and on for every family
(`FREEZE_COHORT_HOURS=0..23`, `FREEZE_LEAD_HOURS=5`). The watchdog's
patience is now a knob at 75 minutes and orphan retries are 4.

**The first thing to do: read this morning's result.** Did every family
get a letter, at their own slot, from parked bytes? Grade the Resend
HTML — never the plain-text part, never `digest_history`, never a local
preview. `[freeze] build dispatched … parks for review, sends at their
slot` should be followed hours later by a release, never by an
`Email sent to` in the same minute. If it is, that is the bug from Sep 1
back again and `FREEZE_COHORT_HOURS=""` rolls it out.

**Work the open list in this order.**

1. **P0 — why does the site keep dying?** Exit 255, no traceback, memory
   is fine since the instance was raised. Dozens a day. This is the
   actual illness; building early only shields the letters from it.
   **Nobody has diagnosed this — do not assume the handoff doc knows.**
   Concrete first moves, none of them tried yet: pull the 60 seconds of
   logs before several exits and look for what they share (same
   endpoint? same family? same hour?); check whether the exits line up
   with Render health-check timeouts, which kill a worker that stops
   answering `/health` while a digest thread holds the GIL; check
   whether `--timeout 600` is being hit by a request rather than a
   thread; and add a heartbeat so a working job is distinguishable from
   a dead one instead of guessed from elapsed time (`CLAUDE.md` already
   names this as the durable fix for the watchdog).
2. **P0 — seven families have dead Gmail connections** and are getting
   nothing, and nobody has told them. `timjasoncc`, `indigodymond`,
   `linzkgeorge`, `kevin.p.king`, `kalyanivasan`, `stegman223`, plus
   `alixanfang` whose token cannot refresh at all. No code fix; they
   each need to reconnect. `REAUTH_RESCUE_ENABLED` is off.
3. **P1 — capacity and the Postgres unlock.** One process writes every
   letter: a `flock` in `_start_scheduler` means extra gunicorn workers
   add zero digest capacity. A second Render service cannot help while
   the data is a SQLite file on a disk that belongs to exactly one
   service. Postgres is the unlock and the rehearsal has been paused
   since Aug 3 — it died on `claude_calls` (~155k rows), diagnostics
   were added, and it was never re-run. Re-run it, then split
   letter-writing onto its own worker.
4. **P2 — lateness is invisible below the 30-minute alarm.** Sep 1's
   median was +25 minutes and nothing reported it.

**What is NOT verified yet, as of this handoff.**

- **Whether pre-building actually parks for the whole fleet.** It was
  turned on at 16:35 UTC on Sep 1, after being rolled back earlier the
  same day for mailing one family's letter five hours early. The fix is
  tested, but the first real fleet-wide night had not finished when this
  was written. Read the morning before trusting it.
- **Whether the link fix changed anything a parent sees.** It should
  not — it only skips following links in bulk marketing mail — but it
  shipped the same day as the pre-builder, so tomorrow carries two
  changes at once. If a camp row loses detail it used to have, that is
  the suspect: `CAMP_LINK_SKIP_MARKETING=0`.
- **Whether letters are arriving on time now.** The whole point. There
  is still no measurement of lateness below the 30-minute alarm, so
  "no alarms" is not evidence.

**Rules that bit last time, so do not learn them again.**

- **Never deploy or save a Render env var inside a send window.** Both
  restart the box and kill every letter mid-flight; digests run in
  daemon threads, so gunicorn's graceful timeout does nothing for them.
  Check `https://dailynest.io/deploy-safety` (no key needed) — a
  briefing in flight outranks the clock in both directions. Busy:
  11:00–12:00 UTC (26 families) and 23:00–00:00 UTC (20). Clear:
  02:00–08:00 UTC minus 07:15–07:50.
- **A quiet log is not a hung job.** Model calls go silent for 20+
  minutes. Last session killed a customer's fifth letter by reading 17
  quiet minutes as dead.
- **Merged is not live.** Auto-deploy is off. `curl
  https://dailynest.io/health` returns the running SHA; compare it to
  `git rev-parse origin/main`.
- **A flag that changes behaviour needs every gate widened together.**
  The Sep 1 early-send bug was two of three gates moved. If you widen
  scope, test the end of the path, not just the entrance.
- No `git stash`, `git reset`, or tree-wide `git checkout --` in this
  checkout. Save state with local commits.
- Never paste `ADMIN_KEY` into git or chat.

**Notion, every session, without being asked** (`CLAUDE.md`, standing
rule). Three boards, and the writes happen *when the thing happens*, not
at the end — last session wrote Cursor Tasks and Roadmap late and it is
recorded as a miss.

- **Cursor Tasks** `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee` —
  a card *before* the code, updated when a PR exists, when it merges,
  and when `/health` says it is live.
- **Production Log** `collection://1d889967-162c-40b5-9aec-e5140265dda3`
  — one row per shipped change, same day. It is a record of what is
  **done**; anything with work left is a Roadmap row instead.
- **🗺️ Roadmap** `collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec` —
  tick `Done` on anything finished, and add a row for anything named and
  not done so it does not live only in Alix's head.

Rows already written for the Sep 1 work are listed in Part 7 of the
handoff doc — do not duplicate them.

**Talk to Alix like she's 5. Answer only. A few short sentences. Never a
play-by-play.**
