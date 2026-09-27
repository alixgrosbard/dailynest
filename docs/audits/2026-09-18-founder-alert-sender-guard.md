# Review new email send paths before they ship

The test in `tests/test_founder_alert_inventory.py` compares named email call sites with the classified manifest in `tests/fixtures/founder_alert_sender_inventory.json`. Adding, removing, renaming, or increasing calls fails the check until the change is reviewed and the manifest updated. Moving lines or changing an import alias does not require a snapshot update.

The manifest is a review checklist, not a runtime switch. It does not stop sending mail, establish delivery, or make all alerts useful. No notification policy changes come from this guard itself.

## Covered

- Git-tracked Python files outside `tests/` and `eval/`, including scripts. New files become covered when Git tracks them, including in CI.
- Calls named `send_email`, `send_alert_email`, `_send_admin_alert`, `enqueue_account_alert`, `queue_signup_alert`, `queue_gmail_status_alert`, and `queue_recovery_alert`.
- Imports using another name, attribute calls such as `email_service.send_email`, and simple assignments such as `send = send_alert_email`.
- Separate enclosing function and class names, including nested functions, with a count for each module/function/helper group.

Synthetic detector tests cover import aliases, nested functions, attribute calls, conditional sender assignments, repeated calls, line shifts, and non-call references. The repository test scans actual source rather than searching source strings.

## How classifications work

Each entry states recipient intent and current policy or remaining audit debt. `founder` means an operational or review report to the founder, `customer` means communication to a customer or invited recipient, `mixed` means the same call site handles customer and explicit review/preview delivery, `manual-test` means an explicitly invoked preview or pilot artifact, and `transport` means an adapter whose caller owns the policy. Founder-signed messages to customers are customer mail.

Do not classify every `send_email` call as a founder alert. In particular, the direct `admin_feature_announce` call is its preview branch, while customer feature-campaign delivery uses a separate helper. `DigestSender.generate_and_send` includes customer delivery and explicit review redirection. Founder account queue callbacks and customer lifecycle transport are recorded as adapters, not evidence that every callback origin is discovered.

On failure, review the added or removed paths in the assertion output. Confirm recipient intent, trigger, duplicate and failure handling, customer consequences, and whether the report belongs in the requested daily business summary. Update the exact manifest entries only after reviewing the change. Do not regenerate categories blindly from file names or helper names.

## Boundaries

This is conservative syntax matching, not whole-program execution analysis. It cannot prove which branches run or which address a variable holds. It does not follow arbitrary callbacks, complex alias assignments, computed imports, dynamic `getattr`, arbitrary HTTP/SMTP calls, or a new transport/helper name missing from the covered set. A change to recipients, content, or policy that keeps the same call-site count still requires normal code review and behavioral tests.

The guard does not certify incident deduplication, durable retry, provider acceptance, delivered HTML, open rates, deployed flags, or scheduled operation. The broader alert audit and the requested daily business email remain separate work. Classifications are source-based and require parent review before merge; no production behavior or delivery proof is claimed.

## Business-report consolidation review

The previous scheduled morning report and its manual route no longer call the mail transport separately. Both use `business_report.send_business_report`, classified founder-only after inspecting its frozen request, shared daily identity, CAS claim, and provider-receipt handling. The exact manifest change removes those two old sites and adds one shared site. There are now 95 reviewed groups and 102 named calls, counted directly with high confidence; these remain static code counts, not production email volumes.
