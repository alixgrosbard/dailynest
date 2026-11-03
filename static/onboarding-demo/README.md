# Illustrative onboarding sample

This is an optional, static example linked from the normal Gmail connection
screen. All names, emails, weekdays, and briefing rows are fictional and
hand-authored. The rows are not parser output and have not been verified by the
DailyNest extraction pipeline. The visible disclosure calls it an illustrative
sample, not the visitor's inbox or a live scan.

The school, camp, and soccer cases preserve their source corrections, deadlines,
packing lists, and unrelated-group examples. Search, read/unread status, stars,
folder navigation, and source dialogs operate on those in-memory examples only.
There are no email fields, storage calls, network actions, or fake OAuth handoffs.
Search text and interaction state disappear when the page closes.

Every return link uses `/onboard/connect`, the existing session-preserving
connection route. With no saved family, that route redirects to the kid form.
OAuth, finish-later, pricing, and attribution continue through the existing app
routes. The sample does not start any of those actions itself.

The Gmail-style mailbox is an illustrative interface. The surrounding page uses
DailyNest's logo and brand colors. Fonts use the existing same-origin font proxy.

## Local review

Run `python3 scripts/preview_onboarding.py --port 8766` from the repository root,
then open `http://127.0.0.1:8766/onboard/connect`. This preview imports no production
application code or credentials, removes analytics from the real base template,
and blocks network actions and form submissions with a preview-only CSP.

Focused checks: `python3 -m pytest -q tests/test_connect_simple.py` and
`node --check static/onboarding-demo/app.js` / `gmail.js`.
