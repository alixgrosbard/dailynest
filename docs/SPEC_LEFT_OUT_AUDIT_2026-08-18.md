# What is Digest 2.0 leaving out? — the instrument gap

**Status:** spec for review, then build. No behavior change in this PR.
**Asked by the founder, 2026-08-18:** *"I want to see the ACTUAL events being
left out of the 2.0 users so I can determine how well the new system is
working."*

---

## 1. The question, and why it is currently unanswerable

Every 2.0 digest ends with a line like `Left out: N items we didn't think
belonged.` Footer counts measured from delivered HTML — **none of these
are an engine-missed-items score** until they can be split by
`hidden_reason`:

| account | date | engine | rendered rows | footer "Left out" |
|---|---|---|---|---|
| `bettyojones` | Aug 18 | 2.0 | 16 | ~~91~~ **do not use** — 81 were `admin_manual` hand-hides that day, plus Amazon and Saint David's |
| `francesmfontaine` | Aug 16 | 2.0 | 19 | 50 — un-audited |
| `samanthasrappaport` | Aug 15 | 2.0 | 12 | 173 — un-audited |
| `beckykatzdavis` | Aug 15 | 2.0 | 13 | 63 — un-audited |
| `lcfreeman` | Aug 15 | 2.0 | 24 | 45 — un-audited |

Until 3a can split `admin_manual` from `oneshot_check` and the pipeline
reasons, every one of these counts is uninterpretable.

Nobody has ever read one of those piles. It is the single largest unexamined
risk in the cutover, and it is the *characteristic* risk of a one-shot
briefing engine: 1.0 fails loudly (a duplicate row, a clumsy title), 2.0 fails
**quietly** — the swim lesson that simply is not there.

**The delivered email cannot answer it.** `resend_grader.py` says so
explicitly, and it is right:

> "The delivered digest's hidden-items footer only ever carries a COUNT
> ('Left out: 3 items we didn't think belonged'), or, for a single item, a
> category phrase with no title. **It NEVER enumerates what was hidden.** …
> Any future attempt to reconstruct hidden identity by parsing the delivered
> text is reconstructing information that was never in it."

Identity lives in `pending_events` / `action_items` `hidden_at` rows. So this
has to be read from the database — no amount of reading Resend gets it.

---

## 2. The instrument already exists and is switched off

`resend_grader.py` was built for exactly this question. Its opening:

> "Every accuracy number we have ever published grades a RE-SIMULATION: old
> mail replayed through today's pipeline… **That is circular by
> construction.** A bug that silently drops an item drops it again on the
> replay… The only non-circular reading is the digest a parent ACTUALLY
> RECEIVED."

It assembles the delivered corpus from Resend, the demand corpus from Gmail
(what *should* have been there), and grades recall and precision — resolving
hidden identity from the DB via `_hidden_items_in_window`. Read-only
throughout.

It is wired into `weekly_number.py` behind
**`WEEKLY_NUMBER_RESEND_GRADER_ENABLED`** (chained to
`WEEKLY_NUMBER_ENABLED`). Both are currently OFF, so every number the product
has published is still the circular one.

---

## 3. Two proposals

### 3a. The cheap one, first: an admin listing of what was left out

There is a customer route `/digest/hidden` (`web_server.py`,
`digest_hidden`) but **no admin equivalent** — so nobody can look at
another account's pile without being that customer.

Add a read-only, admin-gated report:

```
/admin/left-out?key=...&user=<email>&days=N        # dry read, no writes
```

- Wraps the existing `db.get_hidden_items_for_user_since` — no new query
  surface, no new access to customer state beyond what `/digest/hidden`
  already exposes to the customer themselves.
- Per item: title, kind (event / action), kid label, date, `hidden_reason`,
  source sender.
- **Grouped and counted by `hidden_reason`**, because that is the number that
  actually answers the founder's question: N marketing suppressions is a
  healthy digest; N `judge_relevance` hides on school mail is a fire.
- **`admin_manual` MUST be separable from `oneshot_check` and from the
  pipeline reasons** (Cursor, 2026-08-19). Betty's Aug 18 pile was 81
  hand-hides; folded into one total it read as an engine drop. A report that
  cannot split operator actions from engine actions produces exactly the
  wrong conclusion, which is what happened in the first draft of this spec.
- `&user=all` for a fleet roll-up of reason counts only (no titles), so the
  shape can be seen without reading every family's mail.

This is a couple of hours and answers "how well is 2.0 working" for any
account, today.

### 3b. The real one: turn on the delivered-side grader

```
WEEKLY_NUMBER_ENABLED=1
WEEKLY_NUMBER_RESEND_GRADER_ENABLED=1
```
then `/admin/weekly-number/run?key=...`

That produces the first non-circular accuracy number the product has ever
had: real mail graded against the digest that was really sent.

**Consent is a hard boundary here.** `weekly_number.CONSENTED_ACCOUNTS` is the
entire world the module may touch:

```
alixgrosbard@gmail.com
meg.murphy07@gmail.com
francesmfontaine@gmail.com
```

`WEEKLY_NUMBER_ACCOUNTS` can only NARROW that set; an address outside it is
refused and named in the report, never silently included.

Two of the three are on live 2.0 (Meg, Frances), so the grader can run on real
2.0 output immediately with no consent change at all. **`bettyojones` and
`andrea.mana2` are NOT consented.** Adding them is a code change *and* a
consent decision that belongs to the founder, not to this PR.

---

## 4. Answered: `Left out: N` is only what got recorded

Does `Left out: N` cover **everything** 2.0 declined, or only the part that
got *recorded*?

**Only what got recorded.** 2.0 writes hidden rows at persist time, and
only for items the model mentioned and the check then hid
(`oneshot_digest.persist_parsed`):

```
oneshot_digest.py:2175   db.mark_action_hidden(user_id, action_id, 'oneshot_check')
oneshot_digest.py:2210   db.mark_event_hidden(user_id, event_id, 'oneshot_check')
```

2.0 is a single briefing pass over the inbox. An item the model simply never
mentions is not "hidden" — it may have no row at all, and therefore no
`hidden_at`, and therefore appear in no audit and no count.

So a footer count (and 3a reading `hidden_at` rows) is the visible part of
the drop, not the whole of it. Say that loudly on the report rather than
printing a number that understates.

`SCAN_DISPOSITIONS_ENABLED` will **not** fill this hole. That flag is the
scanner's drop ledger (`smart_scanner.py` only). `oneshot_digest.py` never
writes it. Flipping it records "the scanner said this email is not
kid-related." It does not record "the 2.0 briefing never mentioned this
swim lesson."

---

## 5. Adjacent — CORRECTED (Cursor review, 2026-08-19)

The first draft of this section said Betty's `gmail_clip` hold was a false
alarm. **It was not. The hold was correct**, and the claim was wrong two ways:

1. **Wrong artifact.** The held letter was never sent, so it is not in Resend.
   I measured the AFTERNOON send — a different, already-trimmed letter.
2. **Wrong stick.** I compared 59.5 KiB of RAW html against Gmail's 102,400
   ENCODED limit. Encoding inflates ~1.43x, so the raw ceiling is
   `HARD_FIT_CEILING = 102400 / 1.43 = 71,608`
   (`digest_qa_checks.py:69`), not 102,400.

| Letter | Raw HTML | vs 71,608 ceiling |
|---|---|---|
| Morning, hold 249 (~11:09 UTC) | **80,090** | **OVER — would clip** |
| Afternoon send (14:35 UTC) | 60,959 (59.5 KiB) | under, after 81 hand-hides |

**The real defect is the HOURS, not the hold.** Live 2.0
(`_is_oneshot_render`) never reaches the 1.0 never-clip ladder. That
ladder (`_v2_enforce_final_byte_budget` tiers 1–5, then compact, then
hard-fit) lives in the `elif` after the oneshot branch. 2.0 inherited
the skip so shadows can be scored — Jordan's Multi-Sport after-school
vanished from HTML when a trim ate it (2026-08-14). Live inherited the
same skip.

What 2.0 *does* run when the letter is over ceiling (adaptive Coming Up
is default OFF, so it was not in play):

- **whale-30** — re-render Coming Up at 30 days (Disney in October).
  Betty's fat was **undated leftover conserved to-dos**, not October
  events. Whale-30 would not have saved her.

`_v2_enforce_final_byte_budget(..., max_tier=1)` is **not** the live 2.0
default. That call is only the adaptive Coming Up whale path
(`ADAPTIVE_COMING_UP_ENABLED`, default OFF).

So the morning letter came in over ceiling, nothing shed the leftover
homework and re-sent, and it parked for ~3.5 hours.

Fix in flight: **PR #68** (drop leftover catalog to-dos, re-render once,
send the same morning; shadows stay untrimmed; a true Today/Tomorrow
whale still parks). Case notes: `docs/handoffs/BETTY_SIZE_HOLD_2026-08-18.md`.

---

## 6. Suggested order

1. §4 is answered: 3a measures recorded hides only. Print that on the report.
2. Build 3a (`/admin/left-out`), read-only, dry by default.
3. Read Meg's and Frances's piles — both consented, both on live 2.0.
4. Decide on consent for Betty and Andrea before pointing anything at them.
5. Then 3b, for the first honest accuracy number.
