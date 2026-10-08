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

## Earlier v5 validation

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

## Current v6 validation

v6 replaces destructive greedy link cleanup with matched link spans. Ordinary
questions, colon labels, neighbouring words and dates stay in every model text
surface. An uncertain wrapped boundary raises an explicit projection error;
no model request is produced and compare cannot claim a clean assessment.
Unambiguous split domains, reset/pair paths, IP and Unicode domains, layered
encodings and split email addresses are covered with fictional probes.

Fact links exclude more action verbs, date abbreviations and uncertain
title-case full names. Omission validation matches a sequence inside a sentence
or clause, canonicalizes negative contractions, keeps calendar dates atomic,
and permits only an explicit by/on deadline to move from front to end. It does
not pool words or negations across clauses. Visible text outside existing rows
now gets its own outline block. Weekday-only short quotes are rejected.

Historical model responses and gold labels are unchanged. The current fictional
generator is unchanged in this round; its disclosed v5 author bindings and
excursion wording remain controlled fixture inputs, not new model results.
The v6 prompt hash makes all previously saved responses stale. No AI accuracy
evaluation or production data fetch is part of these regression tests.

Later v6 independent probes found overlapping continuation spans and ambiguous
sentence punctuation. Matched spans are merged before deletion, and uncertain
link/domain sentence boundaries stop projection instead of swallowing words.
Honorifics and email-adjacent labels/parentheses are preserved. Signed relative
paths use a multi-segment path rule that does not treat grades or fractions as
links. Unknown opaque data/urn forms stop projection; actual hierarchical
schemes and data URIs are recognized.

Without valid registered child names, automatic source-letter relations now
require an existing exact private frozen reviewer binding, except for the narrow
complete date-only rule. No word-count threshold can distinguish an arbitrary
unregistered full name from an event topic. Duplicate proposals without a valid
registry are ungraded because the current binding format cannot establish a
two-row relation. With a valid registry, at least two distinctive content anchors
must survive name, verb and date exclusion. Invalid/empty/blank registries do
not authorize automatic matching. The request and report expose only registry
availability; private registry names and bindings are not sent to the model.

This conservatively downgrades six existing fictional controlled cases to
ungraded: TID-41JL (duplicate), TID-D01454F4 (child identity), TID-8452A651
(opening time), TID-30B9B48A (closure correction), TID-FBFF5745 (invented date),
and TID-92501DF5 (garden date). Their gold, generator and historical model
responses remain unchanged; no bindings are invented to restore an apparent
success. These are validation-policy changes, not model accuracy measurements.
Adversative clauses are checked separately, so an exact printed obligation is
not an omission; its contradiction can be reviewed under another category.
Leading by/on deadline commas retain weekday, named-month or numeric dates;
calendar dates stay atomic and explicit years cannot silently change.
