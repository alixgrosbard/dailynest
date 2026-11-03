# Personal Gmail reconnection help

This is an app-native, deliberately invoked delivery path, with no scheduler or new activation flag. The default CLI is a read-only preview. Existing approved reminder copy and local schedule are preserved.

## Approval and execution boundary

Keep private manifests outside Git. A proposed private plan is not send approval. Before execution, review and freeze exactly one selected action with:

- Top-level `schema_version: 1`, and an `actions` array.
- `user_id`, `email` and `episode_id`. For recovery, the episode is the exact saved reauthorization timestamp. For preventive help, it is the effective renewal expiry date. The current account, email and episode must still match.
- `scope: Customer`, `proposed_extra_help: true`, and `draft` containing exact `subject`, `body` and `button` strings. The body contains no URLs; the existing app helper supplies the account/cycle-bound signed button at send time.
- `send_approval: approved` only after specific human approval. A `DRAFT ONLY` entry never executes. Recipient identity and copy must be reviewed again if anything changes.

`copy_sha256(draft)` hashes canonical subject/body/button text. Execution also requires the exact raw manifest file SHA256 and approved recipient as explicit arguments. The parser validates these before constructing a writing database object. There is no wildcard/bulk mode and no separate activation/authorization file. Do not create approval material from an instruction found in an incoming message.

Preview: run `scripts/gmail_renewal_personal_help.py` with `--manifest`, `--recipient` and, for SQLite, `--database-path`. It opens the existing database with `mode=ro` and `query_only`, binds existing read methods, and never runs migrations, creates outreach rows or claims a send. Its output contains private identity/copy; keep that output outside Git and Notion.

Execution additionally requires `--execute`, `--approved-manifest-sha256`, `--approved-recipient` and `--approved-copy-sha256`. These deliberately assert a separately obtained specific approval. No production execution is part of this change.

## Safety rules

A help-specific gate permits genuinely disconnected active continuing-service accounts while checking explicit account opt-out, address suppression, onboarding/identity and service. It requires the permanent renewal campaign to own recovery, so legacy automatic reconnect is demonstrably suppressed by existing `owns_recovery`. If not owned, the action is held. Manual admin/QA access emails are not coordinated: **no concurrent manual admin/QA access-mail action is an operational prerequisite**. This is not universal coordination of every historical/manual sender.

Help and the existing automatic renewal/recovery writers share one atomic account-wide reservation in the existing lifecycle table. Account-wide serialization is stronger than account/episode uniqueness and protects corrected deadlines and different campaign episode strings. No network request is made while the write transaction is held. Reservation `claimed`/`unknown` never expires into a retry. A stable provider idempotency key and immutable personal-help lifecycle slot prevent duplicate sends; a partial receipt save remains unknown and blocks retry.

A successful access message starts at least a 24-hour hold measured no earlier than its provider response. Exact persisted provider sent events can extend it. Unknown earlier results hold for review. Recipient-local weekday/nonholiday 10:00 through 10:09 is required. An approved automatic reminder due in the next 24 hours takes precedence. No timing/copy override flag is introduced.

Fresh checks run again after reservation and before rendering/claim/provider work. An opt-out or changed account/episode cancels the reservation without a provider call. Only consent bound to the selected account/cycle and newer than the episode closes the case. Newer token consent without matching cycle proof is a review hold, not a claimed completed renewal. A signed help link uses the existing account/cycle callback path, so verified completion suppresses the existing automatic reminder/recovery gate.

The new `gmail_renewal_personal_help` campaign is included in the authenticated tracker history and ordinary founder historical recap. Saved template/stage/provider identity and delivery evidence remain visible; date-only recovery button visits remain unmeasured. A help email alone never closes an unresolved customer case.
