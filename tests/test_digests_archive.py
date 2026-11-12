"""Past-digests archive page (GET /digests).

Lists every digest we've sent this household, newest first, each row linking to
the existing view_digest page. Households share state, so a partner sees the
household's digests (resolved through the state owner). The home 'Past digests'
row now points at this archive instead of only the latest digest.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')


def _make_user(temp_db, email='arch@example.com', gid='g-arch-1', role='primary'):
    uid = temp_db.create_user(email, gid, 'Arch')
    # grandfathered=1 clears the onboarding_required billing gate (no Stripe).
    temp_db.update_user(uid, onboarding_complete=1, is_active=1,
                        display_name='Arch', grandfathered=1)
    if role != 'primary':
        with temp_db._connection() as conn:
            conn.cursor().execute("UPDATE users SET role = ? WHERE id = ?",
                                  (role, uid))
            conn.commit()
    return uid


def _seed_digest(temp_db, user_id, sent_at, subject, content='<p>d</p>',
                 opened_at=None, opens_count=0):
    """Insert one digest_history row with an explicit sent_at so ordering and
    date labels are deterministic (log_digest stamps CURRENT_TIMESTAMP)."""
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO digest_history
               (user_id, sent_at, email_count, items_extracted, digest_content,
                subject, opened_at, opens_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, sent_at, 3, 2, content, subject, opened_at, opens_count))
        conn.commit()
        # cursor.lastrowid is a SQLite-ism (0 on Postgres): read the id back.
        cur.execute("SELECT max(id) FROM digest_history WHERE user_id = ?",
                    (user_id,))
        return cur.fetchone()[0]


# --------------------------------------------------------------- render + order

def test_archive_renders_rows_newest_first(app, temp_db):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    id_old = _seed_digest(temp_db, uid, '2026-07-14 11:00:00', 'Older digest')
    id_mid = _seed_digest(temp_db, uid, '2026-07-15 11:00:00', 'Middle digest')
    id_new = _seed_digest(temp_db, uid, '2026-07-16 11:00:00', 'Newest digest')
    with app.test_request_context('/digests'):
        session['user_id'] = uid
        html = ws.digests_archive()
    # All three subjects present.
    assert 'Older digest' in html
    assert 'Middle digest' in html
    assert 'Newest digest' in html
    # Newest first: the newest subject appears before the oldest in the HTML.
    assert html.index('Newest digest') < html.index('Older digest')
    # Rows link to view_digest by id.
    assert f'/digest/{id_new}' in html
    assert f'/digest/{id_old}' in html
    # A friendly weekday date label is rendered.
    assert 'Thursday, July 16' in html  # 2026-07-16 is a Thursday


def test_archive_empty_state(app, temp_db):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db, email='empty@example.com', gid='g-arch-empty')
    with app.test_request_context('/digests'):
        session['user_id'] = uid
        html = ws.digests_archive()
    assert 'No digests yet' in html


def test_archive_opened_indicator(app, temp_db):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db, email='open@example.com', gid='g-arch-open')
    _seed_digest(temp_db, uid, '2026-07-16 11:00:00', 'Opened one',
                 opened_at='2026-07-16 12:00:00', opens_count=2)
    _seed_digest(temp_db, uid, '2026-07-15 11:00:00', 'Unopened one')
    with app.test_request_context('/digests'):
        session['user_id'] = uid
        html = ws.digests_archive()
    assert 'Opened' in html


def test_archive_caps_at_60_with_note(app, temp_db):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db, email='cap@example.com', gid='g-arch-cap')
    for i in range(65):
        # Distinct increasing timestamps.
        _seed_digest(temp_db, uid, f'2026-05-{(i % 28) + 1:02d} '
                                   f'{i // 28:02d}:00:00', f'Digest {i}')
    with app.test_request_context('/digests'):
        session['user_id'] = uid
        html = ws.digests_archive()
    # Cap note present when more than 60 exist.
    assert 'most recent 60' in html


# ----------------------------------------------------------------- household

def test_partner_sees_household_digests(app, temp_db):
    """A household partner sees the digests owned by the household primary and
    can open them (view_digest resolves the state owner)."""
    import web_server as ws
    from flask import session
    primary = _make_user(temp_db, email='primary@example.com', gid='g-arch-prim')
    hh_id = temp_db.insert_household(
        primary_user_id=primary, billing_tier='individual',
        stripe_subscription_id='sub_arch', timezone='America/New_York',
        digest_time='07:00', digest_frequency='daily', digest_days='everyday')
    temp_db.update_user(primary, household_id=hh_id, role='primary')
    partner = _make_user(temp_db, email='partner@example.com', gid='g-arch-part',
                         role='partner')
    temp_db.update_user(partner, household_id=hh_id)

    did = _seed_digest(temp_db, primary, '2026-07-16 11:00:00',
                       'Household digest', content='<p>hh</p>')

    # Partner sees it in the archive.
    with app.test_request_context('/digests'):
        session['user_id'] = partner
        html = ws.digests_archive()
    assert 'Household digest' in html
    assert f'/digest/{did}' in html

    # Partner can open it (view_digest resolves the state owner).
    with app.test_request_context(f'/digest/{did}'):
        session['user_id'] = partner
        resp = ws.view_digest(did)
    body = resp.get_data(as_text=True)
    assert '&lt;p&gt;hh&lt;/p&gt;' in body  # stored letter now sits in a sandboxed srcdoc


def test_partner_prepairing_digests_still_reachable(app, temp_db):
    """Regression (hub review): a partner who had their own account BEFORE
    pairing has digests stored under their own user_id. The archive must union
    those with the household's, and old view_digest links to them must keep
    working (fallback to the session user's own id)."""
    import web_server as ws
    from flask import session
    primary = _make_user(temp_db, email='prim2@example.com', gid='g-arch-prim2')
    hh_id = temp_db.insert_household(
        primary_user_id=primary, billing_tier='individual',
        stripe_subscription_id='sub_arch2', timezone='America/New_York',
        digest_time='07:00', digest_frequency='daily', digest_days='everyday')
    temp_db.update_user(primary, household_id=hh_id, role='primary')
    partner = _make_user(temp_db, email='part2@example.com', gid='g-arch-part2',
                         role='partner')
    temp_db.update_user(partner, household_id=hh_id)

    # Pre-pairing digest under the PARTNER's own id; household digest under
    # the primary's.
    pre_id = _seed_digest(temp_db, partner, '2026-06-01 11:00:00',
                          'Pre-pairing digest', content='<p>pre</p>')
    hh_did = _seed_digest(temp_db, primary, '2026-07-16 11:00:00',
                          'Household digest 2', content='<p>hh2</p>')

    # Archive shows BOTH, newest (household) first.
    with app.test_request_context('/digests'):
        session['user_id'] = partner
        html = ws.digests_archive()
    assert 'Household digest 2' in html
    assert 'Pre-pairing digest' in html
    assert html.index('Household digest 2') < html.index('Pre-pairing digest')

    # The old link to the pre-pairing digest still opens.
    with app.test_request_context(f'/digest/{pre_id}'):
        session['user_id'] = partner
        resp = ws.view_digest(pre_id)
    assert '&lt;p&gt;pre&lt;/p&gt;' in resp.get_data(as_text=True)


# -------------------------------------------------------- home row is repointed

def test_home_row_points_to_archive():
    here = os.path.dirname(__file__)
    path = os.path.join(here, '..', 'templates', 'home_v4.html')
    with open(path, encoding='utf-8') as f:
        tpl = f.read()
    assert "url_for('digests_archive')" in tpl
    # The old direct-to-latest link is gone from the Past digests row.
    assert "view_digest', digest_id=latest_digest_id" not in tpl
