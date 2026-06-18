# The Radar — a new architecture for the DailyNest digest

_2026-06-10 · branch `feature/digest-rebuild` · status: DESIGN, awaiting founder approval_

## Why a new architecture (the diagnosis)

The production log shows ~100 shipped fixes between May 29 and June 9, and the defect
audits catalog 56 distinct failure classes. Reviewing the codebase end-to-end, those 56
classes collapse into five structural causes. Patches can't converge because every patch
treats a symptom of one of these:

1. **The two-bin split.** `claude_parser` irreversibly decides at parse time whether a
   real-world thing is an "event" (`pending_events`) or a "to-do" (`action_items`). The
   two bins have different schemas, different dedup rules, different render sections, and
   different row renderers. Half the catalog (duplicates, splits, party invites stored as
   dateless to-dos, nested logistics hidden on action rows, undated items rendering
   nowhere) traces to one thing landing in the wrong bin or both bins.

2. **No entity identity.** The unit of work is the email and the row, not the real-world
   event. "Daniel's party" arriving as invite + reminder + calendar-accept + RSVP-thanks
   becomes 4 rows, and 9+ separate string-fuzzy dedup passes (parser ×5, DB write-time
   ×2, consolidation, render ×4) try to undo that after the fact, each with its own
   threshold (40%, 50%, 60%, 75%) and its own over-merge/over-drop incidents (Gabe/Celina
   P0, stale-today P0).

3. **Render-time truth divergence.** ~15 render-only filters (stale-today, LUP, grade
   guard, family-noise, byte cap, clustering, bring-nesting, caps…) run between the DB
   and the HTML. What ships ≠ what's stored, so debugging any miss requires mentally
   re-running a 700-line method, and every new filter is a new silent-drop risk. The
   render layer is where "fixes" go to cause the next P0.

4. **Leaky, unauditable capture.** 24h scan window with no recovery for missed windows;
   classifier drops are not logged, so a silent drop is only discoverable by a forensic
   gap-report rebuild; forwards aren't unwrapped; `processed_emails` isn't a real dedup
   gate, so re-scans re-extract and create date-drifted duplicates.

5. **Camp/party content is a bolt-on.** The value-prop content for summer (camp guides,
   linked PDFs, .docx, Paperless Post pages) lives OUTSIDE the email body, but content
   fetching is implemented as special-case recovery passes (`recover_camp_dates`,
   camp link-reader, party recovery) that fire only when brittle gates match
   (`_match_camp` substring, 6-platform party list), instead of being the normal path.

**The conclusion is not "rewrite everything."** Three recently shipped founder-only
features — Tier B semantic reconcile + `reconcile_guard` (the never-drop guard),
`date_provenance` (never show an invented date), and the eval harness — are already the
embryo of the right system. The rebuild promotes them from patches to load-bearing walls.

## The model: one Radar, four stages

Alix's own framing is the design: **collapse events + to-dos into ONE list of "things on
your radar."** An item is dated, deadline-dated, or dateless — that's a property, not a
table. Logistics nest under their parent. The digest is a *projection* of the radar, not
a fresh computation.

```
Gmail ──▶ 1 CAPTURE ──▶ 2 UNDERSTAND ──▶ 3 RESOLVE ──▶ 4 BRIEF
          every email     one extraction    entity         pure projection
          + its linked    per document,     resolution     of the radar
          docs, drops     ONE item shape,   into durable   into the email
          logged          provenance spans  radar items
```

### Data model (new tables; old tables stay during migration)

**`radar_items`** — the durable entity, one row per real-world thing on the family's radar.
- `item_id`, `household_id`, `user_id`
- `kind`: `dated` (party, picture day, first day of camp) | `deadline` (form due 6/12) |
  `dateless` (RSVP when you can, ongoing)
- `title`, `date`, `time`, `end_date`, `kids` (JSON list — multi-kid is first-class)
- `facets` (JSON list of nested logistics: "wear Knicks gear", "no siblings",
  "bus pickup 8:05" — each with its own provenance ref)
- `status`: `active` | `done` | `dismissed` | `hidden(reason)` — user verbs act on the
  ENTITY id, so dismiss can never bury an unrelated item and done can never resurrect
- `category` (school / camp / sports / party / medical …), `created_at`, `updated_at`

> **Spans are internal provenance, never rendered.** The digest always shows a
> SUMMARY written from the email's full context — never copy-pasted source text.
> The verbatim span is a behind-the-scenes receipt with exactly two jobs: (1) a fact
> with no receipt doesn't ship (kills invented dates), and (2) when something's wrong,
> the receipt shows in seconds which sentence the system misread. (Founder-confirmed
> 2026-06-10: summarize for the reader, keep receipts for the system.)

**`observations`** — immutable provenance. One row per extraction from one document.
- `obs_id`, `source_email_id`, `doc_ref` (body | attachment name | fetched URL),
  `extracted` (the raw item JSON), `spans` (verbatim text grounding each date/fact),
  `parse_version`, `created_at`
- A radar item is a **cluster of observations**. Resolution links `obs → item`; nothing
  is ever deleted or overwritten, so every merge is reversible and every fact traceable
  to the exact sentence it came from.

**`resolution_log`** — every link/merge/nest decision with confidence + guard verdicts.
This is what makes the system debuggable in minutes instead of hours: "why is this row
here / merged / dated 6/22?" is a SELECT, not a forensic reconstruction.

**`capture_log`** — every email seen in the window with its verdict (`captured` |
`dropped(tier, reason)`). The gap-report stops being a rebuild-the-world tool and becomes
a query.

### Invariants (the contract every stage must keep)

1. **Never destroy.** Resolution only links; user-facing removal is a status change with
   a recovery surface (the Hidden page pattern already shipped).
2. **Never invent.** A rendered date must trace to a provenance span
   (`date_provenance` generalized from a founder-only guard to a schema rule).
3. **Never silently drop.** Every capture drop is logged with a reason; the renderer may
   trim only behind a "+N more" signpost (the never-clip cap pattern already shipped).
4. **Merges obey the guard.** `reconcile_guard.distinctive_conflict` + whole-pass
   rollback (already built and proven on real data) gate every resolver decision.
5. **The renderer computes nothing semantic.** One row component; sort, cap, present.
   If the digest is wrong, the radar is wrong — one place to look.
6. **Group, don't collapse, distinct things (founder rule, 2026-06-11).** Collapsing
   to one row is permitted ONLY for the one-thing shape: a single anchor plus its
   restatements/logistics. A pile of DISTINCT events (a newsletter listing 10
   different things) renders as a source-group banner + every event as its own full
   row with its own affordances. Hiding distinct events inside a sub-line list is
   the silent-drop sin wearing a fold costume. The shared classifier is
   `logistics_grouping.classify_same_source_bucket` — one implementation for both
   engines, never forked.
7. **One real-world event = one row, attributed to the kids it applies to (founder rule,
   2026-06-18).** When observations describe the SAME event — same date + same
   activity/program/source, differing ONLY by which kid — they resolve to ONE item whose
   `kids` is the union (multi-kid is first-class; `kids` is already a list). This rides on
   the SAME guard as #4, no new merge logic: `reconcile_guard.distinctive_conflict` merges
   "Jack's Flex-6" + "Lucie's Flex-6" (same camp/date/session) and REFUSES "Jack's soccer" +
   "Lucie's ballet" the same day (different activity = distinctive conflict). The brief (pure
   projection) LABELS by who it concerns (founder update 2026-06-18): **NAME the specific
   kid(s) whenever the system knows which** — one, a subset, or all: "Jack", "Jack & Lucie",
   "Jack, Lucie & Maya". Naming is the default. **No kid label (no pill)** for a household/
   parent-level item (tuition, parent social, gala) OR when it genuinely can't tell — the title
   carries it. **"Family" is RETIRED** as the catch-all; keep an "Everyone" shorthand only as an
   optional nicety for 4+ kid households where naming all is unwieldy. The hard invariant: **a
   pill ALWAYS means "these exact kids"; a missing pill means "read the title"** — no overloaded
   labels. **Title quality (founder rule 2026-06-18):** every event title leads with its full
   program/activity name + what's happening — "Elite NYC Gymnastics: session ends", "Camp Ramapo:
   theme day", "Twinkle Toes Ballet: last class" — never a bare "Session ends" / "Theme Day".
   (Rendered with a clean separator, never an em-dash, per the no-em-dash house rule.) The unit is
   the ACTIVITY/PROGRAM, NOT the word "camp": some programs are 1–3 week activities, so use the
   real name + span — don't assume "camp = whole summer"; the multi-kid / shared-program merge
   keys on the activity, not on "camp". An info-only restatement of the same event ("Camp season
   dates") nests as a detail under the merged event (same nest-logistics as #6 / case_0028 /
   case_0031), not its own row. This is ONE general rule — event → kid-set → label — in the resolver + brief. An
   `if camp == "Ramapo"` / `if schoolwide` branch is a symptom-patch and is rejected; camp and
   schoolwide are the SAME rule, not two cases. **Dependency:** rides on attribution being
   right (the engine must know which kids an event applies to), so it sequences WITH the
   soak-locked kid-bindings-into-attribution work, NOT as a standalone render fix. The
   collapse/nest facet is already golden (case_0028, case_0031); the labeling facets are golden
   case_0033 (a SUBSET of a 3-kid household renders the NAMES, not the retired "Family") and
   case_0034 (a household/parent-level item renders NO pill — the title carries it).

### Stage 1 — Capture (recall-first)

- **Window:** 72h with `processed_emails` as a true dedup gate keyed by
  `(gmail_id, parse_version)` — re-scans are free, deliberate re-extraction (after a
  parser upgrade) is a version bump, and date-drift duplicates die at the source.
- **Classifier:** keep the cheap tier cascade but invert its bias: its only job is
  "could this concern the family's kids?" — when unsure, capture (Understand is the
  precision layer; capturing junk costs one cheap extraction, dropping a permission slip
  costs the product's promise). Every drop logged.
- **Document assembly:** an email's document = body + every content attachment (PDF,
  .docx, .ics) + every fetched content link (the "check every link for dates" rule).
  This is THE path, not the camp path — it's how camp guides, Paperless Post pages, and
  newsletters-with-linked-calendars all get read. Existing fetchers (pypdf, docx reader,
  link-reader, date_reader) are reused as-is.
- **Forwards:** unwrap `Fwd:` headers so a parent forwarding a school email is treated as
  a strong capture signal, not a duplicate or a drop.

### Stage 2 — Understand (one shape, with receipts)

One Claude extraction per document → observations in the single item shape. Key changes
from today's parser:
- **No bin decision.** "RSVP for Benny's party by Friday" is one item: kind=`deadline`,
  parent-party facet attached. "Open the invitation" with no date is kind=`dateless`.
- **Spans required.** Every date/fact carries the verbatim source text. The hallucination
  verifier stops being a separate pass — groundedness is checkable mechanically.
- **Specializations become few-shot prompts, not code paths.** Camp guides, party
  platforms, newsletters, schedule-change threads are prompt variants over the same
  output shape. `recover_camp_dates` and party recovery logic fold in as the camp/party
  prompt content; their deterministic date parsing (date_reader) stays as a backstop
  validator on the spans.

### Stage 3 — Resolve (the heart; entity resolution done once, persisted)

For each new observation batch:
1. **Deterministic pre-pass** (cheap, no LLM): exact `(kid, date, normalized-title)` and
   same-thread matches attach immediately.
2. **LLM resolver** (the proven Tier B pattern): proposes `attach-to-item` /
   `new-item` / `nest-under` by opaque IDs only — it never rewrites content.
3. **Guard layer** (already built): distinctive-conflict refusal (honorees, session
   numbers, begins-vs-ends), confidence floor, same-kid-or-family, time-window, and the
   belt-and-suspenders whole-pass rollback if any named party would vanish.
4. **Reschedule semantics:** a reschedule-signal observation moves the item's date; both
   dates stay in the observation history (kills the re-scan drift class and the
   "stale pre-reschedule twin" class without any render filter).

Cost: the Tier B pass already runs on compact ID handles for pennies per user per day;
the resolver is the same call shape.

### Stage 4 — Brief (a dumb, beautiful projection)

Sections: **Today · Tomorrow · Rest of this week · Coming up · On your plate (dateless)
· Hidden (one-line + review page)**. Facets render nested under their parent — one row
component for all kinds, so the event-row/action-row divergence (the bug class that
re-killed Tier B on 6/9) is structurally impossible. Renderer responsibilities: sort,
byte-cap with signpost, brand presentation. Nothing else. Today's 15 render filters are
each retired only when the eval harness proves the radar makes them redundant.

### How the failure catalog dies (spot checks)

| Failure class (from audits) | What kills it |
|---|---|
| One appointment → 3+ rows; cross-email dups; re-scan drift | Resolve: one persisted entity, observations attach |
| Gabe/Celina over-merge | Guard invariants on every resolver decision (built, proven) |
| Party invites never become events | Capture fetches the invite page; Understand emits one dated item; no bin to mis-file into |
| Undated to-dos render nowhere; deadline items stop reappearing | `dateless`/`deadline` are first-class kinds with a permanent shelf |
| Dismiss buries unrelated items; hidden items creep back | Verbs act on entity IDs, persisted status |
| Stale-today drops real same-day parties (P0) | No render-time stale filter exists; Today = items dated today |
| Camp dates invisible (linked PDF/.docx/guide) | Document assembly is the standard path |
| .com camp/school senders silently dropped | Recall-biased capture + every drop logged + audit query |
| Nested logistics hidden by row type | One row component |
| Invented dates (Ramapo Jun 22/29) | Span-required schema rule |

## Approaches considered

**A. Strangler rebuild around the Radar (RECOMMENDED).** Build the new spine stage by
stage behind the existing system, shadow-first on real data, ramping founder → friendlies
→ fleet with kill switches. Customers never experience a dark period; every proven
founder-only feature graduates instead of being thrown away; each phase independently
reduces bugs even if the next phase slips.

**B. Big-bang parallel rewrite.** A clean new pipeline, swapped in when eval-green.
Rejected: no staging environment, one gunicorn worker, live paying customers, and the
digest is coupled to households/billing/settings/scheduler — the cutover risk and the
long period of zero visible improvement are exactly wrong for a solo founder mid-camp
season.

**C. Keep the architecture, graduate QA to a pre-send gate.** Cheapest short-term.
Rejected as a destination: the audits show the bug classes are structural (two bins, no
entity identity, render-time truth). A gate catches more bugs without reducing their
production rate — it institutionalizes the treadmill. (Pieces of C — spot-check, golden
set — are kept as the safety net for A.)

## Delivery plan (eval-first, twin-track preserved)

Every phase follows the same ship gate: **golden set green → shadow diff clean on the 7
friendly accounts' real data → live verification on Alix's actual sent digest → ramp
behind a kill switch.** The current system keeps running and keeps receiving short-term
fixes throughout; nothing ships on a confident guess.

- **Phase 0 — Foundation (no behavior change).** Radar tables + capture/resolution logs +
  the structured-export seam in `main.py` the eval harness needs + a shadow-diff tool
  (radar projection vs. actually-shipped digest, per account). Merge the eval harness
  branch; seed golden cases from the 56-class catalog (failure classes become permanent
  regression tests).
- **Phase 1 — Resolve.** Feed today's existing parser output into the resolver as
  observations; radar builds in shadow for all users. When diffs are clean, the founder's
  digest reads from the radar. Highest leverage first: this kills the duplicate/split/
  merge family that dominates the production log, and it's the direct continuation of
  Tier B + the guard.
- **Phase 2 — Brief.** New projection renderer (one row component) reads the radar.
  Founder → friendlies → fleet. Retire render filters one at a time as eval proves each
  redundant; the 700-line method shrinks instead of growing.
- **Phase 3 — Understand.** Single-shape extraction with spans replaces the two-bin
  parser output; a compat shim keeps writing the legacy tables until Phase 2 is fully
  ramped. Camp/party specializations fold into prompts.
- **Phase 4 — Capture.** Recall-biased cascade + drop log + 72h window with true dedup +
  forward unwrapping + universal document assembly. (Parts already exist: camp
  force-include tier, link-reader, learned-marketing; they get unified, not rewritten.)

Phases 1–2 are where the daily-visible pain lives and where camp season is won (the camp
readers already extract; resolve + brief is what makes the results show up clean).
Phase ordering is intentionally reversible — if camp capture misses dominate after
Phase 1 ships, Phase 4's window+logging work can be pulled forward; it's independent.

## Risks & mitigations

- **LLM resolver cost/latency at fleet scale** — compact ID-handle calls (proven cheap);
  deterministic pre-pass handles the easy majority; per-household batching.
- **Shadow mode reads real customer data** — read-only, results to untracked `scratch/`,
  never committed (standing rule).
- **SQLite single-writer** — observations/resolution writes happen inside the existing
  per-user digest run (same lock pattern as today); no new concurrent writer.
- **Migration limbo (two sources of truth)** — the compat shim writes both stores until
  a phase fully ramps; the shadow-diff tool is precisely the limbo detector.
- **Another engineer pushes to `main`** — rebuild lives on `feature/digest-rebuild`;
  rebase before each phase ships; short-term fixes continue to land on `main` directly.

## Out of scope (explicitly)

- No framework/db migration (Flask + SQLite stay), no staging environment, no CMS.
- Briefing/Chief-of-Staff, LUP, drips, billing, household pairing: untouched.
- The deprecated v2 dashboard/digest layouts: untouched.

## Open items for Alix

1. **Rotate the ADMIN_KEY** (it was pasted into chat — compromised). Render env on the
   web service + all cron services, same value everywhere.
2. Approve this design (or mark up what to change) before implementation planning starts.
