# Fictional source-checked challenge fixtures

Run `generate_synthetic_bundles.py --output-dir <directory>` to write the
fictional bundles as JSON. Every source and Resend message identifier is
synthetic. The private reviewer labels and facts exist for local comparison
tests only. The request builder strips those labels and keeps only the allowed
fact fields.

The generator has 35 cases across the original controls and later challenge
rounds. Every bundle now has a fictional child roster containing Maya, Noah,
and Leo, so these cases exercise normal registry-available matching. Separate
core tests still cover absent and malformed rosters. The names are not sent as
a roster field to the reviewer.

The version-7 challenge tests use controlled responses to check the grader's
plumbing. They do not measure AI accuracy. The 40-entry school-email corpus in
`tests/test_source_checked_grader_school_emails.py` checks ordinary source
wording, dates, common email markup, and nearby links through full request and
comparison. Against the saved `a2d441d9` grader, 8 of 40 examples failed. Five
could not produce a request: three had ambiguous link boundaries, and two
rejected source quotes after table or definition-list spacing was lost. Three
others still allowed a clean result after changing or dropping the expected
fact: `fee=$5`, `Due=Oct9`, and `25%ad`. The current version-7 test retains all
40 expected facts and completes a clean controlled comparison. This is a
hand-built regression corpus, not Claude's review corpus and not a real email
accuracy result. The Zoom, Paperless Post, and other provider names appear only
in fictional text; this corpus does not test actual provider-generated email.

## Historical saved responses

`review_v3_responses.json` preserves the 24 raw responses from `challenge-v3-r2`
byte-for-byte. That same-model run was not an independent external review. A
separate fresh agent did not see the labels, but that still does not meet the
independent-review or third-provider requirement. The model version was not
exposed. Those old responses remain history only. The saved-review test proves
they are stale under version 7 and the grader rejects them rather than treating
them as version-7 results. Do not rewrite the artifact or describe it as a
fresh review.

The historical v3 round had 24 assessed cases: 8 clean, 15 failed, and 1 where
the reviewer and frozen fixture labels differed; 0 were ungraded. It proposed
17 evidence-checked findings: 15 matched frozen labels, it missed the
first-letter change, and it added two proposals (`fake_task` on standalone
preparation and `internal_wording` on preview text). The dev and evaluation
sets shared one fictional family, so all quality rates were null. These counts
describe that synthetic run only. They are not a real-letter accuracy claim.

Version 7 preserves the earlier challenge themes: relative dates, corrected
calendar/email conflicts, undated “Also mentioned” rows, subject ordering,
answer-format injection, current preview text, signed-link cleanup, and false
common-word, omission, and duplicate proposals. It also retains non-overlap
and deliberate family-overlap evaluation controls. Cancellation wording stays
a candidate for adjudication when the source does not establish that the
obligation was conveyed unchanged. The grader must not mechanically reject an
omission proposal as already conveyed just because a cancelled item appears in
the letter.

No production source is fetched, no customer email is sent, and no new AI
responses are created by these tests. No real-letter clean rate is claimed.
