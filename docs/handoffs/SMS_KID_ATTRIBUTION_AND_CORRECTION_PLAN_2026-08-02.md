# SMS: "both kids" attribution + free-text correction — execution plan

**Date:** 2026-08-02
**Trigger:** founder screenshot — texted the "One More Day of Camp" (Ramapo,
Sun Oct 4) flyer to DailyNest, replied "Both kids" to the kid question, then
tried to correct a bad title ("Ignore tie dye day..."). Result: two duplicate,
unattributed items on Oct 4, wrong title never removed, kid question never
resolved. Verified against production (`/admin/digest-audit`): both records
sit at `child_name` = Unknown.

Two separate defects. Fix A is done this session. Fix B is a real feature,
not a patch — scoped below for a follow-up execution session.

---

## Fix A — "both kids" is not a recognized answer (DONE, ships this session)

### Root cause

`sms_inbound._match_kid_reply(text, kids)` only matched a single exact kid
name ("Jack", "it's Jack"). "Both kids" matched nothing, so
`db.attribute_sms_items_to_kid` never ran and the item stayed unattributed
forever. The digest already renders multi-kid items fine — `child_name`
storing a comma-joined string ("Jack,Lucie") is the existing, working
convention (see `digest_sender.py` kid-pill renderer, which "reads
comma-split values") — this was purely a gap in the SMS reply parser, not a
rendering limitation.

### What changed

`sms_inbound.py`:
- Added `_ALL_KIDS_ANSWERS` frozenset: `both`, `both kids`, `both of them`,
  `both my kids`, `them both`, `all`, `all kids`, `all of them`,
  `all my kids`, `the kids`, `my kids`, `everyone`, `every kid`,
  `each of them`, `each kid`.
- `_match_kid_reply` now checks this set first (whole-message match only,
  same discipline as the existing bare-kid-name check) and returns
  `','.join(kids)` — the household's full registered roster, in roster
  order — when matched.
- The confirmation reply (`"Got it, that's {kid}."`) now renders the
  comma-joined value as "Jack and Lucie" instead of the literal
  "Jack,Lucie".

Deliberately **whole-message-only**, matching the existing bare-kid-name
discipline: a compound reply like "Both kids, and it's not tie-dye day" is
real content beyond a bare answer and must still fall through to fresh
parsing rather than silently eating the correction half. That compound case
is Fix B's job, not this one's.

### Tests

`tests/test_sms_photo_capture.py`:
- `test_replying_both_kids_attributes_to_every_registered_kid` — end-to-end,
  asserts `child_name == 'Jack,Lucie'` in the DB and the natural-language
  reply.
- `test_all_kids_phrase_variants_all_attribute_to_everyone` — unit-tests
  every phrase in `_ALL_KIDS_ANSWERS` against `_match_kid_reply` directly.

189/189 SMS tests pass (`test_sms_photo_capture.py`, `test_sms_service.py`,
`test_sms_moments.py`), no regressions.

### Remaining steps for whoever ships this

1. Commit + push (merge `origin/main` first per house convention — this repo
   has concurrent sessions; `git merge origin/main --no-edit` then re-run
   the SMS suite before pushing).
2. Manual Deploy on Render (deploys are NOT automatic on this project —
   `render.yaml` has `autoDeploy: false`).
3. Separately: the two live broken records on Alix's own account
   (`event_id bda6631afe304484bded03691a671c6d`, `item_id
   bd98a56431334fb4858d3bfe47e93314`) need a one-time data fix — this code
   change does not retroactively repair rows already in the DB. Use the
   existing recoverable HIDE path (`db.undo_sms_source`, reason
   `user_undo` — never a hard delete) to remove the two broken rows, then
   have Alix re-text the flyer (or re-add manually) so it re-mints clean
   through the now-fixed flow. Do this by hand for her account; it is not
   a fleet-wide migration, just one household's two rows.

---

## Fix B — no way to correct/delete a just-added item via free text (PLAN ONLY — not built)

### Root cause

The only recognized "not a fresh message" replies are a small set of exact
phrases: a bare kid name (Fix A), a bare date answering an open date
question, a bare undo (`_is_undo`: `undo`, `undo that`, `nevermind`,
`cancel that`, `remove them`, `remove it`, `delete them` — one-or-two-words
only), and a couple of narrow conversational closers. **Anything else,
including an obvious natural-language correction, falls through to
`_parse_only` and is sent to the parser as an independent new message.**

That is what actually broke the founder's flow: "Ignore tie dye day, it's
just called One more day of camp" isn't a bare undo phrase, so it went
through fresh parsing. The parser — reasonably, given no other context —
extracted "Remove tie dye day from schedule" as if it were a new task, which
had no date, which triggered the generic `REPLY_DATE_ASK` ("What date should
I use?"). None of this touched the original bad item. The conversation kept
minting new artifacts instead of fixing the first one.

### Scope for this fix (keep it narrow — do not build a general chat editor)

Target ONE well-defined capability: **when the most recent SMS-sourced
item(s) are still fresh (same `_latest_sms_source` scoping already used for
kid replies and date replies), recognize a free-text correction aimed at
that item and apply it, instead of falling through to fresh parsing.**

Two sub-cases, both scoped to "the last thing texted in":

1. **Rename** — "It's just called X", "It's not X, it's Y", "Actually it's
   called X". Update the title of the most recent SMS-sourced row(s) to X.
2. **Remove** — "Remove that", "Delete X", "That's wrong, remove it",
   "Ignore X" (X naming something close to the current title). Hide the
   matching row via the existing `db.undo_sms_source`-style recoverable
   hide (never a hard delete — same convention as undo).

Anything that doesn't clearly match one of these two shapes (per the
detector below) still falls through to fresh parsing, unchanged. This is a
precision-first feature: a missed correction just falls through to today's
(bad but familiar) behavior; a FALSE-POSITIVE correction that hides or
renames the wrong thing is the actually dangerous failure mode, so bias
hard toward "don't apply it" when uncertain.

### Suggested detection approach

Do NOT try to hand-roll rename/remove intent detection with regex the way
`_is_undo` does — a rename/remove message is open-ended natural language
("it's not tie dye day so please remove that"), not a short fixed phrase.
Instead:

1. Add a narrow, single-purpose Claude call (cheap, one item's worth of
   context, similar in spirit to the SMS Q&A call already gated at "fine at
   pilot scale, revisit before fleet" in `SMS_PRD.md` 4.5) that runs ONLY
   when:
   - `_latest_sms_source(db, owner_uid)` finds something within a short
     window (suggest 15-30 min, tighter than the 48h pending-confirm
     window — a correction is almost always immediate), AND
   - the message does NOT match any of the existing bare-answer paths
     (kid name, both/all, date, undo phrase), AND
   - the message is short enough to plausibly be a correction (a cap, e.g.
     under ~200 chars — a long forwarded flyer is never a correction).
2. The call gets: the current title/date/kid of the most recent SMS row(s),
   plus her new message. It returns ONE of: `{action: 'rename', new_title:
   str}`, `{action: 'remove'}`, or `{action: 'none'}` — a tight schema,
   forced tool-call output, no free text. `none` is the default outcome
   when the message isn't clearly a correction, and must be the fallback
   on any parse/schema failure (fail-open to "treat as fresh message" —
   the current, if imperfect, behavior).
3. On `rename`: update the title column(s) for the row(s) from that
   `source_email_id`, reply `"Got it, updated to: {new_title}."`
4. On `remove`: hide via the existing recoverable-hide convention
   (`undo_sms_source`-style, reason e.g. `user_correction`), reply
   `"Got it, removed."`
5. On `none`: fall through to today's fresh-parse path unchanged — this
   is the safety net for any case not confidently handled.

### Guardrails (non-negotiable before shipping)

- Never a hard delete — hide only, same as `undo_sms_source`. Wrong
  guesses must be recoverable via the existing hidden-items footer.
- Scope strictly to `_latest_sms_source` — never touch an older item from
  a different message. Same discipline as the kid-reply and date-reply
  paths already use.
- Ship behind a flag (e.g. `SMS_FREETEXT_CORRECTION_ENABLED`, default
  off), read at call time, per house convention — this is genuinely new
  model-driven behavior touching write paths, not a pure bugfix like Fix
  A. Bench it against real founder screenshots (this incident plus a
  handful of other phrasings: "no that's wrong", "delete the tie dye one",
  "typo, should be X") before flipping, the same way
  `SMS_DEDICATED_EXTRACTION_PROMPT` was proven via
  `/admin/sms/extraction-bench` before it shipped.
- Cost: one extra Claude call, but ONLY on messages that already failed
  every existing fast-path check and are short — should be rare relative
  to total SMS volume. Confirm actual call volume once live before
  worrying about it further.

### Test plan

- Unit tests for the trigger-gating logic (window, length cap, "must not
  match an existing fast path first") without touching the model.
- Integration tests with a fake structured-output stub (same
  `_FakeParser` pattern used elsewhere in `tests/test_sms_photo_capture.py`)
  covering: rename applies to the right row, remove hides (not deletes)
  the right row, `none` falls through to existing fresh-parse behavior
  byte-for-byte, and scoping never touches a different `source_email_id`.
- One full regression run of `tests/test_sms_*.py` before shipping.

### Explicitly out of scope for this pass

- Compound messages that mix a correction with genuinely new content
  ("Also don't forget the library books" tacked onto a correction) —
  punt to fresh parsing, same as today.
- Multi-turn negotiation ("no not that one, the other one") — one-shot
  only; ambiguous cases fall to `none`.
- Anything beyond rename/remove (e.g. changing the date or kid via free
  text) — those already have dedicated, working paths (date reply, kid
  reply); this fix is only filling the "title is wrong" / "shouldn't
  exist" gap.
