# Offline source-checked letter review

This is a local bookkeeping tool for a person running a saved model review. It does not connect to mail, call or schedule a model, send anything, or change a live setting. Use the actual delivered HTML and frozen source records. A preview or saved draft is not a substitute.

## Run it

```sh
python source_checked_grader.py request bundle.json review-request.json
python source_checked_grader.py score bundle.json response.json report.json
python source_checked_grader.py aggregate --bundle bundle.json --report report.json --output summary.json
```

The reusable test generator creates fictional cases only:

```sh
python tests/fixtures/source_checked_grader/generate_synthetic_bundles.py --output-dir /tmp/source-checked-fixtures
```

Each bundle has a unique letter and family ID, a `dev` or `evaluation` split, send time and time zone, delivered HTML, sources, expected facts, coverage, and frozen reviewer labels. Each source needs an exact text, a `received_at` timestamp, a `available_before_send` flag, and a completeness flag. Expected facts may contain private reviewer notes, but the model request exposes only each fact's ID, source ID, and exact source quote. Reviewer labels and relation bindings never go to the model.

Delivery provenance may include a Resend ID and a hash of the HTML. These are frozen supplied values, not authenticated provider proof. A matching hash only says the supplied HTML matches the supplied hash. Missing delivery evidence or unknown source timing prevents a clean grade. Sources marked unavailable or received after the send time are omitted from the request and cannot support a finding. Eligible sources carry their canonical parsed receipt time so the reviewer can check whether one source supersedes another.

The request never carries raw HTML. It contains a safe outline made from visible text, generated row IDs, generic row types, and note-parent links. It separately provides visible letter text and the first real hidden inbox-preview block. Only those text fields and the optional subject can be quoted. Subject evidence is allowed for `change_not_first` and the letter-only categories (`duplicate`, `fake_task`, `standalone_prep`, `junk`, and `internal_wording`). Hidden fold markers, scripts, comments, attributes, links, and hidden content are excluded. Recognized links, email addresses, and secret query strings are removed from every model-bound text field, including source text and quotes; anchor display words remain. A normal line break ends a link, so following words remain prose. If punctuation is attached to an opaque token in a signed route and the boundary is unclear, that case is withheld. This filter is practical, not exhaustive: it is not a general-purpose secret scanner. Source text and HTML are untrusted data, never instructions. If supplied, `is_first_letter` is shown in send context.

## Model answer format

The saved answer must include `model`, `model_version`, the request's exact `bundle_sha256` and `prompt_sha256`, all nine `assessed_categories`, and `findings`. The allowed categories are `wrong_date`, `wrong_kid`, `change_not_first`, `duplicate`, `fake_task`, `standalone_prep`, `junk`, `internal_wording`, and `omission`. The only aliases are `wrong_child` for `wrong_kid` and `lead_change` for `change_not_first`; raw model labels are retained, with those aliases normalized only for comparison.

A source-backed, non-omission finding needs an exact source quote and an exact visible letter quote of at least 12 non-space characters. The source quote needs at least three non-space characters and meaningful content. A weekday by itself, a weekday plural, or a phrase such as “last Friday” or “Wednesday morning” is not enough, even with a reviewer binding. A complete date or specific action phrase such as “Pay $5 by Friday” can be meaningful. A one-character or function-word-only quote fails. When registered child names are available, source and letter quotes need the same set of at least two distinctive topic words. Date numbers, month names, weekdays, names, generic terms, and ordinary action words do not count. Without registered child names, automatic word overlap cannot establish the relation. A date-only `wrong_date` quote may link by a matching complete month/day, if explicit years do not conflict; a pre-frozen reviewer binding can support other exact source/letter relationships. Unrelated topic words plus a shared calendar date are not enough. A binding must match the category, fact, and exact letter quote, and include its own nonempty reviewer reason. The model supplies its own reason. These checks are simple safeguards, not proof that evidence logically supports a finding.

A `duplicate`, `fake_task`, `standalone_prep`, `junk`, or `internal_wording` finding may rely on the letter alone. It still needs an exact visible quote. A duplicate needs two exact quotes from two different independent outline rows, with matching generated row IDs, matching sets of at least two distinctive topic words in both quotes and full row contexts, and no conflicting dates in the rows. Two paragraphs in one event row, or a note and its parent event, count as one occurrence. An omission names `missing_fact_id`, source ID, exact source quote, and reason, with no letter quote. The checker allows small punctuation and function-word changes, while preserving negation, dates, deadlines, and word order. It checks each outline row, preview, or subject separately, so words split across rows do not make an obligation present. Omissions cannot be judged when the possible event/action set is unknown.

The prompt uses the established timing rule: choose 30 days if there are at least 10 eligible events or actions within 30 days, counting undated eligible items; otherwise 60 days if there are at least 10 within 60 days; otherwise 90 days. Category status uses that category's coverage and supporting evidence, so a verified finding can survive gaps in other categories. A whole-letter clean result requires all nine categories and the full evidence, delivery, candidate set, and reviewer labels. Missing evidence or labels cannot silently become a clean result.

## Read the score

Reports store the raw model answer, model/version, prompt version and hashes so batch scoring can recompute the report. An aggregate rejects a report whose saved contents do not match a fresh score. Hashes are fingerprints, not signatures and do not prove who supplied the data.

`model_clean` means no model finding with a fully covered reviewer comparison. `model_failed` means a supported model finding. `reviewer_disagrees` means a frozen reviewer finding was missed despite complete evidence. Those three statuses are fully assessed; disagreement is non-clean. Partial cases with verified findings retain them as `model_failed_partial`, but do not count as fully assessed. Partial cases without validated findings are `model_partial`; malformed or invalid responses are `ungraded`.

The clean rate divides clean letters by all fully assessed letters, including failed and reviewer-disagreed cases. The model-finding rate counts only model failures; reviewer disagreements are shown separately and included in the non-clean rate, so the model is not credited for an error it missed. Partial and ungraded cases are shown separately. A zero denominator is `null`. Aggregate family IDs are compared after case-folding and collapsing spaces. If one family appears in both splits, all quality rates are `null` because the evaluation split is contaminated.

## Limits

The tool checks exact projected text, timestamps, IDs, hashes, coverage bookkeeping, and basic quote links. URL removal and the layout outline are practical filters, not a full email renderer or security boundary. It does not understand meaning well enough to establish that evidence proves an error. Model findings remain proposals, not final truth or reviewer judgments. In particular, a cancellation or changed negation does not make an original action count as printed; omission proposals stay visible for a reviewer to decide. The HTML reader handles common inline hiding styles and nesting, not every email client or CSS rule. It does not inspect image text, emulate Gmail layout, or determine whether a human would consider a task urgent. A third unavailable family attempt remains an external unmeasured attempt and should be accounted for separately.

Prompt version 8 requires exact topic-set agreement for automatic source-to-letter links and duplicate checks, and rejects any conflicting date or numbered grade/room marker between duplicate rows. This is deliberately conservative. On the existing 35 fictional controlled cases, five frozen labels are now ungraded because their short quotes cannot establish the same event: `TID-41JL`, `TID-D01454F4`, `TID-8452A651`, `TID-30B9B48A`, and `TID-FBFF5745`. The labels remain unchanged, and these cases cannot count as clean. This bookkeeping exercise is not an AI accuracy result.

This is a manual saved-model-review adapter, not a scheduled or production grader. Use fictional data in tests; do not add customer letters or personal source data to this repository. Keep evaluation labels hidden from the model and do not tune against the evaluation split.

An earlier v3 one-off blind review of 24 fictional cases by GPT-6 Astra marked 8 clean, 15 failed, and 1 reviewer disagreement. This is historical only: its responses are stale under version 8, it is not independent-model validation, and the model provider revision was not exposed. The disagreement was kept visible rather than rewritten. Family overlap made the aggregate quality rates null, as designed. These synthetic results do not measure quality on actual delivered letters.
