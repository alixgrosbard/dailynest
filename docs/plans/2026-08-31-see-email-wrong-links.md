# "See email" opens the wrong email

**Reported:** Lauren (lcfreeman@gmail.com), 2026-08-31 — "the links in her
digests are mostly linking to the wrong emails." The founder saw the same
thing in her own briefing that morning.

**Status:** fix ships ON for everyone. `SOURCE_LINK_PROOF` is a kill
switch (unset = ON; set `0` to restore the old index-first guessing,
byte-identical). The founder asked for this on review — "can we fix the
links for everyone first please" — so proof is the default, not a
flag-flip away. Measurement endpoint `/admin/source-links` ships with it.

This document is the review packet: the evidence, the four defects, what
the change does, and what it deliberately does not touch.

---

## 1. Evidence, from the letter that actually shipped

Resend HTML for the briefing delivered to Lauren at 2026-08-31 14:18 UTC
("Today: Wildwood ASE Fall session begins + 32 more"). 31 rows, 31 "See
email" buttons. Decoding each button's `next=` target back to its
`/email/<gmail_id>`:

| rows | gmail id |
|---|---|
| 8 | `1a0544c6a628a359` |
| 3 | `19fbe1240af06a72` |
| 2 | `1a017f6e02bb58c4`, `19fded8969003228`, `1a04f0b80014d301`, `19e864954f093df2`, `19fde594aeda3551` |
| 1 | ten others |

31 rows resolve to 17 distinct messages. A newsletter can legitimately
produce several rows, so a collapse is a smell rather than a verdict. What
makes it a verdict is *which* rows collapsed. All eight rows on
`1a0544c6a628a359` include:

- `Wildwood Afterschool Enrichment: Maddie's Squishy Dumpling Birthday Party`
  — a private birthday invitation ("Isabelle is confirmed, 4–6 PM, no gifts")
- `PUSD: regular bell schedule begins` — a district notice
- `Labor Day, No School` — a district closure

An after-school-enrichment email did not carry a classmate's birthday party
or the district bell schedule.

**The same defect also renames the row.** `digest_sender._v2_prefix_program`
reads the org prefix off `item['source_sender']`, which is stamped from the
same mis-resolved email. That is why a birthday party is titled "Wildwood
Afterschool Enrichment: Maddie's Squishy Dumpling Birthday Party". The wrong
link and the wrong title are one bug, not two.

---

## 2. Root cause

`oneshot_digest.attach_source_from_emails` resolved a row to an email by the
model's `source_email_num` **alone**, and only fell back to the subject when
the number was missing:

```python
num = _email_num(item)
if num:
    _stamp(item, emails[num - 1])   # <- index accepted as evidence
    continue
```

An index is not evidence, for two independent reasons.

**(a) A row that came from no email still carries a number.** Rule 11 of the
writer prompt *requires* open to-dos and future stored items — conserved /
REMEMBER rows — to appear in every letter. The output schema asks every row
for a `source_email_num`. So the model supplies one for rows that were never
in the window. Lauren's letter is 33 items over a two-day window; most of the
"Coming Up" body is conserved. This is the dominant path.

**(b) A chunked letter numbers emails inside its own slice.** `_brief_chunk`
numbers `--- EMAIL 1 ---` per slice and nothing renumbers on merge, so a later
pass over the merged window resolves chunk 2's "EMAIL 2" to chunk 1's second
message. Three producers chunk: the May-1 first letter (`_brief_gathered`),
the school-start lookback (`maybe_school_item_lookback`, which also
`emails.extend(extra)` after the writer has already been numbered), and the
deep scan (`run_oneshot_deep_scan`, which stamps against the full `gathered`).

This is not a new discovery — `_source_email_for` was written on 2026-08-27,
after a Cursor review, precisely because index-only resolution handed a real
school row an unrelated adults-only email. But it was applied only to the
*checker's evidence* and to the founder-only one-brain path. The fleet's
customer-visible links kept the index-only resolver.

**(c) A one-word stored row donates its email.** `attach_source_from_store`
matches on `_titles_match` (token overlap over the **smaller** title, so a
stored row titled "Soccer" scores 1.0 against anything containing "soccer")
and then skips the date guard whenever **either** side is undated. That pair
is enough to hand a row a stranger's `source_email_id`.

**(d) It compounds.** `persist_parsed` writes `item['gmail_id']` into
`pending_events.source_email_id` / `action_items.source_email_id`. Tomorrow's
letter conserves that row and `attach_source_from_store` copies the stored
(wrong) id straight back in. A wrong link is sticky.

---

## 3. The change

One kill switch, `SOURCE_LINK_PROOF` (unset = ON, read at call time,
registered on `/admin/flags`).

**ON (the default):**

1. `attach_source_from_emails` resolves every row the way the checker
   already did: index **hint** plus subject **proof** (`_source_email_for`),
   then a unique exact subject, then a unique long-substring subject. Never
   an index alone.
2. A row that proves nothing keeps **no** gmail id. `_v2_source_url` then
   falls back to a Gmail search on the row's own subject — a worse link, but
   never the wrong message. The row is never dropped and never changed.
3. `clear_email_num=True` at the slice producer (`_brief_chunk`) drops the
   model's number once that slice is resolved, where the slice it belongs to
   is still the list in hand. A merged window can no longer reuse it.
4. `attach_source_from_store` requires an exact title match, or a fuzzy title
   with **two agreeing dates**, before it may move a source.
5. Positive proof is authoritative (Codex review, same day): when the subject
   proves a different message than the real-looking id a row carried in from
   the store, the id and the sender are corrected — fill-only stamping was
   preserving yesterday's corruption forever while logging the row as
   resolved. A row the window can neither confirm nor contradict keeps its
   stored id.
6. Two emails sharing one subject are ambiguous, not first-wins (Codex
   review, same day): `by_subject` deduplicates identical subjects, so twins
   looked like one unique hit. Under proof, twins resolve nothing unless the
   model's number names one of them and the subject confirms it.

Every run logs what it did:

```
[source-link] rows=33 resolved=22 unresolved=11
```

`unresolved` is buttons that became a Gmail subject search because nothing
proved which message the row came from. It is the cost of refusing to
guess and the number to watch — a rise means the resolver got too strict,
not that links got worse.

**`SOURCE_LINK_PROOF=0`:** byte-identical to the pre-fix resolution, plus
one line per run — `[source-link] shadow rows=33 would_move=4
would_blank=11` — naming what the guess would change relative to proof.

## 4. Measuring it: `/admin/source-links`

```
/admin/source-links?key=...&user=lcfreeman@gmail.com&days=3
/admin/source-links?key=...&user=...&days=3&verify=1
```

Free read: collapse — rows per `source_email_id`, worst first, with the row
titles so a human can see whether one email really said all of that.

`&verify=1` is the verdict and needs no judgement call: we store both the id
and the subject the row *claims* came from it. Fetch each distinct id's real
subject from Gmail (metadata only) and compare. A row whose stored subject is
not the subject of the message its button opens is a proven wrong link.

Bounded deliberately — this runs on the one web worker that writes every
morning's letters (the 2026-08-26 outage): verification is opt-in,
metadata-format only, capped at `max_ids` (default 40) distinct messages.

## 5. Out of scope, on purpose

- **Digest 1.0** (`claude_parser` / `main.py`) parses one email at a time and
  stamps that message's id directly. It has no index to get wrong.
- **Retroactive repair** of the wrong ids already sitting in
  `pending_events` / `action_items`. `/admin/source-links?verify=1` names
  them; a cleanup drawer is a separate, reviewable change.
- **The dedup fold.** When `add_action_item` folds a new row into an existing
  one it returns the existing id, and the dashboard / kid timeline then show
  that older row's source. The letter is unaffected (it links from the fresh
  row), so this is a smaller, separate surface.

## 6. Sunset

Permanent kill switch while it settles: after two clean weeks on
`/admin/source-links` with no complaint about degraded (search-fallback)
buttons, delete the flag and the index-only branch together.

## 7. Tests

`tests/test_source_link_proof.py` — 19 tests. Reproduces the memory-row
theft and the slice-local remap with the flag off, pins that ON refuses an
unproven index, keeps a provable one, follows the subject when the number is
wrong, never overwrites an id a slice already proved, that unset means ON
for everyone, and that `SOURCE_LINK_PROOF=0` restores the old path
byte-for-byte.
