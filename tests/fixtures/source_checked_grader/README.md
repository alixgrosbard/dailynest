# Fictional source-checked challenge fixtures

Run `generate_synthetic_bundles.py --output-dir <directory>` to write the
fictional bundles as JSON. Every source and Resend message identifier is
synthetic. The private reviewer labels and facts exist for local comparison
tests only; `request_for` must omit those labels and limit facts sent to a
reviewer to `id`, `source_id`, and `source_quote`.

The set preserves the original seven cases and adds framing, mixed-source,
chronology, child identity, misleading content, injection, clean-control, and
split-overlap examples. The saved-response checks exercise the grader's
validation and reporting path. They do not measure how well an AI can spot an
issue. A separate independent run must use a fresh reviewer that did not write
these fixtures.

## Saved blind review

`review_v3_responses.json` contains the 24 raw responses from independent
review round `challenge-v3-r2`. That round changed only the hidden preview
markup for one case. The test rebuilds the current fictional requests, checks
their request hashes, and replays the responses through the grader:

```sh
python3 -m pytest -q tests/test_source_checked_grader_saved_review.py
```

This replay produced 24 fully assessed cases: 8 clean, 15 failed, and 1 where
the reviewer and the frozen fixture labels differed. There were 0 ungraded
cases. The grader proposed 17 evidence-checked findings: 15 matched the frozen
labels, it missed the first-letter change, and it added two findings (a
`fake_task` label for standalone preparation and `internal_wording` for the
preview injection). The dev and evaluation sets share one fictional family, so
all quality rates are null. The review service did not disclose a separately
verified model version. These numbers describe this synthetic regression
round only; they are not an accuracy claim about real family letters.
