# Round-2B independent validation — Deliverable 2 of 5: FRESH HOLES

Brief requirement: *"at least three material problems ROUND 1 DID NOT RAISE"*
(`docs/reviews/EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:120-126`).

Seven below. Each is a defect that exists in the tree today, that neither the
round-1 review (per the adjudication at `PLAN_V2:20-82`) nor the round-2 Grok
review (per `PLAN_V2:184-230`) raised, and that PLAN V2 therefore does not
schedule work against. Ordered by what it costs a customer.

---

## H1 — Co-parents and sitters receive HTML that skipped every digest safety gate

**Severity: customer-visible, silent, live today.**

`digest_sender.py` builds the digest once, then runs a chain of correctness
passes **over the base render only**:

```
2851  base_html = self._generate_html(parsed_data, email_count)
2876  base_subject, base_html = self._apply_editor_surface_verdicts(base_subject, base_html)
2921  base_subject = self._review_subject_headline(base_subject, base_html, parsed_data)
2939  _fixed_html, _applied = _af.apply_autofixes(base_html)
2957  base_html, base_subject = self._assembly_contract_check(base_html, base_subject, base_text, parsed_data)
3051  _rc_violations = _dl.lint_digest_html(base_html, _rc_ctx)
```

Then, inside the per-recipient send loop, for any recipient who has a first name
on file, it throws that away and renders again from scratch:

```
3090  for recipient_email in to_emails:
3091      override = recipient_name_by_email.get((recipient_email or '').strip().lower())
3094      if override:
3099          self._recipient_first_name_override = override
3101          html_to_send = self._generate_html(parsed_data, email_count)
3102          text_to_send = self._generate_text(parsed_data, email_count)
3103          subject_to_send = self._generate_subject(parsed_data)
```

`digest_sender.py:3090-3103`. I read straight through from `:3103` to the
`sendgrid_send` call at `:3266`. Between them there is: the unsubscribe target,
an A/B subject prefix (`:3287-3290` region), the idempotency key
(`:3313-3345` region), and a byte-size print (`:3252-3260`). **None of the six
correctness passes above is re-applied.**

So the assembly contract check — the guard that exists to stop a malformed or
internally-contradictory digest reaching a parent (`digest_sender.py:7016-7116`,
including the count-recompute-after-subtraction logic at `:7116`) — protects the
account holder and nobody else. Same for the autofixer and the render lint.

Round 1 got close: ADOPTED #6 (`PLAN_V2:49-51`) says *"Per-recipient renders
differ from the logged base render."* That framing is about **measurement
fidelity** — it treats the divergence as a scoreboard problem. It is a
**safety** problem. And PLAN V2 then demoted the whole item to an October
acceptance criterion (Round-2 Partial 4, `PLAN_V2:227-230`), so the plan has
actively deprioritised the only workstream that would have found this.

The product law being violated is the first one:
`EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md:22-24` — *"a confidently WRONG
item (wrong date, wrong kid) is worse than a missing one."* The passes at
`:2876`/`:2957` are precisely the machinery for catching confidently-wrong
output, and a co-parent does not get them.

**UNPROVEN:** how many recipients actually carry a name override. That map is
built from `digest_recipients` at `digest_sender.py:2881-2885`; the population is
production data I cannot see. The *code path* is unconditional on flags.

---

## H2 — The CI grep gate PLAN V2 relies on cannot see the copy it exists to police

**Severity: the plan's chosen enforcement mechanism does not work.**

PLAN V2 W3 (`:127-129`) commits to *"completeness closers replaced
(digest_sender.py:324-337) + advisory grep gate (upgraded to blocking when F1
flips); 'gets smarter' drip copy removed (drip_emails.py:622,:628)"*, under the
heading **"Ships now"**. ROUND-2 C reaffirms: *"Removing false claims (closers,
landing/faq completeness promises, drip copy) still ships — deleting a lie needs
no measurement"* (`PLAN_V2:198-200`).

The founder decision being enforced is
`docs/handoffs/HANDOFF_2026-07-28_EVENING.md:155`: *"No 'we learn from it' /
'gets smarter' language, anywhere customer-facing."*

Run the gate the plan describes:

```
$ grep -n "gets smarter" drip_emails.py
$        (no output)
```

Now read the file:

```
595  "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
596  "smarter every time you tap it.\n\n"
```

`drip_emails.py:595-596`, inside `_drip_8` (defined `:585`). And again:

```
724  "EDIT - When we tag the wrong kid or wrong date. DailyNest gets "
725  "smarter every time you tap it.\n\n"
```

`drip_emails.py:724-725`, inside `_drip_10` (defined `:711`).

The banned phrase spans a Python implicit string-concatenation boundary. **A
line-oriented grep gate returns clean while the phrase ships to customers.**
The companion violation is not even split and is still there twice —
`drip_emails.py:602-603` and `:731-732`: *"DailyNest learns what to keep out of
your digest next time."*

Two compounding facts:

1. The existing guard test has no rule for this class at all.
   `tests/test_banned_copy_guard.py:49-52`:
   ```
   _BANNED_PHRASES = [
       'sorted by kid', 'sorted by child',
       'organized by kid', 'organized by child',
   ]
   ```
   It reads raw file text (`:56-58` `_read`) and asserts substring absence
   (`:61-67`) — so even if the phrase were added to the list, **the same
   line-break defeat applies**, because `_read` returns the source with newlines
   intact and `'gets smarter' not in text` would pass.

2. The violation **doubled** between the round-1 review and today. PLAN V2 cites
   two sites (`drip_emails.py:622,:628`); there are now four across two
   functions. Whoever added `_drip_10` copied the block.

A gate that returns green over a live violation is the MISTAKES_LEDGER headline
pattern (`docs/handoffs/MISTAKES_LEDGER_2026-07-28.md:16-20`) with a CI badge on
it. The correct mechanism is a test that **renders each drip** and asserts on the
rendered string — the same "trace from the rendered bytes backwards" discipline
the ledger adopted at `:180-184` for digests.

---

## H3 — Two governing plans are live at once, and PLAN V2's binding premise was retired the day after it was written

**Severity: the coordination failure that the MISTAKES_LEDGER names as root
cause #4, now operating at the level of the plans themselves.**

`docs/THE_PLAN.md:3-7`:
> **Single entry point.** Founder GO 2026-07-29; rewritten 2026-07-30 after
> Phase 1 shipped, because the first version was stale within a day... Detail
> lives in the linked docs; **if they disagree, THIS doc wins and gets fixed.**

`docs/THE_PLAN.md` (235 lines, read in full) never mentions PLAN V2.
`docs/reviews/PLAN_V2_2026-07-29.md` (240 lines, read in full) never mentions
THE_PLAN. Neither can be reconciled against the other because neither knows the
other exists. Three concrete divergences:

1. **The 30% number.** PLAN V2 `:12-13`: *"Binding context unchanged: honest
   founder-inbox number 30% window recall / 100% precision."*
   `docs/THE_PLAN.md:31-36`: *"**The 30% number is RETIRED as uncalibrated.**
   It came from sim_september grading raw `_parse_batch` output — a mirror of
   production, not production... A new fleet recall number does not exist yet and
   nothing is quoted until it does."*
   PLAN V2's entire justification for its sequencing rests on a number its
   successor has withdrawn.

2. **F1.** PLAN V2 `:52-56` and `:233-234` make the copy grep gate's enforcement
   conditional on the founder flipping Render Auto-Deploy to "After CI Checks
   Pass." `render.yaml:11` is `autoDeploy: false`; `docs/THE_PLAN.md:219` records
   under FOUNDER DECISIONS → **Done**: *"auto-deploy off, manual batches."*
   The click PLAN V2 is waiting on has been made obsolete by a different
   decision. PLAN V2 still lists it as an open founder action.

3. **F3.** PLAN V2 `:234-236`: *"F3 ads: pause or waitlist-route cold
   acquisition until the canary demonstrates... (**both independent reviews now
   recommend this**)."* `docs/THE_PLAN.md:219`, FOUNDER DECISIONS → Done:
   *"ads continue unchanged."*
   The founder has ruled against both reviews. PLAN V2's 72-hour opening
   (`:207`) still begins *"(1) F3 ads pause/waitlist decision at hour 0."* Its
   first step is a decision already made the other way.

`MISTAKES_LEDGER_2026-07-28.md:186-190` diagnoses cause #4 as *"Decisions don't
survive session boundaries... There is no single decisions ledger the code is
audited against."* THE_PLAN.md was written to be that ledger. It succeeded at
the code level and failed at the document level: the plan the founder
commissioned two external reviews of is now a stale artifact that reads as
current, and this review brief (`EXTERNAL_VALIDATION_BRIEF_ROUND2_2026-07-29.md`)
directed me to review it as the live plan.

The concrete cost: **a reader following PLAN V2 today would spend hour 0 of the
72-hour window re-litigating a closed ads decision, then wait on a founder click
that no longer exists.**

---

## H4 — The pill census measures coverage, calls it success, and is blind to the risk it created

**Severity: a new instrument with the exact blind spot of the two the
MISTAKES_LEDGER already caught.**

The acceptance artifact for the #266 parser change is
`docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`, measured on **delivered
bytes** (10 users):

```json
"shares": {"nopill":  "13.0% -> 3.6%",
           "named":   "75.2% -> 84.3%",
           "family":  "11.8% -> 12.0% (flat, as intended)"}
"caveat": "Different day's content than baseline: shares, not absolute counts.
           Coverage proven; per-name correctness rides the nightly QA spot-check."
```

`docs/THE_PLAN.md:40-42` reports it as a headline win: *"Delivered-bytes pill
census (4 baseline users, same-day): blank-pill rate 13.5% -> 2.5%, Family
flat."*

Three problems the plan does not see:

**(a) The headline movement is in the wrong direction under the product's own
law.** A blank pill is an abstention — the founder's explicit decision for the
uncertain case (`MISTAKES_LEDGER_2026-07-28.md:157-167`, M9: *"the agreed
behaviour was never 'infer the right kid' — it was 'leave the label blank.'
Blank needs no data at all."*). A named pill is a falsifiable positive claim
about which child an item belongs to. The census celebrates moving **9.4 points
of rows from abstention to claim** while its own caveat concedes it did not
check whether the claims are right. Under *"a confidently WRONG item is worse
than a missing one"*, that is an unmeasured increase in the class of error the
product most fears.

**(b) It cannot see the change it was built to validate.** #266 was billed as
*"the highest-ROI single change (hours, sim-visible, **largest measured
attribution class**)"* (`FULL_STACK_REVIEW_2026-07-28.md:51-54`). The census
reports the Family class **flat** (11.8% → 12.0%). Either the change did not
move its target class, or the instrument cannot detect it. `docs/THE_PLAN.md:67`
records the item as *"deleted | none | live"* with no note of this. The
instrument and the claim disagree, and the disagreement was filed as success.

**(c) The change under measurement was a reword, not a deletion.** Four of the
six sites still read *"or Family (ONLY genuinely whole-family)"* —
`claude_parser.py:7354`, `:7371`, `:7384`, `:7393` — inside the JSON schema
template the model copies. See Deliverable 1, ROUND-2 E item 3.

This is M6 and M7 (`MISTAKES_LEDGER_2026-07-28.md:113-143`) recurring inside the
measurement built after M6 and M7 were written. Neither review raised it because
the census postdates both.

---

## H5 — Shipping the trial-ending email detonates the drip backlog and the banned copy at the same instant

**Severity: a compound release hazard nobody has costed, on a clock.**

Three facts that only bite together:

1. The trial is 30 days: `billing.py:46` `TRIAL_DAYS = 30`, returned by `:83`.
2. The trial-ending notice — built so a customer's first signal is not the
   product going quiet — is double-gated with **no exemption**:
   ```
   659  # CRM PAUSE — no exemption. A trial-ending email is lifecycle mail, and
   660  # while the whole sequence is paused this one stays paused with it.
   661  if crm_emails_paused():
   662      return {'skipped_crm_paused': True}
   663  if not trial_ending_email_enabled():
   664      return {'skipped_disabled': True}
   ```
   `drip_scheduler.py:659-664`. And `crm_emails_paused()` defaults to PAUSED
   (`drip_scheduler.py:42-51`: *"Defaults to PAUSED; only an explicit off-value
   resumes sending. Fail-safe."*).
3. Un-pausing fires the entire backlog at once:
   ```
   37  # RESUME CAVEAT: a paused drip is skipped WITHOUT being marked sent, so the
   38  # row stays due. That preserves the option to resume, but it means flipping
   39  # the flag back on would fire every overdue drip at once. Expire or reschedule
   40  # the backlog before resuming.
   ```
   `drip_scheduler.py:37-40`.

Compose them. Ads went live 2026-07-27. A cohort signing up in the ad wave hits
day-30 in late August. To warn them, someone must set `CRM_EMAILS_PAUSED=0`.
The moment that happens:

- every drip that came due during the pause fires simultaneously to every
  customer in the backlog — a multi-email burst into inboxes during the CA flood
  week, at exactly the moment the product is least accurate; and
- **Drip 8 and Drip 10 ship the two founder-banned phrases** (`drip_emails.py:595-596`,
  `:602-603`, `:724-725`, `:731-732`) to everyone in that backlog, because H2's
  gate does not catch them and the deletion PLAN V2 filed under "Ships now"
  never happened.

PLAN V2 mentions neither `CRM_EMAILS_PAUSED` nor the trial clock anywhere in its
240 lines. `docs/THE_PLAN.md` does not schedule the un-pause either. The
sequencing constraint — *expire the backlog and delete the banned copy BEFORE
un-pausing* — exists in no plan.

**UNPROVEN:** the live values of `CRM_EMAILS_PAUSED` and
`TRIAL_ENDING_EMAIL_ENABLED`, and the size of the backlog. All production state.
`CLAUDE.md` lists `TRIAL_ENDING_EMAIL_ENABLED` among *"Flags built and awaiting a
founder flip as of 2026-07-30"*, which is consistent with the hazard being ahead
of us rather than behind.

---

## H6 — The freeze mechanism W2 promises guards an action that no longer ships anything

**Severity: the plan's central control for the CA window is inoperative.**

PLAN V2 W2 `:122-124`:
> Freeze becomes a mechanism, not a memo: the Aug 8 / Aug 25-Sep 15 tiers are
> written into DEPLOY_PROTOCOL.md AND **enforced by scripts/safe_push.sh reading
> those windows** (same pattern that made the blackout real).

`scripts/safe_push.sh` is 47 lines; I read all of them. Its premise is stated at
`:4-6`:
> Deploy blackouts are 06:30-08:30 ET, morning and evening: **a push triggers a
> Render deploy**, a deploy restarts the single web worker, and a restart during
> the digest send window can cost real customers their digest.

Its final line is `:47` `exec git push origin HEAD:main`.

That premise is false as of `render.yaml:11` — `autoDeploy: false`. `CLAUDE.md`
states it plainly: *"DEPLOYS ARE MANUAL (founder call 2026-07-29). Pushing to
`main` ships nothing."* `docs/THE_PLAN.md:219` confirms the decision.

So `safe_push.sh` now gates a **harmless** action, and the **harmful** action —
clicking Manual Deploy in the Render dashboard — passes through no script, no
clock check, and no freeze window. Building the Aug 8 / Aug 25–Sep 15 tiers into
`safe_push.sh` as W2 instructs would produce a mechanism that blocks pushes
during the freeze while permitting deploys throughout it: **theatre with a
non-zero exit code.**

And the memo half has not shipped either. `docs/DEPLOY_PROTOCOL.md` is 44 lines;
I read all of them. It contains no Aug 8 tier, no Aug 25–Sep 15 tier, and no
occurrence of "freeze" — `grep -n "Aug 8\|Aug 25\|Sep 15\|freeze\|FREEZE"` on it
returns nothing. T20 is undone with **seven days** to the CA freeze date.

The same document is itself stale in two places: `:8` *"Every push to main
restarts the ONE web worker"* (false per `render.yaml:11`), and rule 7 at
`:42-44` *"CI is a gate, not a suggestion"* — contradicted by
`.github/workflows/tests.yml:3-8`, whose own header says *"It deliberately does
NOT gate deploys."*

Round 1 raised the F1/CI-theatre point (ADOPTED #7). Neither review noticed that
the deploy model changed underneath it, voiding both F1 and the `safe_push.sh`
enforcement path in one stroke.

---

## H7 — A customer-visible false reassurance about inbox health is live and unscheduled

**Severity: customer-visible false claim; the amendment that names it was never
built.**

PLAN V2 ADOPTED #10 (`:63-65`) is correct that token `updated_at` is *"false
reassurance."* What neither review appears to have registered is that this value
is **rendered to the parent**, not merely logged.

The producer:
```
385  # Cheapest existing "last worked" signal (no new schema): the token
386  # row's updated_at is stamped on every successful save/refresh.
387  tok = db.get_user_tokens(member_row['id']) or {}
388  last_ok = tok.get('updated_at')
394  'last_success_at': last_ok,
```
`main.py:385-394`.

The consumer chain in `inbox_health.py`:
```
20  def inbox_health_disclosure_enabled() -> bool:
40  def _humanize_last_checked(last_success_at) -> str:
80  def build_disclosure_line(failure: dict) -> str:
98  def build_disclosure_html(failures) -> str:
```
`build_disclosure_html` produces markup — this is a rendered surface, not
telemetry.

OAuth token refresh succeeds independently of whether a scan ran, listed
anything, or parsed anything. So a household whose inbox has been failing for
days can be told, in the digest, that it was checked recently.

The columns the amendment prescribes do not exist:
`grep -n "last_scan_started_at\|last_scan_completed_at" database.py main.py
inbox_health.py smart_scanner.py` → **zero matches**. And the item appears
nowhere in `docs/THE_PLAN.md` — it is not deferred, it is dropped.

**UNPROVEN:** whether `inbox_health_disclosure_enabled()` is on in production
(`inbox_health.py:20` reads an env var; live value invisible per brief `:105-107`).
If it is on, this is a live false claim to paying customers.

---

## What these seven have in common

Five of the seven (H1, H2, H4, H6, H7) are the same failure the
MISTAKES_LEDGER already named: **a check exists, the check passes, and the check
is not looking at the thing that reaches the customer.** The base render passes
the assembly contract; the co-parent's does not. The grep passes; the phrase
ships. The census proves coverage; nobody measured correctness.
`safe_push.sh` exits zero; the deploy is ungated. The token refreshed; the inbox
is dead.

PLAN V2 was written to end that pattern. Its own amendments reproduce it, because
its acceptance criteria are still specified against instruments
(grep, census share, capture_log count, `safe_push.sh` exit code) rather than
against the rendered artifact a parent receives.

The one structural fix that addresses all five: **for every customer-facing
claim, the acceptance test is the delivered bytes** — which the pill census
proves this team can already do (`docs/qa/PILL_CENSUS_2026-07-30_postfix_full.json`,
via the Resend retrieval corroborated at `PLAN_V2:71-79`). The capability exists.
It is applied to one class (kid pills) and to nothing else.
