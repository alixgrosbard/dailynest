# What is Digest 2.0 leaving out? — the instrument gap

**Status:** spec for review, then build. No behavior change in this PR.
**Asked by the founder, 2026-08-18:** *"I want to see the ACTUAL events being
left out of the 2.0 users so I can determine how well the new system is
working."*

---

## 1. The question, and why it is currently unanswerable

Every 2.0 digest ends with a line like `Left out: 91 items we didn't think
belonged.` Measured from delivered HTML:

| account | date | engine | rendered rows | LEFT OUT |
|---|---|---|---|---|
| `bettyojones` | Aug 18 | 2.0 | 16 | **91** |
| `francesmfontaine` | Aug 16 | 2.0 | 19 | **50** |
| `samanthasrappaport` | Aug 15 | 2.0 | 12 | **173** |
| `beckykatzdavis` | Aug 15 | 2.0 | 13 | 63 |
| `lcfreeman` | Aug 15 | 2.0 | 24 | 45 |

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

There is a customer route `/digest/hidden` (`web_server.py:11815`) but **no
admin equivalent** — so nobody can look at another account's pile without
being that customer.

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
  actually answers the founder's question: 91 marketing suppressions is a
  healthy digest; 91 `judge_relevance` hides on school mail is a fire.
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
`andrea.mana2` are NOT consented** — the accounts with the biggest piles are
the ones the instrument may not read. Adding them is a code change *and* a
consent decision that belongs to the founder, not to this PR.

---

## 4. The open question Cursor should answer first

Does `Left out: N` cover **everything** 2.0 declined, or only the part that
got *recorded*?

Grep shows 2.0 writes hidden rows at only two sites, both from the check
layer:

```
oneshot_digest.py:2004   db.mark_action_hidden(user_id, action_id, 'oneshot_check')
oneshot_digest.py:2039   db.mark_event_hidden(user_id, event_id, 'oneshot_check')
```

2.0 is a single briefing pass over the inbox. An item the model simply never
mentions is not "hidden" — it may have no row at all, and therefore no
`hidden_at`, and therefore appear in no audit and no count.

**If that is true, `Left out: 91` is the visible part of the drop, not the
whole of it, and 3a alone will produce a falsely reassuring answer.** Confirm
before building, and if confirmed, say so loudly in the report rather than
printing a number that understates.

`SCAN_DISPOSITIONS_ENABLED` (default OFF, consent-scoped) exists to record
every scan verdict including drops — it may already be the missing half.

---

## 5. Adjacent, found while measuring

`bettyojones` was **held for `gmail_clip`** on the morning of Aug 18
("DailyNest HELD a digest: bettyojones@gmail.com — gmail_clip", 11:09 UTC;
"STILL HELD (hold 249)" at 14:04) before sending at 14:35. Her delivered HTML
is 59.5 KB against Gmail's ~102 KB clip threshold, so the guard fired on a
digest that would not actually have clipped — worth a look at the threshold
the guard uses. Separate issue, not specced here.

---

## 6. Suggested order

1. Answer §4. It determines whether the rest is measuring the right thing.
2. Build 3a (`/admin/left-out`), read-only, dry by default.
3. Read Meg's and Frances's piles — both consented, both on live 2.0.
4. Decide on consent for Betty and Andrea before pointing anything at them.
5. Then 3b, for the first honest accuracy number.
