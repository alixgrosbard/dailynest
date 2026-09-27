# Classroom sandbox

Run `python scripts/classroom_sandbox.py --output-dir /tmp/classroom-run`.

For an explicit provider rehearsal, supply the model credential to a standalone
process and opt in: `XAI_API_KEY=... python scripts/classroom_sandbox.py
--live-model --output-dir /tmp/classroom-live`. The live path resolves the
configured model and allows only the model provider through the safety guard.

Each run writes `decoded-sources.json`, `parsed.json`, raw model responses,
captured `.eml` files, their HTML and text parts, and `manifest.json`. The
checker is deliberately disabled with `check=False`; this rehearsal does not
test the external checker, scheduler, OAuth, Gmail delivery, Resend, or email
deliverability. The fake Gmail API returns the fixture messages regardless of
query semantics.

The second capture uses a fresh `DigestSender` and the stored classroom
receipts to rerender the same parsed letter, proving opening suppression. It
does not run the writer a second time. The process-wide environment and
network guards are for this standalone CLI and its tests only; never run them
inside the production web worker. Captures intentionally retain synthetic
`.invalid` links so source and recipient boundaries stay visible.

The default run uses synthetic MIME-backed Gmail responses, a deterministic
model fixture, a fresh temporary SQLite database, and a capture-only transport.
It does not use Gmail OAuth, the scheduler, production databases, Resend, or
any external provider. `--live-model` is a separate explicit path and requires
the safety guard plus the provider credential in the child environment. The
saved `.eml` files are captured artifacts, not delivered HTML and do not prove
email deliverability.
