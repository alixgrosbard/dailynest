# Digest Quality — Macro Diagnosis & Staged Plan (2026-06-07)

Senior-team multi-agent review (5 stage audits + architect synthesis + adversarial review).
Trigger: founder graded the digest a 'C'; headline miss = Jack's 1S Update; spot-check across 5 accounts.

## ARCHITECT SYNTHESIS

I have everything I need. The audits are accurate, and I've confirmed the current pipeline order in `main.py`: verify_extractions (fail-open) → school routing → event consolidation → semantic_reconciliation (gated by `live_enabled`, not hard-disabled as the prompt claimed — it's allowlist-gated). Here's my synthesis.

---

# DailyNest Digest Quality: Macro Diagnosis & Principled Redesign

*Senior architect synthesis of 5 stage audits + the 2026-06-07 ground-truth failures*

---

## PART 1 — THE MACRO DIAGNOSIS (for the founder, in plain terms)

Five engineers looked at five different parts of the pipeline. They found different symptoms, but the symptoms trace back to the **same handful of root causes**. The digest is a "C" not because of one broken thing — it's because the system was built to *catch and filter bad output* rather than to *read email well in the first place*. Here are the real causes.

### Root cause 1 — We read every email the same way. There is no notion of "what kind of email is this."

A weekly note from Jack's teacher, a camp bus confirmation, a Pottery Barn Kids sale, and a birthday Evite all go through the *exact same* extraction. The system only ever asks one question: "is this about a kid, yes or no?" It never asks "is this a **weekly class update** (read it thoroughly, it has a recap + a reminder for Monday + important dates), or a **transactional confirmation** (one fact), or **marketing** (probably nothing)?"

This is the direct cause of the **headline miss on Jack's "1S Update."** That email has three parts — a recap, "Important for Monday: send a reusable bag," and "Important Dates: 6/9 last day, ~11:30 dismissal." Because nothing told the reader "this is a structured teacher newsletter, mine every section," the model grabbed the one casual sentence that stuck out ("find a safe place for the math packet") and stopped. The two things that actually mattered were never extracted. They don't get *filtered out* — **they never exist.** No filter, no log, no recovery path can save an item that was never read.

A teacher's weekly update is the single most valuable email type DailyNest handles, and it is the one we read *least* carefully, because it doesn't look like a tidy permission slip.

### Root cause 2 — We extract greedily, with no editorial judgment about what matters most.

The extraction prompt tells the model to "extract every dated bullet." It never tells the model to **first decide what the 1–3 most important things in this email are.** So when a long email has one obvious item and two buried important ones, the model returns the obvious one and feels done. There's no triage step that says "the parent needs to know about Monday's bag and the last day of school — make sure those survive."

Greedy-but-unprioritized extraction is also *why items are vague.* The model emits a thin "Update" or "Bring a dollar or two" because nothing forces it to ask "would a parent reading only this line know what to do?" The quality rules exist in the prompt but they're advisory and buried, not a gate.

### Root cause 3 — Dates and event-vs-task typing are *trusted to the model* with the one real safety check turned off.

There are three failures here and they share a cause: **nothing deterministically checks the model's date and type claims against the source email.**

- **Wrong dates** ("Ramapo bus under Tomorrow" when camp starts 6/29; "June 15"): the system relies on the model to anchor relative phrases ("Monday," "tomorrow") to the email's *send date.* When it slips, the wrong future date sails through — because **the one guard built to catch exactly this (`date_provenance.py`, which checks that a date actually appears in the source text) was hard-disabled this morning** as a panic move during the P0. I confirmed it: line 90 is `return False` unconditionally. So today, *every* guessed date is unchecked.
- **Event-vs-todo** (a 3pm event shown as a to-do): there's no rule that says "time + place + future date = event, always." So a casually-worded event becomes an "RSVP" task.
- These are the hard bar — *never show a guessed date* — being violated because the guard is off and there's no second check.

### Root cause 4 — Kid routing can demote but cannot promote. When in doubt it dumps to "Family," and "Family" never gets corrected.

The "Fieldston Middle → all kids" error is structural, not a model whim. The routing validators are built to **demote** a wrongly-confident attribution back to "Family" (the safe default), but there is **no path to promote** a "Family" item to the one kid it obviously belongs to. I confirmed the promote path exists in code (line 1730) but is gated **OFF**. So once an email lands as "Family," even when the body says "Fieldston Middle" and only Eddie is at Fieldston, nothing ever narrows it. The logic is one-directional by design, and that design is the bug.

### Root cause 5 — We filter at the wrong end, and the filters are load-bearing and fragile.

This is the cause behind both "noise included" *and* today's P0 (real events silently dropped). DailyNest tries to fix quality at **render time** — at the very end, with heuristics that look at the *digest output* ("hide if it looks past/stale/marketing") rather than the *email content.* Two consequences:

1. **Noise gets in** because marketing suppression runs *before* the model reads the email (pre-AI tiers), so anything mentioning a kid's name slips past, and there's no late content-aware noise check.
2. **Real items get dropped** because render filters are tuned to output shape, not truth — and when you tighten them to catch junk, they collateral-damage real events (Gabe/Celina's birthdays). Then the panic response is to disable a *different* safety guard (date provenance), which makes dates worse. It's a whack-a-mole between two filters that were never the right place to make these decisions.

The lesson the founder already drew is exactly right: **the render/filter path is fragile; fix editorial quality at extraction, don't pile on render heuristics.**

**In one sentence:** the digest is a "C" because the system was architected to *filter a firehose* instead of to *read each email like an editor would* — typeless reading, greedy un-prioritized extraction, an unenforced/disabled truth-check on dates, one-way kid routing, and quality decisions made at the wrong (render) end.

---

## PART 2 — THE REDESIGN PRINCIPLE (how email review *should* work)

**Core shift: from "scan-and-filter" to "classify-then-read-like-an-editor."** Every email gets *typed first*, then read with a type-appropriate lens, then held to a single explicit quality bar per row, with truth-checks (date provenance, kid routing) as deterministic gates — not model goodwill.

### The end-to-end flow it should follow

**Stage A — Type the email (new, cheap, before extraction).**
Classification stops being binary ("kid-related y/n") and gains an `email_type` field:
`school_newsletter` / `class_update` · `transactional_confirmation` · `marketing` · `personal_invite` · `logistics/admin` · `other`. Type is computed from cheap signals (sender domain matches a registered school; subject contains "update/newsletter/recap"; `noreply@`/`confirm@` prefixes; invitation-platform domains). Type is *passed into the parser* and drives which reading lens applies.

**Stage B — Read with a type-appropriate editorial lens.**
- For `class_update` / `school_newsletter`: **always exhaustive, never sampled.** Explicitly mine structured sections — "Important for [weekday]" → dated action; "Important Dates:" / "Reminders:" / "Upcoming:" → events. This is the fix for the 1S Update.
- For `transactional_confirmation`: extract the one fact (the dated event), suppress the boilerplate.
- For `personal_invite`: date-in-body first (it's an event), RSVP-task only as fallback.
- For `marketing`: extract *if* it contains a real dated kid event (an Evite-style party), otherwise route to a visible "hidden marketing" bucket — **never silently dropped.**

**Stage C — Editorial triage inside extraction.**
Before listing everything, the model names **the 1–3 things the parent must not miss**, with a one-line reason, then guarantees those survive into the output. Low-value items can still appear, but the must-haves are protected from downstream trimming.

**Stage D — Deterministic truth gates (not model trust).**
- **Date provenance ON:** every extracted date must be grounded in the source text (explicit date, or a relative phrase anchored to the email's send date within a sane window). Ungrounded date → null the date (keep the item, surface it as "date unconfirmed — see email"), never show a guessed date.
- **Event-vs-task typing rule:** time + location + future date ⇒ event, always.
- **Kid routing, both directions:** demote *and* promote. If an item is "Family" but the body names a school that uniquely matches one registered kid, promote to that kid. If it names a school where 2+ kids are enrolled with no kid/grade signal, stay "Family."

**Stage E — Curation, visibly.**
Render filters do *curation only* (hide things that already happened, de-dupe), never *truth enforcement*. Anything hidden is **counted and recoverable in the email body itself** ("We set aside 2 items — see them"), because the digest is read-mostly and value/recovery must live inside the email, not behind a settings page.

### THE QUALITY BAR FOR ONE DIGEST ROW (the editorial contract)

A digest row ships only if **all** of these hold. This is the gate every stage serves.

1. **Sourced.** Every date/time is grounded in the source email. No guessed dates. If undated, it says so honestly rather than inventing.
2. **Self-sufficient.** A parent reading *only the title + one subtitle line* knows the what, the when (or that it's undated), and what to do. No "Update," no bare "Bring a dollar." (Read-mostly: the answer is in the text, not behind "See email.")
3. **Correctly typed.** Events with a time/place render as events; obligations render as tasks. Never an event shown as "RSVP."
4. **Correctly routed.** Attributed to the right single kid when the email identifies one; "Family" only when genuinely shared/ambiguous — never broadcast-to-all when the body names one kid's school.
5. **Earned its place.** It's something the parent didn't sign up to *not* know — not marketing, not an automated receipt, not noise.
6. **Never silently lost.** If the system set it aside, that's visible and one tap recoverable from inside the digest.

---

## PART 3 — THE STAGED PLAN

Ordered lowest-risk / highest-value first. Each stage is independently shippable and verifiable. **(E)** = editorial (prompt/extraction, no schema change). **(S)** = structural (code/data). Every stage respects the hard bars (never silently drop, never guess a date) and the "don't pile on render heuristics" lesson — net render filters get *simpler*, not more complex.

### Stage 0 — Stop the bleeding (today, hours) **(S, tiny)**
- **Re-enable date provenance behind monitoring.** Remove the unconditional `return False` at `date_provenance.py:90`; restore the env-flag + allowlist gate it already had. Turn it on for the founder + the 5 audited accounts first, with logging of every nulled date. The P0 that triggered the kill was a *stale-today render filter* (Gabe/Celina), which was separately fixed (distinctive-token guard) — provenance is orthogonal and safe to run alongside it. **Verify:** Ramapo/June-15 guessed dates disappear from the founder digest; nulled-date count stays under ~5%/run.
- **Fix the relative-date anchor plumbing.** Confirm the parser actually receives the email's `Date` header (not a metadata snippet); log a warning when it's missing. This is the root of "anchored to today instead of send date." **Verify:** logs show Date present on every parsed email.

*Lowest risk because both are guards against guessing — they can only make dates more honest, never invent.*

### Stage 1 — Teacher/class-update reading (the headline fix) **(E, then small S)**
- **(E)** Add explicit extraction rules + 3–5 worked examples for **structured teacher emails**: "Important for [weekday]" → dated action; "Important Dates/Reminders/Upcoming" → events; recap → class_life. State that a class update with a recap *and* dated items yields **both**.
- **(S)** Lower the exhaustive-pass trigger: route **any email from a registered kid's school domain** to thorough extraction regardless of length/date-count (today it needs ≥2000 chars *and* ≥5 dates — Jack's email failed both). Keep sampling only for unknown bulk senders.
- **Verify on the real corpus:** re-run the 1S Update + 10 teacher emails from the audited batch; confirm "reusable bag Monday" and "last day 6/9 ~11:30" both extract. This is a regression test, pinned.

### Stage 2 — Editorial triage + quality bar enforcement **(E)**
- **(E)** Add a triage step: model names the 1–3 must-know items first, then extracts. Make the title/task quality rule a **near-gate**: "if you cannot name the object + recipient/when, prefer omitting over emitting a vague row." Expand worked vague→concrete examples for school life.
- **Verify:** founder re-grades the 5 accounts; vague-row count drops; no must-know item missing.

### Stage 3 — Deterministic typing + kid-promotion gates **(S, small each)**
- **(S)** **Event-vs-task rule + validator:** time+location+future-date ⇒ event. A task carrying a clock-time gets flagged for review, not silently emitted as a to-do.
- **(S)** **Turn on kid *promotion*** (the path already exists, gated off): "Family" + body names a school matching exactly one registered kid ⇒ promote to that kid; 2+ matches ⇒ stay Family. Use exact/substring school match, log every reroute. This is the Fieldston fix.
- **Verify:** Fieldston item routes to Eddie only; shared-school items stay Family; reroute log is auditable.

### Stage 4 — Move noise control downstream + make hiding visible **(S, medium)**
- **(S)** Stop *silently* suppressing marketing pre-AI. Let suspect emails reach extraction, tag `likely_marketing`/`likely_noise`, and **hide visibly** with an in-email "we set aside N items — see them" line + one-tap recovery (the read-mostly + recoverability bars). Keep cheap sender-only pre-filters, but they tag, they don't delete.
- **(S)** Simplify render filters back to *curation only* (already-happened, de-dupe). Remove truth-enforcement from render. This is the explicit "don't pile on render heuristics" payoff — the render path gets *less* load-bearing.
- **Verify:** no real item lost across 30 days of replayed founder digests; noise rows drop; every hidden item recoverable from the email.

### Stage 5 — Type-aware foundation, full **(S, larger — only after 1–4 prove out)**
- **(S)** Promote `email_type` from a logged signal to a first-class routing field that selects the reading lens per type across the board. By now types 1–4 have *proven* the lens approach on the highest-value type; this generalizes it.

**Deferred (don't rush):** re-enabling semantic_reconciliation broadly (it's allowlist-gated, not the bottleneck); `.ics`/linked-PDF date extraction; the scan-window recall gap. These are real but orthogonal to the "C."

---

## PART 4 — WHAT NOT TO DO / OPEN QUESTIONS FOR THE FOUNDER

### Do NOT
- **Do not add more render-time filters to fix extraction problems.** Today's P0 is the proof. Every quality fix above lands at extraction or as a deterministic gate; render only curates and only hides *visibly.*
- **Do not leave date provenance disabled** while "investigating." It is the only guard against guessed dates and the P0 it was blamed for had a different, already-fixed cause. Re-enable behind monitoring (Stage 0), don't leave it dark.
- **Do not make the kid-routing *promotion* fuzzy.** Exact/substring school match only. A fuzzy match that wrong-attributes violates a hard bar worse than staying "Family."
- **Do not tighten the title quality rule into a *silent* dropper.** "Prefer omitting a vague row" is editorial guidance at extraction; if an item is genuinely borderline, it goes to a visible set-aside, never a silent delete.
- **Do not ship type-aware reading (Stage 5) before the teacher-email lens (Stage 1) is proven** on the real corpus. Generalize from a proven win, not a hypothesis.
- **Do not let any digest subject/structure become constant** or any "merge" become confident on weak overlap — the existing wrong-merge and subject-threading scars stand.

### Open questions for the founder
1. **Cost tolerance.** Stages 1 and 4 send more email to the model (exhaustive teacher reads; marketing reaching extraction instead of pre-dropped). Roughly how much per-user/month extra spend is acceptable to buy back the "C → A"? This sets how aggressive Stage 1's school-domain exhaustive trigger can be.
2. **Undated-but-real items.** When provenance nulls a guessed date, the item survives *without* a date ("date unconfirmed — see email"). Is a dateless honest row acceptable in the digest, or should undated items go to a separate "needs a look" strip? (Affects Stage 0 + the quality bar.)
3. **Marketing with a real event.** An Evite/marketing-labeled email that *does* contain a real dated party — show it inline as an event, or always route to the visible set-aside? (Affects Stage 4 default.)
4. **Shared-school ambiguity default.** When 2+ kids share a school and the email has no kid signal, confirm "Family" is the right default vs. showing it under each kid. (Affects Stage 3 promotion guardrail.)
5. **Set-aside surfacing.** How prominent should the in-email "we set aside N items" line be — a quiet footer, or a visible strip? Read-mostly users won't click into settings, so this is the whole recoverability story.

---

### Engineering appendix — verified anchors
- `date_provenance.py:90` — `return False` unconditional kill (dated 2026-06-07, same day as P0). Restore env-flag+allowlist gate below it (already written).
- `claude_parser.py:1791,1804` — newsletter trigger `len(body) >= 2000` **and** `hits >= 5`; both fail on Jack's email. Route by school-domain instead.
- `claude_parser.py:5113,5171,5174` — `_verify_grounding` fail-open (`return True` on uncertain/error). Keep fail-open for today/tomorrow; fail-*closed* for future-dated ungrounded items (Stage 0/3).
- `claude_parser.py:1730` — kid promote/grade-proximity reroute **gated OFF**; `:4088/4111/4140` — demote-to-Family paths active. Turn promotion on (Stage 3).
- `claude_parser.py:2425` — CHILD-ENUMERATION rule exists; SHARED-SCHOOL override present but promotion absent.
- `smart_scanner.py:1165` (Tier 2.1 pre-AI marketing drop), `:1334/1383` (Tier 6/6.5 pre-AI CATEGORY_PROMOTIONS + subject regex) — move from silent-drop to tag-and-visibly-hide (Stage 4).
- `digest_sender.py:2748–2754,2799` — `_lup_filter_for_render` silent-drop→`filtered_items`; `:4775,4918,5169` — `_event_is_fully_past`/`_has_passed_today`/`_v2_today_event_is_stale` render filters. Constrain to curation; surface hidden count in body.
- `main.py:1719` verify_extractions → `:2335` `_enforce_school_routing` → `:2468` `consolidate_event_lists` → `:2483` `semantic_reconciliation` (allowlist-gated via `_sr.live_enabled`, **not** hard-disabled as briefed — correct the assumption). Insert the kid-promotion validator and date-provenance gate in this chain, before render.

---

## ADVERSARIAL REVIEW (skeptic)

"I have everything needed for a rigorous verdict. The plan's pipeline understanding is accurate, its date_provenance anchor is honest, but it contains one materially wrong claim (the Fieldston promote path) and a coverage gap in its own Stage 0 (events-only) that it doesn't acknowledge. Here is my assessment.\n\n---\n\n# STRESS-TEST: DailyNest Digest Redesign Plan\n\n## VERIFIED ANCHORS (the plan did its homework here)\n- `date_provenance.py:90` is exactly `return False  # EMERGENCY KILL 2026-06-07`, with the real env-flag + allowlist gate (`DATE_PROVENANCE_ENABLED`, allowlist `{alixgrosbard@gmail.com}`) written and intact below it. **Accurate.** Re-enabling is a clean revert of one line.\n- `provenance_enabled()` fails closed (env off by default, then allowlist). **Accurate.**\n- `date_in_source()` is genuinely conservative — returns `True` (don't strip) on no email date, no event date, or any reasoning gap (lines 70-77). Design bias is \"never lose a legit date.\" **This is the plan's strongest, safest claim.**\n- `_verify_grounding` is fail-open on UNSURE/error (`return True`, line 5179). **Accurate.**\n- Newsletter exhaustive trigger needs `len(body) >= 2000` AND `hits >= 5` (claude_parser.py:1790, 1804). Jack's short email fails the length gate. **Accurate.**\n- Pipeline order in `main.py`: `verify_extractions` (1719) → provenance (1730) → school routing (2335) → `consolidate_event_lists` (2467) → `semantic_reconciliation` gated by `_sr.live_enabled` (2483-2484). **Accurate, including the correction that SR is allowlist-gated, not hard-disabled** (the briefing was wrong; the plan caught it).\n\n## (a) WHERE IT RISKS NEW SILENT DROPS / WRONG DATES / WRONG MERGES\n\n**1. The Fieldston fix (Stage 3) is built on a false premise — this is the most dangerous item in the plan.**\nThe plan says: \"kid promotion path already exists, gated off at line 1730; just turn it on.\" That is wrong. Line 1730 (`_enforce_structural_clue_routing`, gated by `ATTRIBUTION_CLUE_ROUTING`) promotes by **teacher surname** match (honorific + surname → exactly one kid). It has **no school-name → kid promotion** at all. The school machinery that *could* do Fieldston lives in a *different* function, `_enforce_school_routing` (3856), which is **demote-only by construction** — it resets mismatches to Family and never promotes. So \"the Fieldston fix is a flag flip\" is false. It is **net-new attribution-writing code on the routing path** — exactly the class of change (confident re-attribution) the founder just got burned by. The hard bar is \"never wrong-attribute,\" and a hand-rolled promoter that fires on a school-token substring hit (\"ecfs\" acronym derivation already exists in that function and is fuzzy) can wrong-attribute a genuinely shared/ambiguous item to one kid. This must be reclassified from \"turn on existing gate\" to \"write and test new promotion logic,\" and it should NOT be in an early stage.\n\n**2. Stage 0 covers events only — it does not cover the Ramapo \"Bus info under Tomorrow\" failure if that item is an action/to-do.** `strip_guessed_dates` defaults to `list_keys=('events',)` (date_provenance.py:101). The ground-truth Ramapo failure is described as bus/transport info, which the pipeline frequently types as an action item, not an event. Re-enabling provenance as-is will leave guessed dates on `action_items` untouched — and the plan claims Stage 0 verifies \"Ramapo/June-15 guessed dates disappear.\" It may not. Either the plan must extend `list_keys` to include actions (more surface, more risk of stripping legit action dates) or it must stop claiming Stage 0 fixes Ramapo. Right now it over-promises.\n\n**3. Stage 4 (\"move marketing from pre-AI drop to tag-and-visibly-hide\") is the highest-risk structural change and is mis-ranked as routine.** Today, marketing is suppressed pre-AI in `smart_scanner` (Tiers 2.1, 6, 6.5). Letting all of it reach extraction means (a) real token cost increase, (b) the extractor now sees Pottery Barn Kids \"sale ends Sunday\" and can mint a dated \"event,\" (c) a brand-new `filtered_items` visible-hide path that, if it has a rendering bug, silently drops — the exact P0 failure mode. This stage simultaneously *loosens* the front gate and *rebuilds* the back filter. That is two load-bearing changes to the noise path in one stage, the same week a noise-path change caused a P0. It is over-scoped and should be late and incremental.\n\n**4. \"Fail-closed on future-dated ungrounded items\" (appendix, Stage 0/3) is a silent-drop generator unless carefully bounded.** Flipping `_verify_grounding` from fail-open to fail-closed for future-dated items means: Haiku errors or says UNSURE → item dropped. Haiku has nonzero error/timeout rates. Under the existing single-gunicorn-worker constraint, a slow verifier batch could fail-closed-drop a cluster of real future events on one bad run. This directly violates \"never silently drop.\" It must drop the *date* (→ undated, recoverable), never the *item* — the plan says this in one place (Stage D) and contradicts it in the appendix (\"fail-closed for future-dated ungrounded items\"). The contradiction needs resolving toward \"null the date, keep the item, always.\"\n\n## (b) WHERE IT PILES RISK ONTO RENDER / IS OVER-SCOPED\n- The plan's *intent* (move work off render) is correct and welcome. But Stage 4 *adds* a new render-time `filtered_items` surfacing path (the \"we set aside N items\" line + recovery). That's new render logic — partially re-loading the path it claims to unload. Net render simplification is real only if the old `_lup_filter_for_render` / stale-today filters are deleted in the *same* change, which is a big diff.\n- Stage 5 (first-class `email_type` routing field) is a genuine architecture change touching `smart_scanner` → `claude_parser` plumbing for every email. Correctly deferred. Good.\n- Editorial triage (Stage 2, \"name the 1-3 must-knows first\") is cheap and safe but its value claim (\"must-haves protected from downstream trimming\") implies a new \"protected\" flag honored by render/byte-cap — that's unspecified structural work hiding inside an \"(E)\" stage.\n\n## (c) WHAT TO CUT OR SEQUENCE LATER\n- **Demote Stage 3's kid-promotion to a late, standalone, test-first stage** and rewrite its description honestly: new school-token promoter, dry-run + reroute log + exact-or-acronym match with a same-school-sibling veto reusing `same_school_siblings` (3936) so it *cannot* fire when 2+ kids share the school. Never early.\n- **Cut Stage 4's pre-AI loosening from the near term.** Keep marketing suppressed pre-AI. If you want recoverability, surface the *already-suppressed* count, don't re-route the firehose through the model.\n- **Defer the fail-closed verifier flip.** Keep fail-open. Provenance (deterministic, no LLM) is the date guard; don't add an LLM-dependent silent dropper on top.\n\n## (d) THE SINGLE SAFEST, HIGHEST-VALUE FIRST STEP\n**Re-enable date provenance for the founder only, events-list, behind the existing env flag, with logging — i.e. revert line 90 and set `DATE_PROVENANCE_ENABLED=1` scoped to the allowlist of one.** It is a one-line revert of an emergency kill; the function is provably conservative (returns \"keep\" on every ambiguity); it can only *remove a guessed date*, never invent or drop an item; it is LLM-free so no latency/worker risk; and it directly attacks the \"never show a guessed date\" hard bar that's currently fully unguarded. Pair it with the trivial plumbing check that the parser receives the email `Date` header (Stage 0's second half) — that's read-only logging, zero risk. Do **not** bundle the action-items extension, the verifier flip, or anything from Stages 3-4 into this first step.\n\n---\n\n## VERDICT\n**Partially safe to start — but only the narrowest slice of Stage 0, and the plan must not be started as written.** The diagnosis is excellent and mostly accurate, and the date-provenance re-enable is genuinely the safest high-value move in the whole plan: a one-line revert of a panic kill, deterministic, conservative-by-construction, founder-scoped, logged. Start there and nowhere else this week. But two claims would cause real harm if trusted: the Fieldston \"promotion path already exists, just flip it on\" is **false** (line 1730 promotes by teacher name, not school; the only school-aware function is demote-only), so Stage 3 is net-new wrong-attribution-risk code that must be rewritten, test-first, and sequenced last — not flipped on; and the fail-closed-verifier idea plus the pre-AI marketing loosening (Stage 4) both re-introduce silent-drop pathways the exact week a silent-drop P0 shipped, so they must be cut from the near term. Concretely: ship **only** \"revert `date_provenance.py:90` + `DATE_PROVENANCE_ENABLED=1` for alixgrosbard, events-only, with nulled-date logging\" plus the read-only Date-header plumbing check; verify the founder's guessed Ramapo/June-15 *event* dates vanish and the nulled-date rate stays low; then re-scope Stage 3 honestly and defer Stage 4 before touching anything else.\n\nRelevant files: `/Users/alixanfang/Documents/GitHub/dailynest/.claude/worktrees/camp-subsystem/date_provenance.py` (lines 63-94, 101), `/Users/alixanfang/Documents/GitHub/dailynest/.claude/worktrees/camp-subsystem/claude_parser.py` (1730-1735 teacher-only promote, 3856-3960 demote-only school routing, 4289-4400 `_enforce_structural_clue_routing`, 5108-5180 fail-open verifier), `/Users/alixanfang/Documents/GitHub/dailynest/.claude/worktrees/camp-subsystem/main.py` (1719-1737 verify→provenance, 2335/2467/2483 routing→consolidate→SR)."
  }
