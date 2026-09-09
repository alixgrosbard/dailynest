#!/usr/bin/env python3
"""Build a private, offline preview of the briefing reliability pilot."""

import argparse
import ast
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


BANNER = (
    '<div style="background:#1A1A1F;color:white;padding:10px 16px;'
    'font:700 13px Nunito,Arial,sans-serif;text-align:center">'
    'Demo · fictional family · not sent · links are local and inactive</div>'
)


def _demo_banner(markup):
    return re.sub(r'(<body[^>]*>)', r'\1' + BANNER, markup, count=1,
                  flags=re.IGNORECASE)


def _sandbox_links(markup):
    markup = re.sub(
        r'<img\b[^>]*alt="DailyNest"[^>]*>',
        '<span style="font:700 24px Georgia,serif;color:#C77772">DailyNest</span>',
        markup, flags=re.IGNORECASE)
    markup = re.sub(r'href="[^"]*"', 'href="/demo/inactive"', markup)
    return re.sub(r'src="https?://[^"]*"', 'src="/demo/inactive"', markup)


def _source_template(name):
    tree = ast.parse((ROOT / 'web_server.py').read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name
                for target in node.targets):
            return ast.literal_eval(node.value)
    raise RuntimeError(f'missing {name} in web_server.py')


def build(output_dir: Path):
    from flask import render_template_string
    from briefing_changes import build_snapshot, strip_snapshot
    from database import Database
    from digest_sender import DigestSender
    from sms_moments import build_moment_text
    from flask import Flask
    edit_page_template = _source_template('EDIT_PAGE_TEMPLATE')
    edit_success_template = _source_template('EDIT_SUCCESS_TEMPLATE')
    app = Flask('briefing-upgrades-preview')

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dailynest-briefing-demo-') as tmp:
        db = Database(db_path=str(Path(tmp) / 'demo.db'))
        email = 'fictional.parent@example.test'
        user_id = db.create_user(email, 'fictional-google-id', 'Morgan')
        db.add_pending_event(
            event_id='demo-pickup', user_id=user_id, title='School pickup',
            start_time='2026-09-10 14:00:00', child_name='Avery',
            source_email_id='fictional-source')
        db.add_action_item(
            item_id='demo-form', task='Return the museum permission slip',
            user_id=user_id, deadline='2026-09-10', child_name='Avery',
            source_email_id='fictional-form')
        db.add_pending_event(
            event_id='demo-trip', user_id=user_id, title='Museum trip',
            start_time='2026-09-10 10:00:00', child_name='Avery',
            source_email_id='fictional-trip')

        os.environ['BRIEFING_UPGRADES_ENABLED'] = '1'
        os.environ['BRIEFING_UPGRADES_ALLOWLIST'] = email
        os.environ['SECRET_KEY'] = 'fictional-preview-only-secret'
        base_url = 'http://127.0.0.1:8765/demo'
        clock = datetime.fromisoformat('2026-09-09T07:00:00-04:00')
        previous_rows = [('event', {
            'event_id': 'demo-pickup', 'title': 'School pickup',
            'date': '2026-09-10', 'time': '3:15 PM', 'child': 'Avery',
            'source_email_id': 'fictional-source',
        }), ('action', {
            '_action_id': 'demo-form', 'task': 'Return the museum permission slip',
            'deadline': '2026-09-10', 'child': 'Avery',
            'source_email_id': 'fictional-form',
        })]
        current_rows = [('event', {
            'event_id': 'demo-pickup', 'title': 'School pickup',
            'date': '2026-09-10', 'time': '2:00 PM', 'child': 'Avery',
            'location': 'North entrance', 'source_email_id': 'fictional-source',
        }), previous_rows[1], ('event', {
            'event_id': 'demo-trip', 'title': 'Museum trip',
            'date': '2026-09-10', 'time': '10:00 AM', 'child': 'Avery',
            'source_email_id': 'fictional-trip',
        })]

        previous_trip = dict(current_rows[2][1], date='2026-09-11')
        previous_rows.append(('event', previous_trip))
        before = DigestSender(None, base_url, db, user_id=user_id)
        before._v2_local_now_cache = clock
        before_html = before._generate_html_v2_one_brain({
            '_one_brain_two_layer': True,
            'events': [previous_rows[0][1], previous_trip],
            'action_items': [],
        }, 2)

        after = DigestSender(None, base_url, db, user_id=user_id)
        after._v2_local_now_cache = clock
        after._briefing_changes_baseline = build_snapshot(
            previous_rows, '2026-09-08T07:00:00-04:00')
        after_html = after._generate_html_v2_one_brain({
            '_one_brain_two_layer': True,
            'events': [current_rows[0][1], current_rows[2][1]],
            'action_items': [],
        }, 2)

        # Exercise the real done state and persistence overlay in the temp DB.
        import oneshot_digest
        db.mark_action_done('demo-form')
        done_parsed = oneshot_digest.persist_one_brain_letter(db, user_id, {
            'events': [current_rows[0][1], current_rows[2][1]],
            'action_items': [current_rows[1][1]],
        }, base_url)
        done_parsed['_one_brain_two_layer'] = True
        done_sender = DigestSender(None, base_url, db, user_id=user_id)
        done_sender._v2_local_now_cache = clock
        done_html = done_sender._generate_html_v2_one_brain(done_parsed, 3)

        # Exercise the real correction and undo methods against the temp DB.
        decision_id = db.save_parent_item_correction(
            user_id, 'event', 'demo-pickup', new_date='2026-09-10 13:30:00')
        corrected = db.get_pending_event('demo-pickup')

        with app.app_context():
            picker_html = render_template_string(
                edit_page_template, item_title='School pickup',
                current_kid_label='AVERY',
                kid_options=[{'value': 'Avery', 'label': 'Avery',
                              'is_current': True},
                             {'value': 'Family', 'label': 'Family',
                              'is_current': False}],
                current_date_iso='2026-09-10', current_time='14:00',
                apply_url='/demo/correction-saved',
                remove_url='/demo/remove', series_stop_url=None)
            undo_html = render_template_string(
                edit_success_template, item_title='School pickup',
                kid_changed=False, new_kid_label='Avery', date_changed=True,
                new_date_label='Sep 10, 2026 at 1:30 pm', subhead='Date updated.',
                undo_url='/demo/undo')
        db.undo_parent_decision(
            user_id, decision_id, 'event', 'demo-pickup')
        restored = db.get_pending_event('demo-pickup')
        undo_state_html = f'''<!doctype html><html><body style="margin:0;background:#FDF8F3">
{BANNER}<main style="max-width:480px;margin:60px auto;font:16px Nunito,Arial,sans-serif">
<h1 style="font:40px Fraunces,Georgia,serif">Undo complete</h1>
<p>Scope: this School pickup occurrence only.</p>
<p>Stored after correction: {corrected.get('start_time')}</p>
<p>Stored after undo: {restored.get('start_time')}</p>
<p style="color:#8A8A94">These values were read back from the isolated demo database.</p>
</main></body></html>'''

        sms = build_moment_text([{
            'kind': 'schedule_shift', 'text': 'Pickup is at 2:00 PM',
            'kid': 'Avery',
        }])
        sms_html = f'''<!doctype html><html><body style="margin:0;background:#FDF8F3">
{BANNER}<main style="max-width:420px;margin:70px auto;font:16px Nunito,Arial,sans-serif">
<h1 style="font:36px Fraunces,Georgia,serif">Tonight's text</h1>
<div style="background:#DCE7FB;border-radius:22px;padding:16px 18px;line-height:1.45">{sms}</div>
<p style="color:#8A8A94">Preview only. No phone or provider was contacted.</p></main></body></html>'''

        pages = {
            'before.html': _sandbox_links(_demo_banner(strip_snapshot(before_html))),
            'after.html': _sandbox_links(_demo_banner(strip_snapshot(after_html))),
            'done.html': _sandbox_links(_demo_banner(strip_snapshot(done_html))),
            'correct.html': _sandbox_links(_demo_banner(picker_html)),
            'confirmation.html': _sandbox_links(_demo_banner(undo_html)),
            'undo.html': _sandbox_links(undo_state_html),
            'sms.html': sms_html,
        }
        for name, body in pages.items():
            (output_dir / name).write_text(body, encoding='utf-8')

    tabs = [('Yesterday’s briefing', 'before.html'),
            ('Today: see what changed', 'after.html')]
    buttons = ''.join(
        f'<button onclick="document.getElementById(\'preview-frame\').src=\'{href}\'">{label}</button>'
        for label, href in tabs)
    index = f'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>DailyNest briefing demo</title>
<style>body{{margin:0;background:#FDF8F3;font-family:Arial,sans-serif;display:flex;flex-direction:column;height:100vh}}header{{padding:18px 24px;background:white;border-bottom:1px solid #E4DCD0}}button{{margin:4px;padding:9px 13px;border:0;border-radius:20px;background:#4A7AE5;color:white;font-weight:700;cursor:pointer}}iframe{{width:100%;flex:1;min-height:0;border:0}}</style></head>
<body><header><strong>What changed: a new pickup time and a moved trip</strong><br>
<small>Fictional example. This is how the new box looks in the briefing.</small><br>{buttons}</header>
<iframe id="preview-frame" src="after.html"></iframe></body></html>'''
    (output_dir / 'index.html').write_text(index, encoding='utf-8')
    return output_dir / 'index.html'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path,
                        default=ROOT / 'artifacts' / 'briefing-upgrades-preview')
    args = parser.parse_args()
    print(build(args.output))
