# Offline source-checked letter review

This small tool prepares a frozen evidence bundle for a manually run offline model review and checks the saved answer. It never connects to mail, calls or schedules a model, sends anything, or changes a live setting. The input must contain the HTML that was actually delivered, copied from Resend. A preview or saved draft is not a substitute.

## Files and commands

Generate seven reusable fictional cases (wrong date, wrong child, duplicate, omission, fake task, prompt injection, and a clean control) with opaque shuffled letter and fact IDs:

```sh
python tests/fixtures/source_checked_grader/generate_synthetic_bundles.py --output-dir /tmp/source-checked-fixtures
python source_checked_grader.py request /tmp/source-checked-fixtures/tid-53bw.json /tmp/review-request.json
```

These inputs contain reviewer labels for later comparison, but `request` does not include those labels in the model request. This generator reads no customer files and makes no model calls.

Each input JSON bundle has a unique `letter_id`, `family_id`, split (`dev` or `evaluation`), send time and time zone, delivered HTML, source records, expected fact labels, a coverage statement, and `label_state`. Human labels need a reviewer, version, freeze time, and `frozen: true`. Each source has an ID, exact text, a before-send boolean, and a completeness boolean. Each fact label has a unique ID, source ID, exact quote, and semantic details such as expected child, date, obligation, or relationship. A source unavailable before send cannot back a fact label. A fact can support more than one model finding category.

Create the fixed request with:

```sh
python source_checked_grader.py request bundle.json review-request.json
```

Use that request with an independently selected offline review process, then save its JSON answer. The answer must include `model`, `model_version`, the exact `bundle_sha256` and `prompt_sha256` from the request, `assessed_categories` listing every required category, and `findings`. A visible-text finding names its category, `fact_id`, source ID and exact source quote, plus exact visible `letter_quote` and a short reason. An omission uses `missing_fact_id`, source ID, exact source quote, and a short reason, with no letter quote. Model output is only a proposed assessment; exact text, source timing, IDs, and complete category coverage are checked locally.

Score a saved answer with:

```sh
python source_checked_grader.py score bundle.json response.json report.json
```

All findings must validate for a case to be scored. One unsupported quote, unknown ID, stale bundle/prompt hash, missing model metadata, missing category assessment, empty sources or labels, or unfrozen reviewer labels makes the whole case `ungraded`; it cannot quietly become a clean result. Statuses are explicitly model proposals: `model_clean`, `model_failed`, `model_failed_partial`, and `model_partial`. They are not final truth labels. Incomplete coverage with validated findings preserves the proposed findings while forbidding a clean claim. Invalid or incomplete bundles can still be included in a batch with `ungraded` status.

The `coverage.complete` switch must reflect whether the complete source set that could bear on the letter was actually gathered. Missing sources belong in `coverage.missing`; `universe_description` says what was searched, and `checked_dimensions` must list every category before a clean grade is possible. Set `candidate_universe_known` true only when the possible events and actions are known well enough to judge what was omitted. If the candidate universe is unknown, no omission clean claim is allowed. A source itself marked incomplete also blocks a clean grade. Sources unavailable before send are excluded from the request and cannot prove an error or a clean pass.

The exact horizon rule in the request is: use 30 days if there are 10 or more eligible events or actions within 30 days, counting undated eligible items; otherwise use 60 days if there are 10 or more within 60 days; otherwise use 90 days. The request also gives the send time and time zone and normal letter rules. Class-parent task details may become a gray note attached to their event without action buttons. Genuine earlier urgent deadlines must stay visible. This is a specific exception, not a general rule for uncertainty.

Optionally, add `handchecked_findings` to the bundle after a reviewer has finalized labels. Each has `category` and `fact_id`. The comparison reports model-only and missed reviewer labels by those keys. It normalizes the exact synonyms `wrong_child` and `wrong_kid` to `wrong_kid` for comparison only; stored findings retain their original category. No other categories are normalized. This is a simple exact-label comparison, not a claim about severity or calibration.

To combine reports, pass all frozen bundle files and report files:

```sh
python source_checked_grader.py aggregate --bundle bundle-a.json --bundle bundle-b.json --report report-a.json --report report-b.json --output summary.json
```

The aggregate reports dev and evaluation separately. Its model-clean rate is model-clean letters divided by model-clean plus model-failed fully assessed letters. It reports incomplete and ungraded cases separately and excludes them from that denominator; an empty denominator is `null`. These are provisional model-based measures, not independently adjudicated accuracy. It flags a family appearing in both splits. If that happens, the evaluation split is contaminated and must not be presented as independent. Use fictional or deliberately synthetic fixtures for development; do not put customer letters or personal source data in this repository.

## Current limits

This is an evidence and bookkeeping harness, not a truth detector. It verifies that cited words occur in the frozen source and delivered text, but it does not decide whether the evidence logically proves a claim. Model labels are proposals, not human judgments. Any unavailable third family remains an external unmeasured attempt; it must not be dropped from the written accounting. The HTML reader removes comments and script/style/head/template/svg contents and ordinary hidden content. It passes the hidden inbox preview separately because mail apps show it before opening a letter. It does not emulate Gmail layout, general CSS visibility, image text, or screen-reader order. Reviewers must freeze correct expected facts, define full coverage, choose severity, and independently judge high-impact findings. Keep evaluation labels hidden from the model and do not tune against the evaluation split.
