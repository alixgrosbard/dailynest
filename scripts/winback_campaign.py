"""
Win-back note from Alix to the MOST-DISENGAGED paying customers.

DISARMED BY DEFAULT. Founder-approved 2026-06-13 but timed: HOLD ~3 days, then
send to the most-disengaged accounts FIRST (not a blast). This script is built
ready so a real send is one step when she says go — but the default mode sends
NOTHING. It is a manual script the founder triggers; it is NOT wired into any
boot hook or cron.

Usage:
    # DRY-RUN (default): print the disengaged segment + render one sample
    # email to scratch/, send nothing.
    python scripts/winback_campaign.py

    # Real send — requires BOTH an explicit --execute AND a --segment cap,
    # and even then only sends to the addresses you pass in --to. Without
    # --to it refuses (no implicit blast).
    python scripts/winback_campaign.py --execute --segment 25 \
        --to a@example.com --to b@example.com ...

Segment definition (read-only; see database.disengaged_winback_segment):
  - active, paying customers (is_active=1 AND (real subscription OR
    grandfathered OR still in free trial))
  - EXCLUDING the test cohort (radar_preview.PREVIEW_ALLOWLIST + founder)
  - "disengaged" ranked by recent open signal (open data EXISTS via
    digest_history.opened_at): zero-open accounts first, then ascending open
    rate. Accounts with no digests sent in the window are included and flagged.

The dry-run prints emails + per-account qualification reason + count, and
writes ONE sample rendered email to scratch/winback_sample.html. No DB writes
ever (this script never marks anyone — re-running is safe).
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
import email_service


def _test_cohort_emails():
    """The accounts to EXCLUDE: the radar preview test bed + the founder.
    Guarded import so a refactor in radar_preview can't break the script —
    worst case the exclusion shrinks to the founder, which only risks NOT
    sending to a friendly (never the reverse)."""
    emails = {'alixgrosbard@gmail.com'}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception as e:
        print(f"[winback] could not import PREVIEW_ALLOWLIST ({e}); "
              "excluding founder only")
    return {(e or '').lower().strip() for e in emails}


def _print_segment(seg):
    print(f"\nDisengaged segment (open data available: "
          f"{seg['open_data_available']}), window = {seg['days_back']} days")
    print(f"Count: {seg['count']} (most-disengaged first)\n")
    for i, row in enumerate(seg['segment'], 1):
        print(f"  {i:>3}. {row['email']}")
        print(f"       sent={row['sent']} opened={row['opened']} "
              f"open_rate={row['open_rate_pct']}% "
              f"last_opened={row['last_opened_at'] or 'never'}")
        print(f"       why: {row['reason']}")


def _render_sample(seg):
    """Render ONE sample email to scratch/ so the founder can eyeball the
    branded copy before approving. Uses the first segment member's first name
    when available, else a representative 'Sarah'."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    scratch = os.path.join(repo, 'scratch')
    os.makedirs(scratch, exist_ok=True)
    sample_name = 'Sarah'
    html = email_service._build_winback_v2_html(sample_name)
    out = os.path.join(scratch, 'winback_sample.html')
    with open(out, 'w') as f:
        f.write(html)
    print(f"\nSample email rendered to: {out}")
    print(f"(first-name personalization shown with '{sample_name}'; "
          "real sends use each customer's first name, fallback 'there')")
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true',
                        help='Actually send. Requires --segment AND --to. '
                             'Without this flag the script is a dry-run and '
                             'sends nothing.')
    parser.add_argument('--segment', type=int, default=None,
                        help='Required for --execute: cap on how many of the '
                             'passed --to recipients to send to (a safety '
                             'ceiling, never an implicit segment expansion).')
    parser.add_argument('--to', action='append', default=[],
                        help='Explicit recipient email. Repeatable. A real '
                             'send ONLY goes to addresses passed here.')
    parser.add_argument('--days', type=int, default=21,
                        help='Engagement window for ranking (default 21).')
    args = parser.parse_args()

    db = Database()
    exclude = _test_cohort_emails()
    seg = db.disengaged_winback_segment(days_back=args.days,
                                        exclude_emails=exclude)

    if not args.execute:
        print("[DRY-RUN] No emails will be sent. (Pass --execute --segment N "
              "--to <addr> ... to send.)")
        print(f"[DRY-RUN] Excluding test cohort: {sorted(exclude)}")
        _print_segment(seg)
        _render_sample(seg)
        return

    # ---- EXECUTE path: heavily gated ----
    if args.segment is None:
        print("REFUSING: --execute requires --segment <cap>.")
        sys.exit(1)
    if not args.to:
        print("REFUSING: --execute requires at least one --to <email>. "
              "This script never blasts the whole segment implicitly.")
        sys.exit(1)

    # Only send to the explicitly-passed list, and never above the cap. The
    # test cohort is hard-excluded even if someone passes it on --to.
    requested = [e.strip() for e in args.to if e.strip()]
    recipients = [e for e in requested if e.lower() not in exclude][:args.segment]
    dropped_cohort = [e for e in requested if e.lower() in exclude]
    if dropped_cohort:
        print(f"Skipping test-cohort addresses passed on --to: {dropped_cohort}")

    print(f"[EXECUTE] Sending the win-back note to {len(recipients)} "
          f"recipient(s) (cap {args.segment}):")
    for e in recipients:
        print(f"  -> {e}")

    # Look up each recipient's first name from the users row for
    # personalization (fallback 'there' handled in the builder).
    sent = 0
    for email_addr in recipients:
        try:
            user = db.get_user_by_email(email_addr)
            name = (user or {}).get('display_name') if user else None
            email_service.send_winback_email(email_addr, name)
            sent += 1
        except Exception as e:
            print(f"     ERROR sending to {email_addr}: {e}")
        time.sleep(0.3)  # gentle rate limit (Resend is permissive)

    print(f"\nDone. Sent: {sent}/{len(recipients)}")


if __name__ == '__main__':
    main()
