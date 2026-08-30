# One Brain, Two Layers Design

Date: 2026-08-29
Status: Approved for implementation by Alix's instruction to build the architecture

## Problem

Digest 2.0 already has an evidence ledger, a single writer, and a capable renderer. The failure is downstream ownership. After the writer approves kid information, later model readers, semantic filters, caps, recovery passes, deduplicators, and renderer bucketing can reinterpret, hide, relabel, reroute, fold, omit, or re-inject rows. Brevity is achieved partly by deletion, so families can lose important information without a clear owner.

DailyNest must cover all important kid-related information: school, childcare, after-school programs, sports and leagues, ballet, music, tutoring, clubs, camps, medical and other appointments, parties and social events, deadlines, forms, payments, schedule, location, and cancellation changes, plus required gear and supplies.

## Verified active path

`main.py` selects Digest 2.0 with `oneshot_digest.user_on_live_path` and calls `_run_oneshot_live_digest`. `oneshot_digest.py` writes and then mutates the letter. `digest_sender.py` performs further bucketing, folding, filtering, routing, reinjection, and size reduction before rendering. Legacy parsing and promotion are bypassed for established 2.0 users and are not part of this change.

The nightly policy gate in PR #227 measures deletion policies. It is not the customer architecture. PR #227 merged while this work was under review, so this branch is rebased on top of it without modifying, replacing, or duplicating the gate.

Strict-shadow calls from that policy gate explicitly use the existing writer and renderer contract even if the customer architecture flag is on for the same founder account. The isolation value is carried through daily, chunked May-1, and school-lookback writing paths. This prevents the customer renderer from ignoring the lab's synthetic hide marks and corrupting its comparison. The separation lives in the architecture entry point, not in the gate's code or rules.

## Architecture

### Editorial authority

The Digest 2.0 writer is the only component allowed to decide whether a supported kid-related fact belongs in the briefing and whether it is essential or long-tail context.

Each writer row carries an editorial layer:

* `must_know`: the short briefing of urgent, changed, due, or soon information.
* `worth_knowing`: every other important kid-related item that deserves a home.

If the writer omits or emits an invalid layer, normalization keeps the row and defaults it to `worth_knowing`. Brevity may change presentation density, never row presence.

### Deterministic validation

The new mode permits only corrections that can be proved from source evidence or exact structure:

* remove an unsupported child name without selecting a replacement child;
* remove a date that provably conflicts with its weekday;
* collapse an exact duplicate while keeping one survivor;
* restore a published school-calendar fact when the writer misses it, placing
  it in `worth_knowing` rather than making a new urgency judgment;
* attach source and tracking metadata without changing editorial meaning.

Semantic judgments such as "junk," "adult-only," "stale," "not relevant," or "probably the same event" remain outside the acting send path. Model checkers may be used for measurement, but do not edit the customer letter in this mode.

Persistence is also non-editorial. It may attach IDs needed for Hide, Done, and calendar affordances. When and only when the returned stored row exactly matches the writer row, it also carries forward the parent's own Done or Dismiss tap. Machine-generated hidden state is not copied. A fuzzy database match or a write failure cannot remove a writer-approved row from the current letter.

The writer receives the existing open-to-do and future-event memory before it writes. In this mode, still-true future kid facts must remain in one of the two layers. This keeps cross-day continuity inside the same editorial brain instead of copying stored rows into the letter after the writer.

### Renderer contract

The renderer receives the writer's rows after deterministic validation and presents one complete list in date and time order. It does not choose a new section, reassign a child, delete a row for length, or bring back a row from another store.

Simple date dividers (`Today`, `Tomorrow`, weekday plus date) make the week scannable. Undated to-dos sit last. The writer's `must_know` / `worth_knowing` layer is a small inline cue and a density choice, never two separate letters. Each approved row renders exactly once.

Machine-written roundups (Google CC "Your Day Ahead" and the same class) are removed before the writer numbers the window, so source links point at the original mail.

`Must know` uses the full branded row presentation. `Worth knowing` uses a denser visual treatment while preserving the row title, child label when supported, date or time when supported, description, and action or source links.

Post-render model review, HTML duplicate autofix, the four-set assembly contract, learned hide policy, and size trimming do not act on this path. The existing audit manifest and read-only quality checks remain observational.

Parent-owned Done, Dismiss, or explicit hide state is the sole post-writer exclusion and applies identically to the HTML body, plain-text body, and subject. If the dedicated renderer crashes, the send fails rather than silently routing the same rows through the legacy renderer and its old policy stack.

The same fail-closed rule applies to a new family's dual-trial wrapper. Once a one-brain account enters that flow, any trial or render exception stops that send instead of falling through to a freshly generated 1.0 letter.

### Rollout boundary

The behavior is off by default and limited to Alix's founder account. The allowlist can only be narrowed by configuration. Turning the flag off restores the existing prompt, normalization, mutation, and rendering path without payload drift.

The older prompt-variant experiment does not run when the one-brain flag is active. Otherwise `slim` can rebuild the prompt without the layer schema and silently turn the whole letter into Worth knowing. Flag-off prompt-variant behavior remains unchanged.

The first-letter school retry remains available when a family listed a school but the May 1 gather found no school item. Its extra writer output is merged through the same one-brain exact-identity finalizer, so the retry can recover missing school information without restoring fuzzy post-writer deletion.

This change adds no human review hold, queue, waiting room, or send-path pause. Existing deterministic safety checks still run and log findings, but the one-brain contract is explicitly send-only even if the rollout later expands beyond the founder exemption.

## Evidence boundaries

Passing tests and an open pull request prove code behavior only. They do not prove a production send changed. Production truth requires a merged and deployed commit, active flag state, send logs, and received HTML. The Production Log therefore remains unchanged until those facts exist.

The separate policy gate owns model-policy comparison. The architecture does not add a second reader or shadow conserver. Exact post-writer loss is measured by the existing deterministic render manifest and received-HTML verification, which answer whether an approved row survived rendering without making a relevance judgment.

## Acceptance criteria

1. Flag-off output is unchanged for representative writer and renderer inputs.
2. Flag-on writer instructions cover the full kid-information scope and require one of two layers.
3. Unsupported child names are removed and never replaced with a guessed child.
4. Every non-duplicate writer row appears exactly once in date-and-time order, with undated to-dos last and the writer layer as a cue rather than a section.
5. Semantic post-writer filters, caps, recovery passes, model editors, learned hides, fuzzy folds, and size cutters cannot remove or reclassify rows in the new mode.
6. Persistence failure and stored dedup policy cannot remove a writer-approved row; an exact matching parent Done or Dismiss tap remains authoritative.
7. A stored fuzzy match cannot attach a Done, Hide, or calendar control to a different row.
8. Provable weekday/date conflicts and exact duplicates are still corrected without deleting a supported time.
9. Open to-dos and still-true future stored items reach the writer, which alone decides their layer.
10. A representative 59-row letter keeps all unique rows and remains below Gmail's clipping boundary through denser rendering, not deletion.
11. Normal sends remain unchanged when the flag is off.
12. Deterministic safety checks may report findings but cannot hold a one-brain letter.
13. The architecture diff does not alter the merged policy gate from PR #227.
14. Turning on both default-off experiments cannot make the policy gate render a one-brain letter or report contradictory row counts.
15. Parent-owned hidden rows cannot survive in the subject after leaving both bodies.
16. A one-brain renderer error cannot silently fall back to the legacy renderer.
17. A one-brain new-user dual-trial error cannot fall through to the 1.0 pipeline.
18. The older slim prompt experiment cannot replace the one-brain layer contract.
19. A published school-calendar fact omitted by the writer survives in Worth knowing without a model recovery pass.
20. The one-brain first letter runs the documented school lookback when needed and preserves non-identical rows from both writer passes.
