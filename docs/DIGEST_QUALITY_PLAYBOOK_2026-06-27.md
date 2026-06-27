# DailyNest — Digest Quality Playbook (2026-06-27)

> Companion to `SESSION_HANDOFF_2026-06-27.md`. The handoff is about *getting the
> Judge live*. THIS is about the bigger goal: **the digest in the best possible
> shape, fast.** It distills hard-won lessons (the reviewer's accumulated memory,
> which does NOT transfer across machines), the diagnostic toolkit, and — most
> importantly — *how to work sophisticatedly* so you find whole classes of defects
> instead of fixing one-offs. PII-free for the public repo.

---

## 0) THE STRATEGIC LEVER (internalize this first)

**The digest is READ, not clicked. Build for the read; deliver value INSIDE the
email.** Measured behavior: ~78% open rate, but only ~19 clickers; "See email" is
the #1 action; "+Calendar" is effectively dead; ~61% never visit the dashboard.

Implications that should shape every quality decision:
- The email body IS the product. A fix that requires a click (dashboard, a
  recovery footer, a portal link) reaches almost no one. **Put the value in the
  rendered email.**
- The collapsed "we hid these" footer is a real safety net for *audit/recovery*,
  but **do NOT treat it as "the user will see it."** They won't. A wrongly hidden
  real item is, in practice, a lost item. (This is the crux of the §3a Judge
  go-live gate in the handoff.)
- **Dated events + deadlines + action items only.** DailyNest is NOT a generic
  to-do list. When in doubt, an item earns its place by having a date/deadline a
  parent would otherwise miss.

---

## 1) THE DEFECT CLASSES (what actually degrades a digest)

Quality problems cluster into a handful of recurring classes. Hunt by CLASS, not
by anecdote — one reported bug almost always has siblings.

1. **Recognition misses** — a real school/camp/activity email never gets ingested.
   Root shape: recognition keys on sender DOMAIN + a keyword fallback + narrow
   hardcoded platform lists + exact-name matches; it does NOT read the sender
   DISPLAY NAME or the email BODY at the recognition tiers. Bland-subject /
   body-only / non-allowlisted-platform mail slips through. (See handoff §2
   "Recognition fixes" + the camp-recall scanner Tier 1.5.)
2. **Extraction misses** — the email IS ingested but no dated event comes out.
   Big offenders: (a) the schedule lives in a LINKED PDF / Google Doc, not an
   attachment, and the scanner never follows the link; (b) the key link is a
   login wall (portal "session expired") so the date is unreachable — fall back to
   the email BODY; (c) party invites (Paperless Post / Evite / calendar) produce a
   dateless "RSVP" to-do instead of a dated event; (d) camp date formats the
   parser doesn't anchor. Deterministic recovery exists: `recover_camp_dates`
   (camp emails → dated events/deadlines via `date_reader`, format-agnostic).
3. **Attribution errors** — right item, wrong kid (or "Family" when it should name
   a kid, or named when it should be Family). Two guards already exist and are
   *render-time, self-healing, re-evaluated every send*: the grade-mismatch guard
   (`grade_utils.apply_grade_mismatch_guard`) and out-of-season guard. The
   broadened rule still owed: **never attribute an item to a kid who cannot be its
   subject** (age / grade / gender). NOTE the un-deployed local commit `0c62774`
   ("judge: camp-wide → ALL enrolled kids") is in this family — inspect it
   (`git show 0c62774`) before deciding if it ships with go-live.
4. **Duplication** — one real event becomes many rows. This is *entity
   resolution*, which a per-email parser structurally cannot fix (it can't see
   across emails). Mitigations shipped at render (thread-fold, schedule-change
   dedup, exact-datetime dedup, same-source collapse). Re-scan drift is a known
   dup source: same email re-parsed + date-keyed dedup = duplicate rows with
   drifted dates — fix at the dedup, not the renderer. **⚠️ Do NOT reach for
   "Radar" as the cure — see §5. Radar/entity-store was a large attempt at exactly
   this resolver and it ULTIMATELY FAILED; the repo is full of misleading Radar
   build code + docs. Understand why it failed before reviving any of it.**
5. **Junk leakage** — marketing/roundup/transactional noise reaches the digest.
   This is the Judge's job. Reactive learned-marketing sits BELOW the keyword
   auto-include tier, so it can't catch *new* roundups proactively — the Judge is
   the real fix. (Handoff §3a is the live gate.)
6. **Byte-clip** — high-volume users exceed Gmail's ~102KB clip and the tail of
   the digest silently disappears. A never-clip byte cap trims far-future "Coming
   Up" under budget and protects near-term items; trimmed rows collapse to a "+N
   more" link. Watch this whenever you add per-row content (subtitles, "why"
   lines).

---

## 2) THE DIAGNOSTIC TOOLKIT (read-only unless noted)

Use these to find defects on REAL data before changing code. Never guess from the
schema — verify against a real inbox.

- **`/admin/gap-report?key=…`** — silent-drop finder. The first stop for "are we
  losing real items?" Run it across a few accounts to surface recognition +
  extraction misses.
- **`/admin/camp-recall-audit?key=…`** — camp ingestion coverage (force-include
  tier health). Camp INGESTION is largely solved (~0 actionable drops); camp
  EXTRACTION (emails → dated events) is the open gap.
- **`/admin/digest-audit?key=…&user=…`** — kid-distribution + items grouped by
  kid. The at-a-glance attribution check.
- **`/admin/inspect-emails?key=…&user=…&sender=…&days=N`** — per-email state for
  "why is X missing/wrong." Before blaming the scan window, check here — the item
  may be captured but failing downstream.
- **`/admin/customer/<email>?key=…`** — full account dump (kids, grades, camp,
  pending_events, action_items, billing, settings). The fastest way to see a
  family's actual registered data (e.g. empty grades → the out-of-grade leak).
- **`/admin/judge/dry-run-live?key=…`** — the Judge would-do view (`?user=` /
  `?sample=N` / `&all=1`; `&execute=1` to actually hide). Read-only without
  `execute`.
- **Ground-truth digest:** `/admin/last-digest/<email>` (stored) or
  `/admin/send-digest/<email>?to=<addr>` (renders to one address, does NOT update
  history). **`/admin/render-digest` is NOT faithful** — it skips the `main.py`
  canonical assembly (Schoolwide grouping, Hidden box, grade guard, family-noise).
  The grade guard is render-only/unpersisted, so `pending_events` / `digest-audit`
  show STORED attribution, not what actually ships.
- **`/health`** — live commit SHA + DB status. Confirm pushed == live.

---

## 3) HOW TO WORK SOPHISTICATEDLY (this is the "creative" answer)

Eyeballing one item at a time is slow and misses the tail. Use the structure:

- **Fan out, then adversarially verify.** For the Judge would-hide review (and any
  defect hunt), don't review serially. Spawn parallel readers over the sample,
  then have independent skeptics try to REFUTE each "this is junk" / "this is
  fine" call. A finding survives only if the skeptics can't kill it. This is the
  difference between "looks right" and "is right." (You have the Workflow tool for
  exactly this — fan-out finders + adversarial verifiers + synthesis — and it's
  appropriate when Alix has opted into a bigger pass.)
- **Hunt by class, loop until dry.** When a defect is reported, ask "what's the
  class?" and sweep for siblings until a couple of passes turn up nothing new.
  One garbled title, one wrong-kid attribution, one leaked roundup → there are
  almost always more.
- **Diverse lenses on each item.** A digest item can fail on relevance, OR
  attribution, OR grade-fit, OR privacy, OR dedup. When you review the would-hide
  list, check ALL of these, not just marketing-vs-event.
- **Eval on real inboxes, not toy cases.** The founder's inbox + a camp-heavy
  account + a sports account + an empty-roster account cover most failure modes.
  Validate every change against real data before ramping.
- **Stage behind default-OFF flags; ramp; one-switch rollback.** Every quality
  change ships dark, proves out on real data, then ramps. Non-negotiable.
- **Verify before asserting.** Check `/health`, the DB, the real digest — or say
  "I don't know yet." Don't hand Alix an action that depends on something
  unconfirmed.

---

## 4) THE FASTEST PATH TO "BEST SHAPE" (suggested sequence)

1. **Finish the Judge go-live (handoff §3a).** Biggest single quality jump —
   removes junk fleet-wide. Gate = the would-hide content review. Do it first.
2. **Recognition + extraction sweep.** Run `/admin/gap-report` across a handful of
   real accounts → fix by class (display-name + body at recognition tiers;
   follow-every-link + login-wall body fallback for dates; party-invite → dated
   event). This is where the *missing real items* come back.
3. **Attribution hardening.** Ship the broadened "can't-be-the-subject" rule
   (covers the baby-on-a-teen-camp and out-of-grade cases) + resolve `0c62774`.
   Pair with the onboarding capture (kids/school/GRADE/co-parent required) so the
   guards actually have data to work with.
4. **Dedup / entity resolution (Radar resolver).** The durable cure for "one event
   → many rows." Larger effort; sequence after 1–3.
5. **Read-first polish.** Since nobody clicks, keep pushing value into the rendered
   email (actionable detail in-row, clear dates, the right item leading the
   subject line) and protect the byte-clip budget as you add content.

Each step is independently shippable and independently improves the digest. Don't
batch them into one mega-change — ship, verify on real data, ramp, repeat.

---

## 5) ⚠️ RADAR FAILED — do not revive it blindly (founder-reported)

**"Radar" was a large attempt to build the entity-resolution / dedup resolver
(the §1 class-4 durable cure). It was pursued ~June 10–22, 2026 and ULTIMATELY
FAILED / was abandoned.** The founder reports this directly. Treat it as a
cautionary precedent, NOT a path forward.

**Why this is a trap for a fresh session:** the repo is full of Radar *build*
artifacts that read as a promising, in-progress system — `radar_extract.py`,
`radar_export.py`, `radar_parity.py`, `radar_extract_shadow.py`,
`radar_dateless_proof.py`, `entity_store.py`, plus docs
(`docs/superpowers/plans/2026-06-10-radar-rebuild.md`,
`.../specs/2026-06-10-radar-architecture-design.md`,
`INTELLIGENCE_LAYER_REVIEW_2026-06-14.md`, `RADAR_*_2026-06-14/21.md`,
`ENTITY_DATE_RECONCILIATION_DESIGN_2026-06-22.md`). All of these are from the
optimistic BUILD phase. There is NO post-mortem doc. A new session reading the
repo would wrongly conclude Radar is the future.

**Related — verify before trusting:** the same family includes the
`ENTITY_STORE_SHADOW` write-hook and the semantic-reconcile / "Tier B" pass
(`SEMANTIC_RECONCILE_ENABLED`, founder-allowlisted, and noted HARD-DISABLED after
a 2026-06-07 incident). Their documented status may be stale too — **check the
live env flags + git before treating any of them as working.**

**Rule:** do not revive Radar, the entity store, or the semantic resolver without
first (a) getting the founder's account of *why* it failed, and (b) reconstructing
the failure from git history. The duplication problem is real and still wants a
durable fix — but Radar is evidence of how NOT to do it, not the answer. (Failure
reason: TBD — capture it here once known.)
