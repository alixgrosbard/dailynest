# Row context quality — selection, not suppression

**Status:** draft for review. Docs only, no product code, **no flag flips.**
Founder-ordered 2026-08-13, split out of the PR 9 discussion so the two
charters stay legible separately.

**Scope in one line:** PR 9 governs *whose a row is* and *when it is*. This
governs **what is written underneath it**.

Deliberately short. PR 9 is 541 lines and its own author got lost in it.

---

## 0. The bar

The Pre-K picnic email was never an attribution example. It was a **quality
bar**: one messy forwarded school email in, and what came back out was the
two or three things a parent actually needed — in her language, nothing
echoed, nothing stale, nothing decorative.

We already show context under our rows. This charter is not "add context."
It is one question:

> **Was the context we show *chosen*, or is it just what survived?**

---

## 1. What actually produces a row's context today

Three sources. Verified in code, not from memory. **None of them is a
summarizer.**

| Source | What it actually is | Where |
|---|---|---|
| `description` | Whatever the parser happened to write on the item | `claude_parser` |
| `_folded_lines` | The "most informative line" of each **duplicate row merged into this one** | `event_consolidation._folded_facet_lines` |
| `_sublines` | The **tasks of sibling rows** absorbed by a grouping fold | `digest_sender.py:~10750, ~10814, ~11006` |

Two of the three are **byproducts of deduplication**. The bullets under a row
are, to a large extent, "whatever the rows we merged into this one happened
to say."

And the relevance judgment in that path — the function literally named for
picking the most informative line — is this, in full
(`event_consolidation._facet_text:977`):

```python
if desc and len(desc) > len(title):
    return desc
return title
```

**Longer wins.** That is the whole test.

---

## 2. The thesis

Every mechanism we have built around row context is **subtractive**:

- `description_hygiene.restates_title` → drop echoes
- `dedup_repeated_sentences` → drop repeats
- `suppress_sentences_present_in` → drop overlap
- the exact-twin belt and the near-identical belt in `_v2_sublines_html` → drop duplicates
- `DESC_SENTENCE_FIDELITY` → enforce sentence shape
- `ROW_TITLE_ECHO_SUPPRESS` (built, **dark**) → drop title restatements

That is good, careful work and none of it should be undone.

But **nothing anywhere selects.** No pass ever asks *"of everything this
email said, which two facts does she need?"* The bullets are whatever
survived the filters, rendered in arrival order — the render loop is a plain
`for _sl_idx, s in enumerate(sublines)` with no ranking step anywhere before
it.

**That is the entire gap between the picnic bar and today.** Google *chose*
its bullets. We *filter* ours.

This is the same structural shape PR 9 found at the pill: the system is well
defended against being wrong and has no mechanism for being right. Worth
saying plainly, because two charters arriving independently at the same
finding is a fact about the product, not a coincidence.

---

## 3. What "good" means, as testable properties

A row's context is good when:

1. **Every line earns its place** — it carries a fact the title does not.
2. **Every line is still true today** — no "final phone calls home on
   August 9" sitting under a row dated August 13.
3. **The lines are the ones she needs to act** — time, place, what to bring,
   what to reply to. Not the newsletter's throat-clearing.
4. **The row is placeable** — the title names the school, camp, or program,
   so a blank kid pill is still actionable.
5. **Nothing important was dropped to get there.**

Today: (1) is partly enforced and partly dark. (4) is already graded. **(2),
(3) and (5) have no mechanism at all.**

---

## 4. Measure before building (same instrument, no new one)

`resend_grader` already emits `unplaceable_items` and already reads the mail
Resend actually sent. Add row-context classes to the existing run — this is
extra cuts on a grade we are already paying for, not a second instrument:

- `STALE_SUBLINE` — a sub-line whose own date has passed
- `ECHO_SUBLINE` — a sub-line restating its title (also measures what the
  dark `ROW_TITLE_ECHO_SUPPRESS` is worth before flipping it)
- `MISSING_LOGISTIC` — the source email carried a time / place / bring-this
  and the row does not
- `NOISE_SUBLINE` — a line carrying no fact a parent would act on

`MISSING_LOGISTIC` is the important one. It is the only class here that
measures **absence**, and absence is the whole subject of this charter.

---

## 5. Sequence

Each is one sitting. All flags default OFF, one-flip rollback, sunset stated
at birth.

| PR | Job | Notes |
|---|---|---|
| **α** | Add the four grader classes above | Measurement only. No behavior. |
| **β** | Flip `ROW_TITLE_ECHO_SUPPRESS` | **Already built, tested, dark.** A finished floor, not new work — needs `/admin/flags` confirmation and a founder flip, nothing more. |
| **γ** | Staleness: a sub-line whose own date has passed does not render | The "phone calls home Aug 9" class. Row still shows; only the dead line goes. |
| **δ** | Selection: retire the `len()` heuristic in `_facet_text` for a logistics-aware "most useful line" | The first *positive* mechanism in the whole path. |
| **ε** | Extraction: the parser returns up to 3 structured logistics facts per item (when/where/bring/reply-by) instead of one prose blob | Schema change to an existing call — **not** a new AI pass and not a new cost line. |

**α, β, γ are cheap and mostly exist. δ and ε are the actual Google-bar
work.** Do not start at ε.

**Moratorium accounting:** PR 9 already spent `catalog_hide_reason` as its
offset, so this charter owes its own. δ pays for itself — it *deletes*
`_facet_text`'s length heuristic rather than adding a guard beside it. γ and
ε must each name an offsetting deletion in their own PR, or be cut.

---

## 6. Relationship to PR 9

No conflict on intent; a real one on files. Both charters write in
`digest_sender`'s render paths.

**Sequence this charter's γ/δ after PR 9's PR E** (its render-precedence
pins), so two sets of render changes are not in flight in the same file at
once. α, β and ε touch different code and can proceed in parallel.

Same house rules either way: no new scanner tier, no per-address string
lists, no flag without a sunset, nothing flipped from a PR.

---

## 7. Open questions for review

1. **Cap the bullets per row?** Two, or three? A cap is what forces
   selection to actually happen — without one, δ degrades back into "show
   what survived."
2. **Is ε a schema change or a new call?** Recommend schema change: the
   extraction call already runs on every item, and asking it for structured
   logistics costs no additional request.
3. **What is γ's offsetting deletion?** If none can be named, γ should be
   folded into δ rather than shipped as its own guard.

---

## 8. Not in scope

- Which rows appear at all, and in what order (that is ranking — a third
  charter, deliberately not this one).
- Kid pills and Today/Tomorrow buckets (PR 9 owns both).
- Truncated titles (`AUTOFIX_TRUNCATION_HARD_ONLY` owns that class).
- Brand, layout, the Hidden footer's design.
- Any flag flip from this PR.
