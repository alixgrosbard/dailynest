"""Code-queued test digest sends — the founder's "send me tests anytime" lane.

The founder gave standing authorization for validation sends of her own
digests (old engine + new-engine preview side by side). Claude has no
ADMIN_KEY (deliberately), so the trigger rides the deploy pipeline instead:
add an entry to TEST_SEND_QUEUE, push, and the next boot runs it exactly
once. The full per-user pipeline runs, so the production digest goes to the
listed address ONLY (never co-parents/recipients) and the radar preview hook
fires for allowlisted accounts — both emails arrive together.

Safety:
- Each entry has a unique send_key; a durable DB claim (INSERT OR IGNORE on
  the primary key) makes processing exactly-once across boots, deploys, and
  the old/new instance overlap during a rolling deploy (shared disk DB).
- Only addresses in radar_preview.PREVIEW_ALLOWLIST may be queued — this
  lane exists for the founder/test-bed accounts, never customers.
- Everything is fail-open and runs in a daemon thread at boot; a failure
  logs and never affects serving.
"""

from __future__ import annotations

# Queue entries: (send_key, email). send_key must be globally unique forever
# (date + sequence letter by convention). Processed entries can be pruned on
# any later cleanup pass; leaving them here is harmless (claims are durable).
TEST_SEND_QUEUE = (
    ('founder-2026-06-11-a', 'alixgrosbard@gmail.com'),
    # Before-morning validation for the 2026-06-12 overnight batch (general
    # same-source fold + one-thing/banner correction): when the deploy boots,
    # the founder gets BOTH emails (old digest self-only + NEW preview)
    # before the 7 AM fleet.
    ('founder-2026-06-12-a', 'alixgrosbard@gmail.com'),
    # Final pre-fleet validation: the six-defect batch (tz anchor, festival
    # guard, Coming-Up fold, Benny one-email-one-row, past-row filter,
    # calendar-boilerplate strip).
    ('founder-2026-06-12-b', 'alixgrosbard@gmail.com'),
    # Extract-powered rebuild validation (2026-06-12): on deploy boot the
    # one-time radar reset fires, the 14-day backfill extracts her real
    # mail, the resolver builds the store, and BOTH emails send to her.
    ('founder-2026-06-12-c', 'alixgrosbard@gmail.com'),
    # Stage 0 of the new-engine rollout (founder authorized "do a test send
    # tonight whenever the architecture is tested and ready"): both emails
    # on the current architecture, paired with the preview probe entry
    # preview-probe-2026-06-13-a in account_diagnostics so the send arrives
    # WITH the full-trace verification report. The per-day send claim
    # (radar_preview.SEND_CLAIM_FMT) guarantees exactly one NEW email even
    # though both lanes call run_preview on the same boot.
    ('founder-2026-06-13-a', 'alixgrosbard@gmail.com'),
)


def process_queued_test_sends(db=None, runner=None):
    """Run every unclaimed queue entry exactly once. Returns a summary dict.

    `db` and `runner` are injectable for tests; production uses Database()
    and main.run_digest_for_user.
    """
    summary = {'sent': 0, 'skipped': 0, 'errors': 0}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        if db is None:
            from database import Database
            db = Database()
        for send_key, email in TEST_SEND_QUEUE:
            try:
                norm = (email or '').lower().strip()
                if norm not in PREVIEW_ALLOWLIST:
                    print(f"[code-test-send] {send_key}: {norm} not in "
                          "PREVIEW_ALLOWLIST — refused")
                    summary['skipped'] += 1
                    continue
                user = db.get_user_by_email(norm)
                if not user:
                    print(f"[code-test-send] {send_key}: no user {norm}")
                    summary['skipped'] += 1
                    continue
                if not db.claim_code_test_send(send_key, norm):
                    summary['skipped'] += 1
                    continue
                print(f"[code-test-send] {send_key}: sending test digest "
                      f"to {norm} (self only)")
                if runner is None:
                    from main import run_digest_for_user
                    runner = run_digest_for_user
                job_id = db.create_digest_job(user['id'],
                                              trigger_source='code_test')
                runner(
                    user['id'], recipient_emails=[norm], job_id=job_id,
                    _job_trigger_source='code_test')
                summary['sent'] += 1
            except Exception as e:        # noqa: BLE001 — fail-open per entry
                print(f"[code-test-send] {send_key} failed (non-fatal): {e}")
                summary['errors'] += 1
    except Exception as e:                # noqa: BLE001 — fail-open wholesale
        print(f"[code-test-send] processor failed (non-fatal): {e}")
        summary['errors'] += 1
    return summary
