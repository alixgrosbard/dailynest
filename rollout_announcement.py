"""One-shot rollout announcement email — sent on May 1, 2026 to users
who received their digest in the v1 layout earlier today, before the
v2 gate flipped.

Design intent: a brand-conformant editorial moment, not a marketing
blast. Same chrome as the v2 digest (cream paper, Fraunces hairline,
Nunito body, italic-blue closer headline). Survey card embedded for
users who haven't answered or dismissed.

Triggered manually via /admin/rollout-announce; not part of the
scheduled send pipeline. Suppresses on rollout_announce_sent_at so
re-triggers are no-ops per user.
"""

import html as _html
import os
from datetime import datetime
from typing import Dict


def _esc(value) -> str:
    if value is None:
        return ''
    return _html.escape(str(value), quote=True)


def build_announcement_html(user: Dict, base_url: str, db) -> str:
    """Render the rollout announcement email for a single user.

    Includes the in-digest survey card when the user hasn't answered
    or dismissed the survey yet — same suppression logic as the
    digest path. Once a user clicks the survey from this email and
    answers, the digest version of the card also stops appearing.
    """
    first_name = ''
    disp = (user.get('display_name') or '').strip()
    if disp:
        first_name = disp.split()[0]

    # Survey card + intro paragraph. The intro paragraph and the card
    # render together — when the user has already answered or dismissed,
    # both are suppressed cleanly so we don't leave an orphan intro
    # ("we'd love a quick favor!") with no question after it.
    survey_intro_html = ''
    survey_html = ''
    try:
        state = db.get_survey_state(user['id'])
        if not state.get('answered_at') and not state.get('dismissed_at'):
            survey_intro_html = (
                '<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;font-size:17px;'
                'line-height:1.65;color:#2A2A33;margin:32px 0 0 0;">'
                'To help perfect the new model, I&rsquo;m asking for a quick favor &mdash; '
                'please answer this one question below to let us know if and when your '
                'kids\' schools send weekly recap emails.</p>'
            )
            from digest_sender import signed_survey_url
            answer_url = signed_survey_url(base_url, user['id'], '/survey/recap-cadence')
            skip_url = answer_url.replace('/survey/recap-cadence?', '/survey/skip?')
            survey_html = (
                '<div style="background:#F8F0E6;border:1px solid #E4DCD0;border-radius:14px;'
                'padding:18px 22px;margin:18px 0 0 0;">'
                '<div style="font-family:Nunito,-apple-system,sans-serif;font-size:12px;'
                'font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;'
                'margin-bottom:8px;">DailyNest is asking</div>'
                '<p style="font-family:\'Fraunces\',Georgia,serif;font-weight:400;font-size:16px;'
                'line-height:1.5;color:#1a1a1f;margin:0 0 14px 0;">'
                'Do you receive a weekly recap email from your kid\'s school? '
                'Takes 10 seconds.</p>'
                f'<a href="{answer_url}" style="display:inline-block;background:#4A7AE5;color:white;'
                'font-family:Nunito,sans-serif;font-size:13px;font-weight:700;padding:9px 18px;'
                'border-radius:100px;text-decoration:none;margin-right:10px;">'
                'Answer in 10 seconds &rarr;</a>'
                f'<a href="{skip_url}" style="display:inline-block;'
                'font-family:Nunito,sans-serif;font-size:13px;font-weight:600;color:#8a8a94;'
                'text-decoration:none;padding:9px 6px;">Skip</a>'
                '</div>'
            )
    except Exception as e:
        print(f"[rollout] Could not build survey card for {user.get('id')}: {e}")

    greeting = f"Hi {_esc(first_name)}," if first_name else "Hi there,"

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light only">
<title>A fresh look at DailyNest</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,300;0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 24px !important; padding-right: 24px !important; }}
    .dn-headline {{ font-size: 28px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<div style="display:none;overflow:hidden;line-height:1;max-height:0;max-width:0;opacity:0;font-size:1px;color:#FDF8F3;">
A fresh look at DailyNest. We&rsquo;ve been turning the digest into something that lasts.&nbsp;&nbsp;&nbsp;
</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
<tr><td align="center" style="padding:40px 16px;">
<table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
<tr><td class="dn-pad" style="padding:0 28px;">

<div style="margin:0 0 36px 0;line-height:0;">
  <img src="{base_url}/static/brand/logo-horizontal.svg" alt="DailyNest" width="168" height="44"
       style="display:block;width:168px;height:auto;max-width:168px;" />
</div>

<div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;
            letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">What&rsquo;s new</div>

<h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:300;font-size:36px;
    line-height:1.1;letter-spacing:-1px;color:#E8726A;margin:0 0 22px 0;">
  A fresh look at DailyNest.
  <em style="font-style:italic;font-weight:300;color:#4A7AE5;">And one quick favor.</em>
</h1>

<p style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:17px;line-height:1.65;
          color:#2A2A33;margin:0 0 18px 0;">
  {greeting} Thank you for being an early DailyNest user! You&rsquo;ll soon receive another digest that
  will look and feel different. We&rsquo;ve been quietly turning DailyNest from a digest tool into
  a memory product for your family.
</p>

<p style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-weight:400;font-size:16px;
          line-height:1.6;color:#4A4A52;margin:0 0 24px 0;">
  Three things you&rsquo;ll start seeing:
</p>

<ul style="font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.65;color:#2A2A33;
           margin:0 0 28px 0;padding:0 0 0 22px;">
  <li style="margin-bottom:8px;">A cleaner daily digest with a real headline that summarizes your day in one line.</li>
  <li style="margin-bottom:8px;">A new per-kid timeline page that captures the moments worth remembering &mdash;
      field trips, teachers, friends mentioned in school emails.</li>
  <li>A Saturday weekly recap (rolling out soon) that pulls your kids&rsquo; week from their teachers&rsquo; updates
      into a single magazine-style email.</li>
</ul>

<div style="margin:32px 0 8px 0;">
  <a href="{base_url}/dashboard"
     style="display:inline-block;background:#4A7AE5;color:white;text-decoration:none;
            font-family:Nunito,sans-serif;font-size:14px;font-weight:700;
            padding:12px 24px;border-radius:100px;letter-spacing:0.2px;">
    Open Dashboard &rarr;
  </a>
</div>

{survey_intro_html}
{survey_html}

<p style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-weight:400;font-size:16px;
          line-height:1.65;color:#4A4A52;margin:32px 0 0 0;">
  I&rsquo;d love to know what you think &mdash; please reply to this email with any feedback.
</p>

<div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:48px 0 22px;">&nbsp;</div>

<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
  <tr><td style="font-family:Nunito,sans-serif;font-size:13px;font-weight:600;color:#4A7AE5;line-height:1.5;">
    <a href="{base_url}/dashboard" style="color:#4A7AE5;text-decoration:none;">Open Dashboard</a>
    <span style="color:#8a8a94;font-weight:400;">&nbsp; &middot; &nbsp;</span>
    <a href="{base_url}/settings" style="color:#4A7AE5;text-decoration:none;">Settings</a>
    <span style="color:#8a8a94;font-weight:400;">&nbsp; &middot; &nbsp;</span>
    <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a></td></tr>
  <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;padding-top:10px;">
    <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a></td></tr>
</table>

</td></tr></table></td></tr></table>
</body></html>"""


def send_to_user(user_id: str, db, base_url: str = 'https://dailynest.io') -> Dict:
    """Send the rollout announcement to a single user. Returns a status
    dict {sent, error, suppressed_reason}. Sets rollout_announce_sent_at
    on success so re-triggers are no-ops.
    """
    user = db.get_user(user_id)
    if not user:
        return {'sent': False, 'error': 'user_not_found'}
    if user.get('rollout_announce_sent_at'):
        return {'sent': False, 'suppressed_reason': 'already_sent', 'sent_at': user['rollout_announce_sent_at']}
    if not user.get('is_active'):
        return {'sent': False, 'suppressed_reason': 'paused'}

    html_body = build_announcement_html(user, base_url, db)
    text_body = (
        f"Hi {user.get('display_name', '').split()[0] if user.get('display_name') else 'there'},\n\n"
        "Earlier today you got the usual DailyNest digest. Tonight's will look — and feel — different.\n\n"
        "Three things you'll start seeing:\n"
        "  - A cleaner daily digest with a real headline that summarizes your day in one line\n"
        "  - A new per-kid timeline page capturing the moments worth remembering\n"
        "  - A Saturday weekly recap (rolling out soon) pulling your kids' week from their teachers' updates\n\n"
        f"Open Dashboard: {base_url}/dashboard\n\n"
        "— DailyNest"
    )

    try:
        from email_service import send_email
        send_email(
            to=user['email'],
            subject="A fresh look at DailyNest",
            html_body=html_body,
            text_body=text_body,
            extra_headers={
                'List-Unsubscribe': '<https://dailynest.io/settings>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                # Note: Reply-To: hi@dailynest.io is already set globally
                # in email_service.send_email's payload, so a reply goes
                # to the team inbox by default. No explicit header needed.
            },
        )
    except Exception as e:
        return {'sent': False, 'error': str(e)}

    # Mark sent so re-triggers skip this user
    try:
        with db._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET rollout_announce_sent_at = CURRENT_TIMESTAMP WHERE id = ?",
                (user_id,),
            )
    except Exception as e:
        # Email already went; logging the marker failed — re-trigger
        # could double-send. Acceptable risk vs. failing the whole call.
        print(f"[rollout] Sent to {user_id} but failed to mark sent_at: {e}")

    return {'sent': True, 'email': user['email']}


def list_eligible_user_ids(db) -> list:
    """Return user_ids who:
      - have NOT already received the rollout announcement
      - are still active (not paused)

    Sends to EVERY active customer, regardless of whether their digest
    has fired today. The new copy ("Thank you for being an early
    DailyNest user! You'll soon receive another digest that will look
    and feel different.") works for users who already saw the new
    format AND for evening users who'll see it for the first time
    tonight. Single broadcast, single suppression timestamp.
    """
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id FROM users
               WHERE (rollout_announce_sent_at IS NULL OR rollout_announce_sent_at = '')
                 AND is_active = 1
            """
        )
        return [row[0] for row in cursor.fetchall()]
