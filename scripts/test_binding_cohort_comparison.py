"""Cohort comparison render — bound user vs control user, same email.

Generates /tmp/binding_cohort_comparison.html showing the asymmetry
in the parser prompt for two users:
  - Bound user has corrected soccerclub.com → Lucie via the Edit picker.
    Their next prompt includes the SENDER-KID ROUTING PRIORS block
    listing 'soccerclub.com → Lucie'.
  - Control user has no corrections. Their prompt has no binding block.

We can't run the actual LLM here (no API key, no email body simulation),
so the render shows the prompt deltas — what each user's parser sees
before the LLM is called. The asymmetry is the binding block; that's
what causes the attribution divergence at parse time.

Runs against an isolated /tmp/ SQLite. Production DB untouched.
"""

import os
import sys
import uuid
import sqlite3

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

TEST_DB = f"/tmp/test_binding_cohort_{os.getpid()}.db"
os.environ['DATABASE_PATH'] = TEST_DB
os.environ['SECRET_KEY'] = 'test-secret-binding-cohort'

if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

from database import Database
from claude_parser import ClaudeParser


def make_parser(user_id, kids, db):
    p = ClaudeParser.__new__(ClaudeParser)
    p.model = 'test'
    p.user_name = None
    p.priorities = []
    p.watch_keywords = []
    p.skip_topics = []
    p.known_children = [{'name': k} for k in kids]
    p.user_id = user_id
    p.db = db
    return p


def main():
    db = Database()

    # Bound user — has corrected soccerclub.com → Lucie via Edit picker.
    bound_user = db.create_user(email='bound@test.com', google_id='gb', display_name='Bound')
    db.add_child(bound_user, 'Jack')
    db.add_child(bound_user, 'Lucie')
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, user_id=bound_user,
        title='Soccer practice tomorrow',
        start_time='2026-05-15',
        description='', all_day=True, child_name='Jack',
        source_email_id='msg-soccer-bound-1',
        source_subject='Practice update',
        source_sender='Coach <coach@soccerclub.com>',
    )
    item = db.get_pending_event(eid)
    db.propagate_kid_correction(
        user_id=bound_user, item=item, from_kid='Jack', to_kid='Lucie',
    )

    # Control user — same kids registered, no corrections.
    control_user = db.create_user(email='control@test.com', google_id='gc', display_name='Control')
    db.add_child(control_user, 'Jack')
    db.add_child(control_user, 'Lucie')

    # Render the binding block for each.
    p_bound = make_parser(bound_user, ['Jack', 'Lucie'], db)
    p_control = make_parser(control_user, ['Jack', 'Lucie'], db)
    block_bound = p_bound._format_sender_kid_bindings_block()
    block_control = p_control._format_sender_kid_bindings_block()

    # Synthetic email sent to both users — same content, ambiguous on kid.
    incoming_email = {
        'sender': 'Coach <coach@soccerclub.com>',
        'subject': 'Reminder: practice this Saturday',
        'body': (
            "Hi parents,\n\n"
            "Quick reminder that practice is at 10 AM this Saturday at "
            "the field. Please bring water bottles. See you there!\n\n"
            "— Coach"
        ),
    }

    # The parser would be called with this email PLUS the prompt that
    # includes the binding block (for bound user) or doesn't (for control).
    # We render the asymmetry: same input, different prompt context,
    # different attribution behavior. Without running the actual LLM, we
    # show the prompt context difference — that's what drives the divergence.

    def expected_attribution_for(prompt_block, email):
        """Predict the parser's likely attribution behavior given the
        binding block and email content. This is a conservative prediction
        based on the prompt rules; the actual LLM may differ."""
        if 'soccerclub.com → Lucie' in prompt_block:
            # Email content doesn't name a registered kid → binding wins
            return 'Lucie', 'binding default applied (content silent on kid)'
        else:
            # No binding → parser falls back to text-based guess. Without
            # any kid-name signal in the email, parser typically picks
            # 'Family' or makes a best-effort guess. We label this as
            # ambiguous — could be Jack, Lucie, or Family.
            return 'unknown / Family', 'no binding; parser guesses from email content alone'

    bound_kid, bound_reason = expected_attribution_for(block_bound, incoming_email)
    control_kid, control_reason = expected_attribution_for(block_control, incoming_email)

    print(f"Bound user binding block (length={len(block_bound)} chars):")
    print(block_bound[:300] if block_bound else '(empty)')
    print()
    print(f"Control user binding block (length={len(block_control)} chars):")
    print(block_control[:300] if block_control else '(empty)')
    print()
    print(f"Bound user expected attribution: {bound_kid}")
    print(f"Control user expected attribution: {control_kid}")

    # Render side-by-side HTML.
    def email_card_block():
        body_lines = incoming_email['body'].split('\n')
        body_html = '<br>'.join([f"<span style='color:#1a1a1f;'>{line}</span>" for line in body_lines])
        return (
            f'<div class="incoming">'
            f'<div class="meta-key">FROM</div>'
            f'<div class="meta-val">{incoming_email["sender"]}</div>'
            f'<div class="meta-key">SUBJECT</div>'
            f'<div class="meta-val">{incoming_email["subject"]}</div>'
            f'<div class="meta-key">BODY</div>'
            f'<div class="email-body">{body_html}</div>'
            f'</div>'
        )

    def col(label, user_id, block_text, expected_kid, reason):
        block_section = (
            f'<pre class="prompt-block">{block_text}</pre>'
            if block_text else
            f'<div class="empty-block"><em>(empty — no SENDER-KID block in this user\'s prompt)</em></div>'
        )
        kid_color = '#3E6020' if expected_kid == 'Lucie' else '#A23E37'
        return (
            f'<div class="col">'
            f'<h2>{label}</h2>'
            f'<div class="meta">user_id: {user_id[:12]}…</div>'
            f'<div class="section-label">SENDER-KID ROUTING PRIORS in prompt:</div>'
            f'{block_section}'
            f'<div class="section-label">Expected attribution:</div>'
            f'<div class="attribution" style="color:{kid_color};">{expected_kid}</div>'
            f'<div class="reason">{reason}</div>'
            f'</div>'
        )

    html = f"""<!doctype html>
<html><head><meta charset="utf-8">
<title>Ship 1 cohort comparison — sender-kid binding</title>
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
           margin:0 auto 24px; max-width:760px; }}
  .incoming {{ max-width:1100px; margin:0 auto 24px; background:#FFF;
               border:1px solid #E4DCD0; border-radius:12px;
               padding:18px 22px; }}
  .incoming .meta-key {{ font-family:Nunito,sans-serif; font-size:10px;
                         font-weight:800; color:#8a8a94;
                         letter-spacing:1.6px; text-transform:uppercase;
                         margin-top:10px; }}
  .incoming .meta-val {{ font-family:Nunito,sans-serif; font-size:13px;
                         color:#1a1a1f; font-weight:600; }}
  .incoming .email-body {{ font-family:Nunito,sans-serif; font-size:13px;
                           color:#4a4a52; line-height:1.5;
                           white-space:pre-wrap; margin-top:6px;
                           background:#FDF8F3; padding:10px 12px;
                           border-radius:6px; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:24px;
           max-width:1100px; margin:0 auto; }}
  .col {{ background:white; border:1px solid #E4DCD0; border-radius:12px;
          padding:20px 22px; }}
  .col h2 {{ font-family:'Fraunces',Georgia,serif; font-weight:400;
             font-size:22px; margin:0 0 4px 0; }}
  .col .meta {{ font-family:Nunito,sans-serif; font-size:10px;
                font-weight:800; color:#8a8a94;
                letter-spacing:1.6px; text-transform:uppercase;
                margin-bottom:14px; }}
  .col .section-label {{ font-family:Nunito,sans-serif; font-size:10px;
                          font-weight:800; color:#4a4a52;
                          letter-spacing:1px; text-transform:uppercase;
                          margin:14px 0 6px; }}
  .prompt-block {{ background:#FDF8F3; border:1px solid #E4DCD0;
                    border-left:3px solid #4A7AE5;
                    border-radius:0 6px 6px 0;
                    padding:10px 14px; font-family:'Courier New',monospace;
                    font-size:11px; color:#1a1a1f; white-space:pre-wrap;
                    line-height:1.5; max-height:280px; overflow:auto; }}
  .empty-block {{ background:#FDF8F3; border:1px dashed #E4DCD0;
                   padding:14px; border-radius:6px;
                   color:#8a8a94; text-align:center;
                   font-family:'Fraunces',Georgia,serif; font-size:13px; }}
  .attribution {{ font-family:'Fraunces',Georgia,serif; font-weight:400;
                  font-style:italic; font-size:24px; margin-top:4px; }}
  .reason {{ font-family:'Fraunces',Georgia,serif; font-style:italic;
             font-size:12px; color:#8a8a94; margin-top:4px; }}
  .takeaway {{ background:white; border:1px solid #E4DCD0;
               border-left:3px solid #4A7AE5;
               border-radius:0 8px 8px 0;
               padding:14px 18px; max-width:1100px; margin:24px auto 0;
               font-family:'Fraunces',Georgia,serif; font-style:italic;
               font-size:14px; color:#4a4a52; line-height:1.55; }}
  .takeaway strong {{ font-style:normal; font-weight:700; color:#1a1a1f; }}
</style>
</head><body>
<h1>Ship 1 cohort comparison. <em>Same email, different prompt.</em></h1>
<p class="lead">
  Both users have Jack and Lucie registered. Bound user previously corrected
  a soccerclub.com email from Jack → Lucie via the Edit picker. Control user
  has no corrections. The asymmetry below shows what each user's parser
  context looks like for the next email from soccerclub.com.
</p>

<div class="incoming">
{email_card_block()}
</div>

<div class="grid">
  {col('Bound user', bound_user, block_bound, bound_kid, bound_reason)}
  {col('Control user', control_user, block_control, control_kid, control_reason)}
</div>

<div class="takeaway">
  <strong>The asymmetry.</strong> The bound user's prompt now contains a
  <code>SENDER-KID ROUTING PRIORS</code> block that explicitly tells the LLM
  to default attribution to Lucie when soccerclub.com emails are silent on
  kid identity (which this email is). The control user's prompt has no
  such hint — the LLM falls back to the email-content guess, which on a
  silent-on-kid email like this produces 'Family' or an unstable guess.
  Same email, materially different attribution. The "we'll learn from it"
  promise is now load-bearing on this prompt block — not just on entity
  overlap as it was before Ship 1.
</div>

</body></html>
"""

    out = '/tmp/binding_cohort_comparison.html'
    with open(out, 'w') as f:
        f.write(html)
    print()
    print(f"Wrote: {out}")
    print(f"  Open with: open {out}")

    os.remove(TEST_DB)


if __name__ == '__main__':
    main()
