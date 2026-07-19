# C5: Resolver-Grade Date Math (design)

Written 2026-07-19 for tomorrow's supervised Phase 3 build. Design only, no code
shipped with this doc. Read the Convergence Plan Amendment C5 first; this is its
build spec. Governing property: the admission gate deterministically RESOLVES a
relative date from the email's send date plus the user's timezone. It does not
merely confirm a span or a weekday word exists. WRONG_DATE is the class we are
killing, not narrowing.

## The problem this closes

Three channels ground dates in three places, with two different anchor rules:

1. Digest/inbox path: `main.py:1922-1930` calls `date_provenance.strip_guessed_dates`,
   anchored on the Gmail email date (`date` / `internal_date`).
2. Forward-in: `forward_in._ground_forwarded_dates` (shipped C3), anchored on the
   RECEIPT day (user-local today), because a forward carries no trusted send date.
3. SMS: `sms_inbound._grounded` / `_split_grounded`, anchored on the SMS receipt time.

Two holes follow. First, the anchor diverges by channel, so the same email
grounds differently depending on how it arrived (the exact divergence C3 patched
per-item, not structurally). Second, `date_in_source` is a verifier, not a
resolver: `date_provenance.py:89-95` admits ANY parsed date within 10 days of the
anchor whose weekday word appears in the text. A parser that emits the wrong
Friday still passes if some Friday sits near the anchor. That is a live
WRONG_DATE residue.

## Where the shared admission point lives

One channel-agnostic function, new module `date_resolver.py`, one entry point:

    resolve_and_admit(items, source_text, anchor_iso, tz) -> (admitted, tray)

Every channel calls it and nothing else for date admission:

- `main.py:1922-1930` replaces the `strip_guessed_dates` call with `resolve_and_admit`
  over `parsed_data`, anchor = the Gmail send date per email.
- `forward_in._ground_forwarded_dates` becomes a thin adapter: it builds
  `source_text` (subject + body), computes the anchor (see below), and calls
  `resolve_and_admit`. The C3 survive-undated persist behavior stays; only the
  grounding call moves into the shared function.
- `sms_inbound._grounded` / `_split_grounded` delegate to the same function,
  anchor = SMS receipt time. The confirm-before-add tray it already owns becomes
  the shared tray destination.

`date_provenance.date_in_source` is retained as the span-existence check the
resolver calls internally, not as the admission decision. The decision is the
resolver's.

## The resolver algorithm

Input: a parsed date string (what the AI emitted), the source text, an anchor
date, a tz. Output: RESOLVED_ISO or NONE, plus a provenance TYPE (see "Provenance
types" below) that decides admission. The resolution ladder here produces
`explicit_source_span` when it grounds in this email's text; the other admissible
types come from retrieval, calendar parse, or verified-anchor derivation.

Resolution order, first match wins, all arithmetic in `tz`:

1. Explicit calendar date in text (`_explicit_date_present`): month-name+day,
   numeric m/d, ISO. If a year is absent, choose the year that places the date in
   the forward-looking window from the anchor (see year-boundary rule). This is
   the strongest class; the parsed date must equal it or it is a disagreement.
2. Weekday word ("Monday", "Fri"): resolve to the NEXT occurrence of that weekday
   strictly after the anchor, in tz. "this Monday" = the coming Monday; "next
   Monday" = the Monday of the following week (anchor-week + 7). Bare weekday with
   no this/next defaults to next-occurrence (coming), matching how a school email
   reads on its send day.
3. Relative token ("today", "tomorrow", "tonight", "this week"): offset from the
   anchor in tz. "tomorrow" = anchor + 1 day.
4. Bare ordinal ("the 14th", "on the 3rd"): the day-of-month in the anchor's month
   if that day is >= the anchor day, else the same day next month (a school note
   sent the 20th saying "the 3rd" means next month's 3rd).
5. Month + day without year: apply the year-boundary rule.

Year-boundary rule: pick the year making the date fall within [anchor, anchor +
330 days]. A "January 12" in a December email resolves to next year; a "December 12"
in a January email stays this year. Never resolve to a past date when a future
one is available within the window.

No class matches, or the text has no date reference at all: resolver returns
NONE, provenance type `unknown`.

## Provenance types (admission is a type, not a boolean)

Spans-only admission would raise precision but LOWER recall: it kills verified-
anchor derivation. Concrete case: link/attachment retrieval fetches the
authoritative camp start date, and dateless logistics items ("bring a change of
clothes") legitimately attach to that verified anchor. A gate that admits only
dates with an explicit span in THIS email's text strips those real items. So the
resolver's admission decision carries a provenance TYPE, and admission is decided
per type, not by a single boolean.

Types:

- `explicit_source_span`: a date literally present in this email's text
  (resolution class 1 above, or a weekday/relative/ordinal reference resolved
  against a trusted anchor and grounded in this email's own text).
- `verified_link_or_attachment_span`: a date whose span lives in fetched link or
  attachment content that retrieval already validated, not in the email body.
- `derived_from_verified_anchor`: a date DERIVED from a verified anchor (e.g. a
  logistics item inheriting the camp start date). Store the derivation on the item
  so it stays inspectable: `_anchor_source_id` (the item/email the anchor came
  from), `_anchor_span` (the anchor's own grounding text), and `_derivation_rule`
  (the rule id that performed the attach). Admitted ONLY when the anchor itself has
  span-grade provenance (`explicit_source_span` or `verified_link_or_attachment_span`).
  Derivation chains of length > 1 are NOT allowed: an anchor may not itself be
  `derived_from_verified_anchor`, so a derived date can never re-anchor another
  derivation. One hop, always terminating in a span.
- `calendar_source`: a date from a parsed `.ics` / calendar attachment.
- `user_confirmed`: a date the parent confirmed via the tray (the confirm-before-
  add YES, generalized). Terminal trust; never re-stripped.
- `unknown`: no resolvable, verifiable provenance. The only type that routes to
  Date-to-confirm.

This keeps the gate deterministic and inspectable (every admitted date names how
it was grounded, and a derived one carries its full anchor chain) without
prohibiting the inference that legitimately lifts recall.

## Anchor date per channel (this closes the C3 hole)

- Gmail/inbox: the message send date (`date` header via `_email_iso`, else
  `internal_date`). Already trustworthy.
- SMS: the inbound receipt timestamp. A texted flyer is contemporaneous; receipt
  day is the correct anchor.
- Forward-in: attempt the ORIGINAL send date FIRST, fall back to receipt day.
  Extraction step, mirroring the existing `detect_inner_from` wrapper parse: scan
  the forwarded blob for the first inner `Date:` line (`^\s*(?:>+\s*)?date:\s*(.+)$`,
  same shape as `_INNER_FROM_RE`), parse it with `email.utils.parsedate_to_datetime`
  (already used in `_email_iso`). If it yields a plausible date (not future, within
  ~2 years of receipt), that is the anchor. Only on failure do we anchor on the
  receipt day. This is what stops an old forwarded "this Friday" from resolving
  against today's Friday: the inner Date: header pins the real send week.

The anchor source is recorded on the item (`_anchor_source` in
{`send_date`, `forwarded_header`, `receipt_day`}) for the ledger and the weekly
number's failure-class breakdown.

## Resolver vs. span disagreement

Three signals per item: the resolver's RESOLVED_ISO, its provenance TYPE, and the
parsed date the AI emitted. Cases:

- Type `unknown` (no resolvable, verifiable provenance): strip to Date-to-confirm
  tray. Breadcrumb `_date_stripped=True`, `_date_reason='unresolved'`. This is the
  ONLY type that routes to the tray on its own.
- Any admissible type AND RESOLVED_ISO equals the parsed date: ADMIT dated.
  `_date_reason='resolved'`, and record the provenance type + any derivation chain.
- Any admissible type AND RESOLVED_ISO disagrees with the parsed date: this is the
  WRONG_DATE catch. Do NOT silently substitute the resolver's date (a resolver bug
  would then manufacture its own wrong date). Strip to Date-to-confirm; breadcrumb
  `_date_stripped=True`, `_date_reason='resolver_conflict'`, and carry both dates
  in `_date_conflict` for the ledger so the disagreement rate is measurable. The
  parent sees an undated item they can confirm, never a wrong day.

A `derived_from_verified_anchor` item has no parsed-date-in-this-email to disagree
with; it is admitted on the anchor's grade (checked per the type rules above),
carrying its `_anchor_source_id` / `_anchor_span` / `_derivation_rule`. If the
anchor is not span-grade, the derived item drops to `unknown` and routes to the
tray, never admitted on a weak chain.

Tray destination is the single shared surface the SMS channel already renders
(digest "Date to confirm" block for inbox/forward, confirm-before-add for SMS).
DEMOTED_TO_TRAY (Amendment A2) counts a stripped-but-truly-dated item as a partial
miss, so the tray is not a free dumping ground; the disagreement rate is a tracked
number, not a silent escape hatch.

## Closing the 10-day weekday-proximity hole without breaking the allowlist

`date_provenance.py:89-95` is the proximity pass. The plan cannot flip it fleet-wide
mid-flight: the 5-friendly allowlist (`DATE_PROVENANCE_ALLOWLIST`) relies on today's
lenient behavior and a hard change would move their dates without measurement.

Sequencing:

1. Land the resolver behind its own default-OFF flag, `DATE_RESOLVER_ENABLED`,
   read at call time (house idiom). OFF = the incumbent `date_in_source` path,
   byte-identical, allowlist behavior untouched.
2. Run the resolver in SHADOW for the allowlist first: it computes RESOLVED_ISO
   and logs resolver-vs-proximity disagreements to the ledger, but the incumbent
   proximity pass still decides admission. This produces the disagreement corpus
   the Phase-1 number needs before any behavior change.
3. When shadow shows the resolver does not strip real dates the proximity pass
   kept, promote it to DECIDING for the allowlist, then ramp by the same env flip
   the fleet ramp uses. At promotion, the proximity branch is narrowed: a weekday
   word admits ONLY the resolver's next-occurrence date, never any near date whose
   weekday happens to match. The 10-day window stops being an admission rule and
   becomes an input to the resolver.
4. The proximity constant stays in code as the documented rollback until the
   fleet number proves the resolver clean, then it is deleted with its branch (no
   half-retirement).

Acceptance (from C5): a fixture where the resolved date and the weekday-word-nearby
date differ grades WRONG_DATE unless the resolver lands on the true date; the 10-day
proximity pass no longer admits a mismatched date. Add fixtures for each resolution
class plus the forwarded-header anchor case and the resolver_conflict strip. Add a
recall fixture: a dateless logistics item ("bring a change of clothes") attached to
a `verified_link_or_attachment_span` camp anchor is ADMITTED as
`derived_from_verified_anchor`, and the same item drops to the tray when its anchor
is only `unknown`, proving the derivation gate is anchor-grade-checked, not blanket.

## Build order for tomorrow

1. `date_resolver.py` with `resolve_and_admit` + the resolution ladder + the
   provenance-type return, unit-tested against fixtures, no call-site wiring.
   Default-OFF flag.
2. Forwarded inner `Date:` extraction in `forward_in.py`, feeding the anchor.
3. Shadow wiring at the three call sites, ledger disagreement logging (including
   provenance-type and derivation-chain fields).
4. Allowlist promote, then fleet ramp, each gated on the shadow disagreement number.
