# Fictional source-checked challenge fixtures

Run `generate_synthetic_bundles.py --output-dir <directory>` to write the
fictional bundles as JSON. Every source and Resend message identifier is
synthetic. The private reviewer labels and facts exist for local comparison
tests only; `request_for` must omit those labels and limit facts sent to a
reviewer to `id`, `source_id`, and `source_quote`.

The current generator creates v5 bundles with fictional subjects and adds
framing, source conflicts, chronology, child identity, misleading content,
injection, clean controls, and split-overlap examples. Controlled responses in
the challenge tests exercise validation and reporting. They do not measure AI
accuracy.

## Saved blind review

`review_v3_responses.json` preserves the 24 raw responses from `challenge-v3-r2`.
That same-model run was not an independent external review. A separate fresh
agent did not see the labels, but that still does not meet the independent
review or third-provider requirement. The model version was not exposed. The
old responses are historical evidence only. The current test proves their
hashes are stale under v5 and the grader rejects them instead of treating them
as v5 results:

```sh
python3 -m pytest -q tests/test_source_checked_grader_saved_review.py
```

The historical v3 round had 24 assessed cases: 8 clean, 15 failed, and 1 where
the reviewer and frozen fixture labels differed; 0 were ungraded. It proposed
17 evidence-checked findings: 15 matched frozen labels, it missed the
first-letter change, and it added two proposals (`fake_task` on standalone
preparation and `internal_wording` on preview text). The dev and evaluation
sets shared one fictional family, so all quality rates were null. These counts
describe that synthetic run only. They are not an accuracy claim about real
letters or an independent review result.

The v4 fixtures add error versions of the evening-relative date, corrected
closure conflict, and undated “Also mentioned” cases; a non-overlapping
evaluation family; answer-format injection; subject-only change ordering; the
current one-brain preheader; signed-link and hidden-text removal; and negative
probes for unrelated quotes, paraphrased omissions, same-row duplicates, and
late sources. The v4 tests use controlled responses to check the grader's
plumbing. No new AI responses or real-letter accuracy result are claimed.

## Current v5 validation

The v5 prompt removes plain-text addresses, encoded links, relative queries,
bare query parameters, local URLs and script schemes from model text. Source links require two distinctive words, excluding child
names and ordinary action verbs. Narrow frozen reviewer bindings retain four
one-topic fictional relations from the earlier gold labels. Duplicate proposals
require two meaningful shared words in independent rows. Reordered obligations
preserve their date and negation. Multiple plausible preheaders prevent a
complete clean assessment, and numeric zero opacity stays hidden. Subject-only
junk and invented tasks are reportable; weekday-only fact quotes are rejected.
Historical v3 saved responses remain unchanged and stale. Current synthetic
duplicate wording includes excursion and permission to support both anchors.
