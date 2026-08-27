# The letter is a ledger, not an essay

**Status: SPEC ONLY. No code before the 2.0 cutover completes (target Sept 2)
and back-to-school stabilizes. Founder asked for this direction 2026-08-27
("shouldn't the digests be created with some sort of logic and reason based on
memory from previous ones?"); Claude recommended deferring the build past
Labor Day and Alix agreed. The temperature pin ships independently and is not
part of this.**

## The problem, measured — not asserted

Every finding below is from real letters on 2026-08-27:

1. **Same inbox, different letters.** Emily Schiller's inbox was previewed
   twice, 8 minutes apart, no code change: 16 rows vs 15, only 12 titles in
   common. Each run carried a genuine registration to-do the other never
   produced (zero occurrences in the HTML — not a hide, never written).
2. **The delivered letter differs from its own preview.** zrousou's live 7am
   had a TeamSnap row her graded shadow lacked; Alix's live 7am had a false
   Theme Day subject her graded shadow lacked. Grading a preview does not
   grade the send.
3. **The letter cites events it did not render.** Jenna's first day of school
   existed only inside "add funds before the first day"; zrousou's TeamSnap
   invite existed only in the preheader. The writer HAD the fact and lost it
   between reasoning and rows.
4. **The preheader is the model's leftover summary**, written before hides
   and folds, so it names things the body dropped (Blair's medical deadline,
   5 of 13 letters one night).
5. **Root of all four:** the writer re-derives the entire letter from the raw
   window every morning, at the provider's default sampling temperature
   (`_model_rejects_temperature` matches every `grok-` model, so
   `temperature` is stripped twice). Yesterday's letter is at best a hint.

## The principle

**Yesterday's sent letter is the baseline. The model's only job is what
changed.** Same event, same title, same date, byte-for-byte, every morning,
until an email or a parent action says otherwise. A letter is a ledger that
accretes and retires entries — not an essay rewritten daily about the same
facts.

## Mechanics (sketch, for the post-Labor-Day design review)

1. **Input:** the persisted, post-check, as-sent rows from yesterday (the
   ledger) + only the emails that arrived since the last successful gather.
   Not a re-read of the whole 60-day window.
2. **The writer emits OPERATIONS, not a letter:** `add` / `update` /
   `remove` / `complete`, each carrying the citing email and a verbatim
   quote (the CHECK_QUOTE_VERIFY discipline, applied at write time instead
   of check time). A deterministic renderer applies ops to the ledger and
   renders. No op → the row renders identically to yesterday.
3. **The summary/preheader is generated FROM the final rendered rows**, by
   code or a trivially-scoped call — never free-written by the writer. This
   deletes the preheader-mismatch class outright.
4. **The checker reviews the DIFF, not the world.** Ten ops instead of
   thirty rows: cheaper, and every op already carries its evidence.
5. **The ledger IS the store.** One source of truth kills the split-brain
   that produced the store-floor ratchet: a hide is a ledger op and sticks
   by construction; conserve stops being a separate re-adder; junk removal
   is an op with a quote.

## Invariants (each becomes a pinned test)

- Re-running with no new mail produces a byte-identical letter.
- A row's title/date/kid never changes without an op citing an email.
- Nothing appears in summary, subject, or preheader that is not a rendered
  row (kills "cites what it didn't render" and the Theme Day subject class).
- A removed row is recoverable (Hidden footer) — the north star holds.

## Rollout shape (when built)

Dual-render shadow (ledger vs current) on the founder's account first, then
friendlies, behind one default-OFF flag; diff the two letters daily; promote
on stability, not vibes. SUNSET at birth: the flag retires when ledger is the
only writer path.

## Non-goals

- No code, no flag, no prompt change before the cutover completes.
- The temperature pin (verify grok-4.6 accepts `temperature=0`, then stop
  stripping it) ships separately and immediately — it is one line and
  captures much of the variance win on its own.
