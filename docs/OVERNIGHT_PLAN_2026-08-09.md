# OVERNIGHT PLAN — 2026-08-09 (founder-approved order)

Written at the end of the 2026-08-08 session so any model (Opus or Sonnet, fresh
session) can execute without re-deriving context. Read `CLAUDE.md` first, then
this. The Roadmap rows named below carry the same content; if they disagree,
the Roadmap wins.

**Founder's standing style rules apply to every user-visible message:** report
only completions and asks, explain like she's 5, short sentences, no narration,
no em dashes.

## Hard rules for the whole run

- **Nothing flips ON overnight. Nothing deploys.** Deploys are manual
  (`autoDeploy: false`); merging to `main` ships nothing. Every new behavior
  sits behind a default-OFF flag with a stated sunset condition, byte-identical
  OFF **proven by a diff test, not claimed** (house precedent: a false
  byte-identical claim once hid 336 diffs).
- **Prod is touched only where this plan says so** (the async bench + reading
  admin JSON). This service is a single gunicorn worker; a synchronous heavy
  admin call takes the whole site down. That happened twice on 2026-08-08 (75s+
  bench call; a 4–5 min outage from `grade-rescue-sweep` at ~01:00 UTC while a
  customer scan ran concurrently). Use `/admin/activity-routing/bench` ONLY via
  its async start + `/admin/activity-routing/bench/status` poll (shipped
  2026-08-08, commit 3479980), prefer the 02:00–08:00 UTC quiet window, check
  `/health` is 200 before and after.
- **Agents work in isolated worktrees, commit locally on feature branches.**
  No `git stash`/`reset`/tree-wide `checkout --` in the shared checkout, ever.
  Merge to `main` only after the full triple check passes.
- **Do NOT wire the sender-kid binding aggregator** (standing blocker: its
  dry-run bound a mother's work correspondent to her 10-year-old).
- **Every merged change gets a Production Log row; every completed/named
  to-do updates the Roadmap** (tick Done / add rows). Both databases, no
  exceptions, before the run ends.
- Admin key: in Render env / founder's password manager. Never commit it.

## The triple check (applies to EVERY item before it's called ready)

1. **Tests**: full offline suite for the touched area + new tests; OFF-state
   byte-identity proven by test for any flag.
2. **Red-team** (`dn-redteam`): independent adversarial pass whose only job is
   to refute the change; must explicitly hunt cross-feature damage (the named
   hazards per item below, plus grade guards, judge keep-floors, dedup
   identity, LUP, family_noise).
3. **Principal** (`dn-principal`): final gate. Reviews the builder's work AND
   the red-team's conclusions. Nothing is "ready" until it passes.
4. **For attribution changes only, a fourth check**: the real-model bench
   (below). Tests passing alone is documented as insufficient for
   model-behavior changes (`_activity_routing_age_bound_enabled` docstring;
   SMS_DEDICATED_EXTRACTION_PROMPT precedent).

---

## Item 1 (P0) — the three promotion overrides that overrule the model

Roadmap row `3b74f2f9-9ec5-8121-b004-c3bc7e49743b`. Founder's top priority.

**The bug.** `claude_parser.py`: `_enforce_school_promotion` (~10295),
`_enforce_sender_history_routing` (~10425), `_enforce_activity_routing`
(~10543) — all called unconditionally in `run_post_extraction_pipeline`
(~5337–5357), no flag, live for 100% of users. Shared flaw: single keyword
match (activity word / school name / sender history) promotes an
Unknown/Family/blank item to a specific kid with zero age/audience check.
Bench-proven smoking gun (2026-08-08 run): raw model correctly returned
Unknown for "USTA 10 & Under tournament" for an 8th-grader; final output had
it promoted to the kid. The override defeated the model's correct judgment.

**Direction (founder-agreed, 2026-08-09): respect the model's abstention.**
A deliberate model "Unknown" is never overruled by a keyword match; promotion
may only fill genuinely blank/missing attribution. One shared gate used by all
three functions — NOT three separate patches, and NOT a new age-classifier
bolted onto each (that would be a patch on a patch). This is a de-patching
change: the model's judgment becomes authoritative.

**Design question the architect must answer first:** how does the pipeline
distinguish "model deliberately said Unknown" from "attribution field simply
absent/blank"? If the current parse output cannot distinguish them, that
distinction is the real work item — solve it (e.g. the age-bound clause's
explicit abstention marker) rather than approximating.

**Named hazard (red-team MUST clear before ship):** items no longer promoted
to a kid become Family/Unknown, and Family-attributed rows lose the
family_noise exemption (`family_filters.py` ~1413 gate). A real kid item could
then be silently HIDDEN downstream — the exact class in the
`kid_attribution_widening_hides` memory. The red-team must trace the full
downstream path of a newly-de-promoted item and prove it renders (or is
recoverably trayed), not silently dropped. If it can't be proven, the change
does not ship.

**Also verify:** interaction with `_kid_scope_set` sibling-dedup (a generic
Family label can defeat sibling disjointness), grade guards, judge floors.

**Flag:** one flag for the shared gate (suggest `PROMOTION_RESPECTS_ABSTENTION`
or similar), default OFF, read at call time, sunset: "retire once ON 2 clean
weeks + bench green; the old always-promote path has no other use."

## Item 2 (P1, same agent context) — shared-program items over-abstain

Roadmap row `3b74f2f9-9ec5-81ab-8164-da8f312b3047`.

**Why it's coupled to Item 1:** Item 1's fix increases abstention, which makes
this failure MORE common. The two ship together or not at all; the bench's
`shared_camp_all_campers_control` case is Item 1's acceptance test.

**The bug (raw-model level, bench-confirmed):** with ACTIVITY_ROUTING_AGE_BOUND
forced ON, a genuine all-campers email (Visiting Day / medication forms) from a
camp BOTH kids attend came back Family/Unknown — attributed to neither kid.
The age-bound clause judges each kid in isolation; nothing tells the model
"2+ registered kids share this provider and nothing narrows the item to one →
attribute to ALL of them."

**Mandatory first step, before writing any new rule (moratorium):** answer why
the existing live `SHARED_CAMP_FANOUT` flag is not covering this case. Read its
implementation and trace the bench specimen through it. The answer determines
whether the fix is a prompt-clause addition, a SHARED_CAMP_FANOUT repair, or
both. Do not assume.

**Fix shape (after that answer):** explicit shared-program fanout instruction
in the age-bound clause (or the fanout pass), preserving the founder's
2026-08-07 requirement #3: an all-campers item from a shared camp reaches
EVERY attending kid.

## The bench gate for Items 1+2 (the fourth check)

`activity_routing_bench.py` / `/admin/activity-routing/bench` (async; poll
`/status`). Extend it, don't replace it:

- Keep all 4 existing cases. The 2026-08-08 baseline run (flag ON, overrides
  live) was 1/4 PASS: `members_club_adult_programming` passed;
  `tennis_club_adult_mix` failed (10&U item promoted to the 8th-grader);
  `shared_camp_all_campers_control` failed both sub-checks;
  `named_kid_control` failed with an empty `all_extracted` despite correct
  `raw_before_guards` — investigate whether that's a harness defect or a real
  post-pipeline swallow before counting it for/against anything.
- Add must-still-promote specimens for `_enforce_school_promotion` and
  `_enforce_sender_history_routing` (genuine kid content that the shared gate
  must NOT break), and at least one must-not-promote specimen for each.
- Ship bar: with the new flag(s) forced ON, all cases pass, including the two
  named controls. With flags OFF, results match the 2026-08-08 baseline
  (proves OFF really is the status quo).
- Run it in the 02:00–08:00 UTC quiet window. Health-check 200 before
  starting; poll status; never call it synchronously.

## Item 3 (P2) — autofix marks its own damage invisibly

Task #12. `digest_autofix.py` trims a flagged title and appends `…`;
`eval/text_quality.py` `looks_truncated`/`has_hard_truncation_evidence` return
False on ellipsis-terminated strings (verified by direct execution 2026-08-07).
So the fixer's own damage is invisible to the detector meant to catch it.
Fix: the detectors treat a trailing `…` (and `...`) as truncation evidence.
Flag-gated (default OFF, sunset: pure bug fix, retire after 2 clean weeks ON),
tests for both detectors + the autofix round-trip. Watch for: this widens
detection, so the safety gate may flag MORE rows — red-team confirms that's
detection honesty, not a new hold-storm (check `/admin/digest-gate/held`
volume implications; AUTOFIX_TRUNCATION_HARD_ONLY is already ON in prod).

## Item 3.5 (NEW, founder-requested 2026-08-09) — prompt caching on the JUDGE only

Cost work, not quality work. Zero customer-visible change; identical answers,
fewer input tokens billed. Docs: https://platform.claude.com/docs/en/build-with-claude/prompt-caching

**Scoped to the judge deliberately.** Verified in-session 2026-08-09:

- **Judge = READY.** `judgment_layer.py:973` (real call, `caller` varies) and
  `:902` (the Haiku shadow) both already pass the rulebook via `system=`,
  separate from the per-row user message. That is exactly the cacheable-prefix
  shape. July telemetry: caller `judgment_layer` = 28,474 calls / 199M input
  tokens, ~2/3 of the AI bill, and the system prompt is near-identical on every
  one of them. This is where the money is.
- **Parser = NOT READY, do not attempt tonight.** `claude_parser.py:8197`
  (`parser_main`) passes NO `system=` at all — the ~9,500-line rulebook is
  concatenated into the single user message together with the family's email
  text, and TODAY'S DATE is printed at the top of that prompt (which would
  invalidate the cache daily even after a split). Making the parser cacheable
  means extracting the static rulebook into `system=` and moving the date into
  the per-call suffix: a real refactor of the highest-risk prompt in the
  product, requiring byte-identical output proof + a real-model bench. File it
  as its own Roadmap row; do not bundle it with a cost change.

**Build (judge only):** add `cache_control: {"type": "ephemeral"}` to the
trailing block of the `system` content for the judge call sites, behind a
default-OFF flag (suggest `JUDGE_PROMPT_CACHE_ENABLED`, read at call time,
sunset: "retire once ON 2 clean weeks with cache-hit telemetry healthy and
spend down; caching becomes unconditional"). `system=` must become the
structured list form (`[{"type":"text","text":...,"cache_control":...}]`)
rather than a bare string — verify the installed SDK version supports it.

**Verification (all three required):**
1. **Response identity**: the model's returned text must be unchanged with the
   flag ON vs OFF for the same input. Prove with a test, and spot-check against
   real rows in the quiet window.
2. **Cache telemetry**: log `usage.cache_creation_input_tokens` and
   `usage.cache_read_input_tokens` through the existing `claude_usage.log`
   path so hit rate is measurable, not assumed. A run with a near-zero hit rate
   means the prefix isn't stable — investigate rather than declare success.
3. **Prefix stability audit**: confirm nothing per-user, per-row, or
   time-varying (dates, counts, kid names) has leaked into the judge's
   `system=`. Any such value must move to the user message or caching silently
   never hits. `active_judge_prompt()` is the thing to read.

**Interaction to account for, do NOT double-count:** `JUDGE_VERDICT_CACHE_ENABLED`
(built, default OFF) skips the API call entirely for exact-input repeats.
Prompt caching reduces the cost of calls that DO happen. They stack, but the
savings estimate must model them together, and the verdict cache should be
considered for flipping first (it's strictly cheaper to skip a call than to
cache one).

**Estimate discipline:** do not publish a savings number from arithmetic alone.
Report measured cache-hit rate and measured token deltas from a real run.

### Item 3.5a — MEASURE THE SPEND FIRST (do this BEFORE any caching work)

Founder is seeing high Anthropic bills and does not know how much is the
PRODUCT vs her own Claude Code sessions. Answer the product half with data.

**Do this in the 02:00–08:00 UTC quiet window. `/admin` is a heavy full-page
render — the same class of call that took the site down for ~5 minutes on
2026-08-08. Health-check 200 before and after; if it 502s, back off and report
that rather than retrying in a loop.**

Preferred: read `db.get_claude_spend_rollup(days=7)` (database.py:8959) and
price it with the `PRICE_PER_MTOK` table at web_server.py:~23019 (Opus 4.7
15/75, Sonnet 4.6 3/15, Haiku 4.5 1/5 per MTok in/out). If a lightweight JSON
path doesn't exist, ADD a small read-only `/admin/claude-spend?key=...&days=N`
endpoint returning the priced rollup as JSON — it is a single GROUP BY over
`claude_calls`, cheap, and it removes the need to ever load the full admin
page for this question again. Flag-free (read-only admin diagnostic), but
gate on ADMIN_KEY fail-closed like every other admin route.

**Report, per caller, over 7 and 30 days:** calls, input tokens, output
tokens, computed $. Then split the judge specifically into:
- `judgment_layer` — the REAL sweep calls. These do customer-visible work:
  `judge_sweep.py:507/510` calls `mark_event_hidden/mark_action_hidden` with
  reason `judge_relevance`. Confirmed hiding at least 125 events.
- `judgment_layer.shadow` — the Haiku comparison shadow. **Answer discarded by
  design.** Pure measurement cost.
- `judgment_layer.enrich` — classify what this actually is before judging it.
- Plus: the render-time consumer runs shadow-only (`JUDGE_RENDER_SHADOW` on),
  so those calls also pay full price for an answer that never reaches a
  customer. Quantify them.

**The question to answer in plain language for the founder:** what fraction of
the AI bill buys customer-visible behavior, and what fraction buys information
we have not yet acted on? A shadow that has run for weeks with no decision is a
subscription, and switching it off may beat caching it. Do not assume the
answer — measure, then recommend.

**Only after that measurement**: decide the order of (a) flipping
`JUDGE_VERDICT_CACHE_ENABLED` (skips repeat calls entirely — strictly cheaper
than caching one), (b) turning off any shadow whose question is already
answered, (c) prompt caching per item 3.5. Cheapest wins first.

**Also report, so the founder can split her bill:** the product's measured
7-day and 30-day spend. Claude Code / agent-session spend is NOT visible from
inside this repo and must not be guessed at — say so explicitly and point her
at the Anthropic console, noting that a steady daily baseline is the product
and spikes track her working sessions.

## Item 4 — grader review + merge (work already done, checking only)

Branch `feat/census-grader`, commit `576c8af`, in worktree
`.claude/worktrees/agent-abdeade86450c6172` (75 tests verified passing by the
main session). Principal review against the B1 spec (Roadmap row
`3b24f2f9-9ec5-81b8`), with attention to the builder's four self-reported
items: (1) it reused sim_september's grade pass + aggregate instead of the
class-audit scorer (verify that was right); (2) tray_json not surfaced —
delivered-but-trayed grades as a full miss, tray_rate reads 0 (accept as
honest-harsh, note as follow-up); (3) scan_dispositions windowing on
scanned_at (accept, ≤1 day skew); (4) A-7 uncertainty accounting present.
If it passes: merge to main (ships nothing — no production caller), Production
Log row, tick nothing on Roadmap yet (Phase 3 repoint is a separate row and is
NOT tonight). If it fails: send findings back to a builder agent, re-review.

## NOT tonight

- **Model switch / Sonnet 5 comparison.** Needs the grader merged AND a
  founder go with its own budget (~$150–250/run). Sequence: grader baseline on
  4.6 first, comparison second, decision third.
- **Phase 3 weekly_number repoint** (depends on merged grader + its own flag).
- **Retroactivity execute.** The 02:17 UTC preview (scheduled cron in the
  prior session) produces numbers; the un-hide EXECUTE waits for the founder's
  explicit yes on those numbers. If this run sees the preview results, include
  them in the morning summary; do not execute.
- Anything touching the sender-kid aggregator.

## Morning deliverable

One message, founder-style (ELI5, short): what's ready with the bench verdict,
what failed review and why, the retro preview numbers if they landed, and the
exact flip steps (env var names, one line each) for anything ready — each
reversible in one env change. Plus both Notion databases updated.
