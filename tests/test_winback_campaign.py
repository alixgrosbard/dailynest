"""Tests for the win-back send lane (DISARMED, segment-preview first).

Covers:
  - the branded email: exact locked copy, first-name personalization,
    no em-dash / no emoji in the rendered output;
  - the disengaged-segment query: excludes the test cohort + cancelled +
    non-paying, ranks most-disengaged first;
  - the dry-run script path sends NOTHING (send fn not called);
  - the --execute path sends ONLY to the explicit passed list;
  - the admin endpoint gating (fail-closed without ADMIN_KEY).
"""

import os
import re
import sys
import importlib

import pytest
from tests.neutral_db import session as neutral_session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_service
from database import Database


# ----- emoji scan: any non-ASCII char outside the small set of typographic
# punctuation we deliberately use (·, &middot; renders as a dot etc.). The
# rendered HTML uses HTML entities for those, so the raw string should be
# pure ASCII apart from nothing — assert no emoji code points.
_EMOJI_RE = re.compile(
    '[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF←-⇿✀-➿]')


# ============================================================= email copy

def test_winback_html_carries_exact_copy_and_first_name():
    html = email_service._build_winback_v2_html('Sarah')
    assert 'Hi Sarah,' in html
    # Each locked sentence fragment must be present verbatim.
    assert "over the past couple of weeks, some of your daily digests weren't good enough." in html
    assert "A few had repeated items, missing camp dates, or didn't show up at all." in html
    assert "That's on me, and I'm sorry." in html
    assert "Here's what changed this week." in html
    assert "It pulls out the real things (picture day, the first day of camp, the form that's due) and leaves the noise out." in html
    assert "nothing reaches your inbox now unless it passes a quality check first." in html
    assert "Your next few digests should feel different. If anything still looks off, just reply. It comes straight to me." in html
    assert "Thanks for sticking with us." in html
    # Signed Alix (no last name, per voice rules).
    assert 'Alix' in html


def test_winback_html_first_name_fallback():
    html = email_service._build_winback_v2_html('')
    assert 'Hi there,' in html


def test_winback_html_has_no_em_dash_or_emoji():
    html = email_service._build_winback_v2_html('Sarah')
    assert '—' not in html, 'no em-dash in customer-visible copy'
    assert '&mdash;' not in html
    assert not _EMOJI_RE.search(html), 'no emoji in customer-visible copy'


def test_winback_text_fallback_matches_copy_no_emdash():
    txt = email_service._build_winback_text('Sarah')
    assert 'Hi Sarah,' in txt
    assert "That's on me, and I'm sorry." in txt
    assert '—' not in txt
    assert not _EMOJI_RE.search(txt)


def test_send_winback_email_uses_fixed_reply_to(monkeypatch):
    """Reply-To routes to hi@dailynest.io (founder's real reply address),
    set by send_email's fixed reply_to — verify the send goes through that
    path with the locked subject."""
    captured = {}

    def fake_send_email(**kw):
        captured.update(kw)
        return {'id': 'msg-1'}

    monkeypatch.setattr(email_service, 'send_email', fake_send_email)
    monkeypatch.setenv('WINBACK_APPROVED', '1')  # founder approval gate
    email_service.send_winback_email('parent@example.com', 'Sarah Smith')
    assert captured['to'] == 'parent@example.com'
    assert captured['subject'] == 'A note from Alix at DailyNest'
    assert 'Hi Sarah,' in captured['html_body']  # first name from display_name


def test_send_winback_email_blocked_without_approval(monkeypatch):
    """Founder directive 2026-06-13: customer-campaign sends are hard-blocked
    in code until WINBACK_APPROVED is set. send_winback_email must RAISE (and
    never call send_email) when approval is absent."""
    import pytest
    called = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: called.append(kw))
    monkeypatch.delenv('WINBACK_APPROVED', raising=False)
    with pytest.raises(RuntimeError, match='WINBACK_APPROVED'):
        email_service.send_winback_email('parent@example.com', 'Sarah Smith')
    assert called == []  # nothing sent


# ============================================================= segment query

def _paying_user(db, email, name='X', sub='sub_1'):
    uid = db.create_user(email, f'g-{email}', name)
    db.update_user_billing(uid, stripe_subscription_id=sub)
    return uid


def _insert_digest(db, user_id, sent_days_ago=1, opened=False):
    n = int(sent_days_ago)
    opened_expr = (f"datetime('now', '-{n} days')" if opened else 'NULL')
    with neutral_session(db) as conn:
        conn.execute(
            f"""INSERT INTO digest_history
                (user_id, email_count, items_extracted, digest_content,
                 sent_at, opened_at)
                VALUES (?, 1, 1, '<html>x</html>',
                        datetime('now', '-{n} days'), {opened_expr})""",
            (user_id,),
        )
        conn.commit()


def test_segment_excludes_test_cohort(temp_db):
    db = temp_db
    _paying_user(db, 'alixgrosbard@gmail.com', 'Alix')   # founder = excluded
    cust = _paying_user(db, 'customer@example.com', 'Cust')
    _insert_digest(db, cust, sent_days_ago=2, opened=False)

    seg = db.disengaged_winback_segment(
        days_back=21, exclude_emails={'alixgrosbard@gmail.com'})
    emails = [r['email'] for r in seg['segment']]
    assert 'alixgrosbard@gmail.com' not in emails
    assert 'customer@example.com' in emails
    assert seg['open_data_available'] is True


def test_segment_excludes_cancelled_and_nonpaying(temp_db):
    db = temp_db
    # cancelled (is_active=0)
    can = _paying_user(db, 'cancelled@example.com', 'C')
    db.update_user(can, is_active=0)
    # non-paying: no subscription, not grandfathered, no live trial
    db.create_user('freeloader@example.com', 'g-free', 'F')
    # paying customer should appear
    pay = _paying_user(db, 'paying@example.com', 'P')
    _insert_digest(db, pay, sent_days_ago=3, opened=False)

    seg = db.disengaged_winback_segment(days_back=21, exclude_emails=set())
    emails = [r['email'] for r in seg['segment']]
    assert 'cancelled@example.com' not in emails
    assert 'freeloader@example.com' not in emails
    assert 'paying@example.com' in emails


def test_segment_grandfathered_and_trial_count_as_paying(temp_db):
    db = temp_db
    gf = db.create_user('grand@example.com', 'g-gf', 'G')
    db.update_user(gf, grandfathered=1)
    tr = db.create_user('trial@example.com', 'g-tr', 'T')
    db.update_user(tr, trial_ends_at="2099-01-01 00:00:00")

    seg = db.disengaged_winback_segment(days_back=21, exclude_emails=set())
    emails = {r['email'] for r in seg['segment']}
    assert 'grand@example.com' in emails
    assert 'trial@example.com' in emails


def test_segment_ranks_most_disengaged_first(temp_db):
    db = temp_db
    # zero-open customer (most disengaged)
    z = _paying_user(db, 'zero@example.com', 'Z', sub='sub_z')
    _insert_digest(db, z, sent_days_ago=2, opened=False)
    _insert_digest(db, z, sent_days_ago=4, opened=False)
    # engaged customer (opened both)
    e = _paying_user(db, 'engaged@example.com', 'E', sub='sub_e')
    _insert_digest(db, e, sent_days_ago=2, opened=True)
    _insert_digest(db, e, sent_days_ago=4, opened=True)
    # no-send customer (also unengaged, ranked with zero-open group)
    _paying_user(db, 'nosend@example.com', 'N', sub='sub_n')

    seg = db.disengaged_winback_segment(days_back=21, exclude_emails=set())
    order = [r['email'] for r in seg['segment']]
    # engaged (opened all) must be LAST
    assert order[-1] == 'engaged@example.com'
    # zero-open + no-send come before the engaged one
    assert order.index('zero@example.com') < order.index('engaged@example.com')
    assert order.index('nosend@example.com') < order.index('engaged@example.com')
    # reason strings explain qualification
    by_email = {r['email']: r for r in seg['segment']}
    assert 'opened none' in by_email['zero@example.com']['reason']
    assert 'No digests sent' in by_email['nosend@example.com']['reason']


# ============================================================= script paths

def _load_script():
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'scripts', 'winback_campaign.py')
    spec = importlib.util.spec_from_file_location('winback_campaign', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_dry_run_sends_nothing(temp_db, temp_dir, monkeypatch):
    db = temp_db
    cust = _paying_user(db, 'customer@example.com', 'Cust')
    _insert_digest(db, cust, sent_days_ago=2, opened=False)

    mod = _load_script()
    # point the script's Database() at the temp db
    monkeypatch.setattr(mod, 'Database', lambda *a, **k: db)
    # render the sample into temp_dir (don't pollute the repo's scratch/)
    monkeypatch.setattr(mod, '_render_sample',
                        lambda seg: os.path.join(temp_dir, 'sample.html'))

    sent = []
    monkeypatch.setattr(mod.email_service, 'send_winback_email',
                        lambda *a, **k: sent.append(a))

    monkeypatch.setattr(sys, 'argv', ['winback_campaign.py'])  # no --execute
    mod.main()
    assert sent == [], 'dry-run must send nothing'


def test_execute_requires_segment_and_to(temp_db, monkeypatch):
    db = temp_db
    mod = _load_script()
    monkeypatch.setattr(mod, 'Database', lambda *a, **k: db)
    sent = []
    monkeypatch.setattr(mod.email_service, 'send_winback_email',
                        lambda *a, **k: sent.append(a))

    # --execute without --segment -> refuses (SystemExit)
    monkeypatch.setattr(sys, 'argv', ['winback_campaign.py', '--execute'])
    with pytest.raises(SystemExit):
        mod.main()
    assert sent == []

    # --execute --segment but no --to -> refuses
    monkeypatch.setattr(sys, 'argv',
                        ['winback_campaign.py', '--execute', '--segment', '5'])
    with pytest.raises(SystemExit):
        mod.main()
    assert sent == []


def test_execute_sends_only_to_explicit_list(temp_db, monkeypatch):
    db = temp_db
    _paying_user(db, 'a@example.com', 'A')
    _paying_user(db, 'b@example.com', 'B')
    _paying_user(db, 'c@example.com', 'C')

    mod = _load_script()
    monkeypatch.setattr(mod, 'Database', lambda *a, **k: db)
    recipients = []
    monkeypatch.setattr(mod.email_service, 'send_winback_email',
                        lambda email, name=None: recipients.append(email))

    # Pass two explicit recipients; one founder address must be dropped.
    monkeypatch.setattr(sys, 'argv', [
        'winback_campaign.py', '--execute', '--segment', '10',
        '--to', 'a@example.com', '--to', 'b@example.com',
        '--to', 'alixgrosbard@gmail.com'])
    mod.main()
    assert set(recipients) == {'a@example.com', 'b@example.com'}
    assert 'alixgrosbard@gmail.com' not in recipients
    assert 'c@example.com' not in recipients, 'must not send to non-passed customers'


def test_execute_respects_segment_cap(temp_db, monkeypatch):
    db = temp_db
    mod = _load_script()
    monkeypatch.setattr(mod, 'Database', lambda *a, **k: db)
    recipients = []
    monkeypatch.setattr(mod.email_service, 'send_winback_email',
                        lambda email, name=None: recipients.append(email))
    monkeypatch.setattr(sys, 'argv', [
        'winback_campaign.py', '--execute', '--segment', '1',
        '--to', 'a@example.com', '--to', 'b@example.com'])
    mod.main()
    assert len(recipients) == 1, 'segment cap must bound the send'


# ============================================================= admin endpoint

def test_admin_winback_segment_fails_closed_without_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    resp = client.get('/admin/winback/segment')
    assert resp.status_code == 404


def test_admin_winback_segment_fails_closed_when_unset(client, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    resp = client.get('/admin/winback/segment?key=anything')
    assert resp.status_code == 404


def test_admin_winback_segment_returns_json_with_key(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    cust = _paying_user(temp_db, 'customer@example.com', 'Cust')
    _insert_digest(temp_db, cust, sent_days_ago=2, opened=False)
    resp = client.get('/admin/winback/segment?key=k-test')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['open_data_available'] is True
    emails = [r['email'] for r in data['segment']]
    assert 'customer@example.com' in emails
    assert 'alixgrosbard@gmail.com' not in emails  # founder excluded
