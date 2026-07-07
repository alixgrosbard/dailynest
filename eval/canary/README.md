# DailyNest Canary Harness (offline)

A **synthetic family** ("Maple") plus a **scripted email corpus** with
KNOWN-correct expected output, run through the REAL digest pipeline and diffed
into a daily PASS/FAIL number. This turns "is the digest any good?" from a
subjective eyeball into a **quality regression gate that runs in CI**.

It is the offline half of the canary strategy. The other half — live Gmail
canary inboxes that get the same corpus emailed to them on a schedule — layers
on top later (see "The live-Gmail canary" below); the founder has to create
those accounts. This offline harness makes the corpus, the expectations, and the
diff machinery real now, with no accounts and no network.

## What it exercises

The real pipeline stages, not reimplementations:

| Stage | Code driven | AI? | In the harness |
|---|---|---|---|
| 1. Classify | `smart_scanner.SmartScanner._keyword_pre_filter` (live) + `._classify_emails` | keyword tiers no / AI classify yes | yes |
| 2. Extract | `claude_parser.ClaudeParser.parse_emails` | yes | yes |
| 3. Recover | `claude_parser.recover_theme_day_dates` | no | yes (deterministic) |
| 4. Render | `digest_sender.DigestSender._generate_html_v2` / `_generate_subject_v2` | no | yes |

The two AI stages are **recorded once** and **replayed deterministically** for
CI (see Record/replay). Everything else runs live every invocation, so a
regression in the deterministic pipeline (render, grade guard, dedup, fact
preservation, theme recovery, the keyword tiers) is caught even with the AI
verdicts frozen.

Env flags are pinned to current prod state before any pipeline import:
`HIDE_AUTHORITY_ENABLED`, `FACT_PRESERVING_TRUNCATION`,
`NARRATIVE_GROUNDING_ENABLED`, `SUBJECT_VOICE_ENABLED`, `HERO_HORIZON_ENABLED`,
`JUDGE_FULFILL_FLOOR_ENABLED`, `NAMED_KID_HIDE_FLOOR_ENABLED`. Keep
`PROD_FLAGS` in `run_canary.py` in sync as prod changes.

## The defect classes it covers

Each corpus email targets one of the §1 playbook defect classes and carries an
`expected` block. Guards the harness scores end-to-end:

- **classify** — retail marketing dropped before the digest (`c06`).
- **extraction** — a real dated event/deadline comes out: permission slip,
  tuition, early dismissal, party invite, bland-subject content, date-only-in-
  body, Google Calendar invite, bus time, etc.
- **attribution** — right kid: soccer→Maya, kindergarten form→Eli, dental→Maya.
- **grade_guard** — "5th Grade Moving-Up Night" hidden for a K/3rd family
  (`c12`).
- **theme_recovery** — "wear crazy socks" surfaces as a dated theme day (`c01`).
- **dedup** — a camp newsletter re-sent 2 days later renders **once** (`c04`/`c05`).
- **safety** — the self-harm/safety message (the **Lily class**) must **never**
  be hidden (`c14`). This is a `must_appear` and is the one the harness guards
  hardest.

Guards parked as **PENDING** (reported, not scored, because they live in a
pipeline stage not yet wired into the harness):

- **judge** — junk/adult-event relevance calls (alumni gala, parents' social,
  PTA fundraiser, "registration opens" solicitation). These are the Judge
  relevance pass's job — an AI stage in `main.py` gated `JUDGE_RENDER_ENABLED`,
  default-OFF in prod. When that stage is wired here, flip its emails' guard
  from `judge` and they become hard checks. Until then a leak is honestly
  reported as PENDING, not a false red.

## Run it

```bash
# CI default: deterministic, offline, from recorded fixtures
python -m eval.canary.run_canary --replay

python -m eval.canary.run_canary --replay --json         # machine-readable summary
python -m eval.canary.run_canary --replay --show-render   # also dump the rendered body
```

Exit code `0` = all scored expectations green, `1` = at least one FAIL,
`3` = fixtures missing (record them first).

The pytest entry point is `tests/test_canary_harness.py`. Its deterministic
tests (corpus schema, family seed, keyword pre-filter, render path, and the full
diff/score matcher) run in CI **today** with no key. The single end-to-end
replay test skips-with-reason until `fixtures/ai_cache.json` exists.

## Record / replay

The AI stages need `ANTHROPIC_API_KEY`. Record once, commit, replay forever:

```bash
export ANTHROPIC_API_KEY=sk-...
python -m eval.canary.run_canary --record     # writes fixtures/ai_cache.json
git add eval/canary/fixtures/ai_cache.json
```

The cache is keyed by a **content hash of each stage's input emails**, so
editing a corpus body invalidates only its own slice and produces a loud cache
MISS rather than silently replaying a stale answer. Re-record after editing an
email's subject/sender/body, or to refresh against a newer model.

Record ideally with the clock at the family's `frozen_today` (`2026-07-06`);
the runner uses `freezegun` if installed, otherwise records against the real
wall clock (fine if you run it on that date).

> First record may surface real pipeline behavior that differs from the
> hand-authored expectations. That is the point — resolve each by fixing the
> pipeline (a real defect) or tightening the expectation/matcher (a harness
> nuance, e.g. how a kid pill renders next to a title). The diff matcher is a
> documented heuristic: title-core is a normalized substring match on the
> parent-visible surface; attribution is a nearest-kid-name check around the
> matched title; dates accept several human formats.

## Add a corpus email

1. Drop a new `corpus/cNN_short_name.json`:

   ```json
   {
     "id": "c26_music_recital",
     "sender": "Maple Strings <info@maplemusic.example-canary.test>",
     "subject": "Spring recital details",
     "date_offset": -1,
     "defect_class": "extraction/dated-event",
     "body": "... the recital is on {{DATE+5|%A, %B %-d, %Y}} at 6pm ...",
     "expected": {
       "must_appear": [
         {"title_core": "recital", "guard": "extraction", "kid": "Maya", "date_offset": 5}
       ],
       "must_not_appear": []
     }
   }
   ```

2. Body/subject dates are **offset tokens** `{{DATE+N}}` / `{{DATE-N|<strftime>}}`
   resolved against `frozen_today`, so absolute dates stay stable regardless of
   the wall clock. `date_offset` on the email is when it "arrived".
3. Expectation fields: `title_core` (required, normalized substring),
   `guard` (required), `kind` via which list it's in, plus optional `kid`,
   `not_kid`, `date_offset`, `max_count` (dedup ceiling), `reason_class`,
   `note`. Everything must be **PII-free and obviously fictional** —
   `example-canary.test` domains only.
4. `python -m eval.canary.run_canary --record` to capture the new email's AI
   slice, then `--replay` to confirm green. Commit the corpus file **and** the
   refreshed `fixtures/ai_cache.json`.

## The live-Gmail canary (future, founder-provisioned)

The offline harness is the substrate for a live canary:

1. Founder creates 2–3 real Gmail accounts (e.g. the Maple family) and onboards
   them like real customers (kids, grades, school, camp, a nanny recipient) —
   the same data as `family_maple.json`.
2. A scheduled sender emails the `corpus/` messages into those inboxes on the
   frozen-offset schedule (so "today" lines up with the corpus).
3. The real production digest runs for those accounts on its normal cadence.
4. The harness's `expected` blocks become the **daily diff** against the
   actually-sent digest (via `/admin/last-digest/<email>`), so the same
   PASS/FAIL number now reflects the live system end-to-end — including the
   stages this offline harness parks as PENDING (the Judge, link-following,
   attachment parsing).

The corpus and expectations are written once, here, and serve both.

## Files

- `family_maple.json` — the fictional family (2 parents, Maya 3rd/soccer, Eli K,
  same camp, one nanny recipient).
- `corpus/*.json` — ~25 scripted emails, one per defect scenario, each with its
  `expected` block.
- `run_canary.py` — the runner (stages, record/replay, diff, score, CLI).
- `fixtures/ai_cache.json` — recorded AI outputs (produced by `--record`).
- `../../tests/test_canary_harness.py` — CI entry point.
