"""Cohort comparison render — A1-on user vs A1-off user, same input emails.

Generates a side-by-side HTML report at /tmp/a1_cohort_comparison.html
showing what the Smart Scanner pre-filter outputs for each user when
both have the same dismiss_signals history. The asymmetry: A1-on user
gets emails from the dismissed sender suppressed; A1-off user does not.

Runs against an isolated /tmp/ SQLite. Production DB untouched.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

TEST_DB = f"/tmp/test_a1_cohort_{os.getpid()}.db"
os.environ['DATABASE_PATH'] = TEST_DB
os.environ['SECRET_KEY'] = 'test-secret-cohort'

if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from database import Database
from experiments import is_enabled
from smart_scanner import SmartScanner


def find_users_in_each_cohort():
    """Iterate through synthetic user_ids until we have one A1-on and one A1-off."""
    on_uid = off_uid = None
    for i in range(500):
        uid = f"cohort-test-user-{i:04d}"
        if is_enabled('dismiss_filter', uid):
            if on_uid is None:
                on_uid = uid
        else:
            if off_uid is None:
                off_uid = uid
        if on_uid and off_uid:
            return on_uid, off_uid
    raise RuntimeError("Could not find both cohorts within 500 synthetic ids")


def make_scanner(user_id, db):
    s = SmartScanner.__new__(SmartScanner)
    s.user_id = user_id
    s.db = db
    s.gmail = None
    s.service = None
    s.client = None
    s.model = 'test'
    s.batch_size = 50
    return s


def main():
    db = Database()
    on_uid_synthetic, off_uid_synthetic = find_users_in_each_cohort()
    print(f"Synthetic: A1-on uid → {on_uid_synthetic}")
    print(f"Synthetic: A1-off uid → {off_uid_synthetic}")

    # Create real DB user rows so DB methods work cleanly.
    on_user = db.create_user(email=f'{on_uid_synthetic}@test.com', google_id=f'gid-on', display_name='A1-On Mom')
    off_user = db.create_user(email=f'{off_uid_synthetic}@test.com', google_id=f'gid-off', display_name='A1-Off Mom')
    print(f"DB user_ids: on={on_user[:8]}..., off={off_user[:8]}...")

    # The DB user_ids are random uuids — they won't naturally land in
    # the deterministic cohorts we want. So patch is_enabled for this
    # script: on_user → True, off_user → False.
    import experiments as _exp
    _orig = _exp.is_enabled

    def patched(experiment, uid):
        if experiment == 'dismiss_filter':
            if uid == on_user:
                return True
            if uid == off_user:
                return False
        return _orig(experiment, uid)
    _exp.is_enabled = patched

    # Seed the SAME dismiss history for both users — 3 dismisses from
    # the same school domain in the last week.
    spammy_domain = 'reminder-spam.school-portal.org'
    import sqlite3
    direct = sqlite3.connect(TEST_DB)
    for u in (on_user, off_user):
        for i in range(3):
            direct.execute(
                "INSERT INTO dismiss_signals (user_id, item_kind, item_id, "
                "sender_domain, sender_normalized, dismissed_at) "
                "VALUES (?, 'event', ?, ?, ?, datetime('now', '-7 days'))",
                (u, f'old-item-{u[:6]}-{i}', spammy_domain,
                 f'noreply{i}@{spammy_domain}'),
            )
    direct.commit()
    direct.close()

    # Build the input email batch — what the next scan would see.
    # Mix of spammy (dismiss-rule target) + clean kid emails.
    today_emails = [
        {
            'id': 'gmail-msg-1', 'sender': f'School Portal <noreply@{spammy_domain}>',
            'subject': 'Weekly newsletter — Lots of updates',
            'snippet': 'Read about field trips, fundraisers, and more.',
        },
        {
            'id': 'gmail-msg-2', 'sender': f'School Portal <events@{spammy_domain}>',
            'subject': 'Spring fundraiser — buy your tickets',
            'snippet': 'Don\'t miss the spring fundraiser!',
        },
        {
            'id': 'gmail-msg-3', 'sender': 'Mrs. Chen <chen@parkside-elementary.edu>',
            'subject': 'Field trip permission slip due Friday',
            'snippet': 'Please sign and return.',
        },
        {
            'id': 'gmail-msg-4', 'sender': 'Coach Mike <coach@youthsoccer.com>',
            'subject': 'Practice moved to 4pm Tuesday',
            'snippet': 'Heads up on the change.',
        },
        {
            'id': 'gmail-msg-5', 'sender': 'PTA <pta@parkside-elementary.edu>',
            'subject': 'Volunteer signup — Picture day',
            'snippet': 'We need 3 more volunteers.',
        },
    ]

    # Run pre-filter for each cohort.
    on_auto, on_classify = make_scanner(on_user, db)._keyword_pre_filter(today_emails)
    off_auto, off_classify = make_scanner(off_user, db)._keyword_pre_filter(today_emails)

    # The "suppressed" set for each user = emails that were neither
    # auto-included nor sent for classification.
    all_ids = {e['id'] for e in today_emails}
    on_processed = set(on_auto) | {e['id'] for e in on_classify}
    off_processed = set(off_auto) | {e['id'] for e in off_classify}
    on_suppressed = all_ids - on_processed
    off_suppressed = all_ids - off_processed

    print()
    print(f"A1-on user processed: {len(on_processed)} / {len(today_emails)} (suppressed: {sorted(on_suppressed)})")
    print(f"A1-off user processed: {len(off_processed)} / {len(today_emails)} (suppressed: {sorted(off_suppressed)})")

    # Render an HTML report side-by-side.
    def email_card(e, status, color):
        return (
            f'<div class="email" style="border-left:4px solid {color};">'
            f'<div class="status">{status}</div>'
            f'<div class="from">{e["sender"]}</div>'
            f'<div class="subj">{e["subject"]}</div>'
            f'<div class="snip">{e["snippet"]}</div>'
            f'</div>'
        )

    def render_column(label, auto_ids, classify, suppressed_ids):
        cards = []
        for e in today_emails:
            if e['id'] in suppressed_ids:
                cards.append(email_card(e, '🚫 SUPPRESSED (Tier 1: A1 dismiss-rule)', '#C04545'))
            elif e['id'] in auto_ids:
                cards.append(email_card(e, '✅ AUTO-INCLUDED', '#3E6020'))
            else:
                cards.append(email_card(e, '🤖 SENT TO LLM CLASSIFIER', '#4A7AE5'))
        return f'<div class="col"><h2>{label}</h2>' + ''.join(cards) + '</div>'

    summary_on = (
        f'{len(on_suppressed)} suppressed '
        f'· {len(on_auto)} auto-included '
        f'· {len(on_classify)} sent to LLM'
    )
    summary_off = (
        f'{len(off_suppressed)} suppressed '
        f'· {len(off_auto)} auto-included '
        f'· {len(off_classify)} sent to LLM'
    )

    html = f"""<!doctype html>
<html><head><meta charset="utf-8">
<title>A1 cohort comparison</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body {{ background:#FDF8F3; color:#1a1a1f; font-family:Nunito,sans-serif;
          margin:0; padding:30px 20px 60px; }}
  h1 {{ font-family:'Fraunces',Georgia,serif; font-weight:400;
        font-size:36px; line-height:1.15; margin:0 auto 6px;
        text-align:center; max-width:1100px; color:#E8726A; }}
  h1 em {{ font-style:italic; color:#4A7AE5; font-weight:400; }}
  .lead {{ font-family:'Fraunces',Georgia,serif; font-style:italic;
           font-size:15px; color:#8a8a94; text-align:center;
           margin:0 auto 32px; max-width:760px; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:24px;
           max-width:1100px; margin:0 auto; }}
  .col {{ background:white; border:1px solid #E4DCD0; border-radius:12px;
          padding:20px 22px; }}
  .col h2 {{ font-family:'Fraunces',Georgia,serif; font-weight:400;
             font-size:22px; margin:0 0 6px 0; }}
  .col .meta {{ font-family:Nunito,sans-serif; font-size:11px;
                font-weight:800; color:#8a8a94; letter-spacing:1.6px;
                text-transform:uppercase; margin-bottom:14px; }}
  .email {{ background:#FDF8F3; border-radius:6px; padding:10px 14px;
            margin:0 0 12px 0; }}
  .email .status {{ font-family:Nunito,sans-serif; font-size:10px;
                    font-weight:800; letter-spacing:1px; text-transform:uppercase;
                    color:#8a8a94; margin-bottom:4px; }}
  .email .from {{ font-family:Nunito,sans-serif; font-size:11px;
                   color:#4a4a52; font-weight:600; }}
  .email .subj {{ font-family:'Fraunces',Georgia,serif; font-size:15px;
                   color:#1a1a1f; margin:2px 0 4px; }}
  .email .snip {{ font-family:Nunito,sans-serif; font-size:12px;
                   color:#8a8a94; }}
  .summary {{ font-family:Nunito,sans-serif; font-size:11px; font-weight:700;
              color:#4a4a52; margin-top:14px; padding-top:10px;
              border-top:1px dashed #E4DCD0; letter-spacing:0.3px; }}
  .takeaway {{ background:white; border:1px solid #E4DCD0;
               border-left:3px solid #4A7AE5;
               border-radius:0 8px 8px 0;
               padding:14px 18px; max-width:1100px; margin:24px auto 0;
               font-family:'Fraunces',Georgia,serif; font-style:italic;
               font-size:14px; color:#4a4a52; line-height:1.5; }}
  .takeaway strong {{ font-style:normal; font-weight:700; color:#1a1a1f; }}
</style>
</head><body>
<h1>A1 cohort comparison. <em>Same input, different output.</em></h1>
<p class="lead">
  Both users have dismissed 3 emails from <code>{spammy_domain}</code> in the last week.
  Same scan input below. Watch what happens to <code>gmail-msg-1</code> and <code>gmail-msg-2</code>.
</p>
<div class="grid">
  {render_column(f'A1-on user · {on_user[:8]}…', on_auto, on_classify, on_suppressed)}
  {render_column(f'A1-off user · {off_user[:8]}…', off_auto, off_classify, off_suppressed)}
</div>
<div class="grid" style="margin-top:14px;">
  <div class="col"><div class="meta">Summary</div><div class="summary">{summary_on}</div></div>
  <div class="col"><div class="meta">Summary</div><div class="summary">{summary_off}</div></div>
</div>
<div class="takeaway">
  <strong>The asymmetry.</strong> The A1-on user's scan suppresses the two emails
  from <code>{spammy_domain}</code> at Tier 1 — no LLM call, no item extracted, no
  pollution of their digest. The A1-off user's scan sends them to classification as
  before. Suppressed emails get a <code>classification_outcomes</code> row with
  <code>classifier_decision = 'auto_suppressed_by_dismiss_rule'</code> for the kill-criteria
  measurement on June 5.
</div>
</body></html>
"""

    out = '/tmp/a1_cohort_comparison.html'
    with open(out, 'w') as f:
        f.write(html)
    print(f"\nWrote: {out}")
    print(f"  Open with: open {out}")

    # Cleanup
    _exp.is_enabled = _orig
    os.remove(TEST_DB)


if __name__ == '__main__':
    main()
