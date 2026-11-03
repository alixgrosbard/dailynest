"""The letter names the weather town, with a small Change link to a ZIP box.

Alix 2026-10-01: "Roll that out for me with a small button to change the
city. It should lead to a place to enter a zip."
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import weather_line as wl
import weather_location as wloc
from tests.test_weather_line import _real_letter

OTHER = 'other-parent@example.com'


def _letter(tmp_path, email=OTHER):
    sender, parsed = _real_letter(tmp_path, email=email)
    sender._oneshot_path = True       # a live 2.0 letter
    return sender, parsed


SENTENCE = 'Today: 52° at drop-off, 61° by pickup, dry. Jacket.'


@pytest.fixture
def forecast(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'weather-secret')
    monkeypatch.setattr(wl, 'enabled_for', lambda email: True)
    monkeypatch.setattr(wl, 'line_for', lambda *a, **k: SENTENCE)
    monkeypatch.setattr(wl, 'place_for_zip',
                        lambda z, **k: {'city': 'Greenwich', 'state': 'CT'})


def test_flag_on_names_the_town_with_a_change_link(tmp_path, monkeypatch, forecast):
    monkeypatch.setenv(wloc.FLAG, '1')
    sender, parsed = _letter(tmp_path)
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text = sender._generate_text_one_brain(dict(parsed))
    url = wloc.change_url(sender.user_id)
    assert 'Weather for Greenwich, CT' in html
    assert '>Change</a>' in html and url.replace('&', '&amp;') in html
    assert html.index(wl.WEATHER_MARKER) < html.index('Weather for Greenwich')
    assert f'Weather for Greenwich, CT. Change it: {url}' in text
    assert text.index(SENTENCE) < text.index('Weather for Greenwich')


def test_flag_off_adds_nothing(tmp_path, monkeypatch, forecast):
    monkeypatch.delenv(wloc.FLAG, raising=False)
    sender, parsed = _letter(tmp_path)
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    text = sender._generate_text_one_brain(dict(parsed))
    assert SENTENCE.split(':')[1].strip() in text
    assert 'Weather for' not in html and 'Weather for' not in text
    assert '/weather/zip/' not in html


def test_no_forecast_means_no_town_line(tmp_path, monkeypatch, forecast):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setattr(wl, 'line_for', lambda *a, **k: '')
    sender, parsed = _letter(tmp_path)
    assert 'Weather for' not in sender._generate_html_v2_one_brain(dict(parsed), 1)


# ---- the ZIP page -------------------------------------------------------

@pytest.fixture
def account(tmp_path, monkeypatch):
    from database import Database
    path = str(tmp_path / 'zip.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'weather-secret')
    monkeypatch.setattr(wl, 'place_for_zip',
                        lambda z, **k: {'city': 'Frisco', 'state': 'TX'})
    db = Database(db_path=path)
    uid = db.create_user('parent@example.com', 'google-zip', 'P')
    db.update_user(uid, zip_code='75033', zip_code_source='admin')
    return db, uid


def _client():
    import web_server
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _path(uid):
    return wloc.change_url(uid).split('dailynest.io')[1]


def test_wrong_token_is_a_404_and_changes_nothing(account):
    db, uid = account
    with _client() as c:
        assert c.get(f'/weather/zip/{uid}?t=nope').status_code == 404
        assert c.post(f'/weather/zip/{uid}',
                      data={'t': 'nope', 'zip_code': '10024'}).status_code == 404
    assert db.get_user(uid)['zip_code'] == '75033'


def test_page_shows_the_town_and_a_zip_box_and_get_saves_nothing(account):
    db, uid = account
    with _client() as c:
        page = c.get(_path(uid))
    html = page.data.decode()
    assert page.status_code == 200
    assert 'Frisco, TX' in html and 'name="zip_code"' in html
    assert db.get_user(uid)['zip_code'] == '75033'


def test_saving_a_zip_makes_it_hers(account):
    db, uid = account
    token = _path(uid).split('?t=')[1]
    with _client() as c:
        done = c.post(f'/weather/zip/{uid}', data={'t': token, 'zip_code': '75034'})
    assert done.status_code == 200 and b'Saved' in done.data
    user = db.get_user(uid)
    assert user['zip_code'] == '75034' and user['zip_code_source'] == 'typed'


def test_a_bad_zip_keeps_the_old_one(account):
    db, uid = account
    token = _path(uid).split('?t=')[1]
    with _client() as c:
        done = c.post(f'/weather/zip/{uid}', data={'t': token, 'zip_code': 'abc'})
    assert b'Nothing changed' in done.data
    assert db.get_user(uid)['zip_code'] == '75033'


# ---- her account first ---------------------------------------------------

def test_accounts_list_narrows_to_named_families(monkeypatch):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wloc.ACCOUNTS_ENV, 'Named@example.com')
    assert wloc.enabled_for('named@example.com')
    assert not wloc.enabled_for('someone@example.com')
    monkeypatch.delenv(wloc.ACCOUNTS_ENV)
    assert wloc.enabled_for('someone@example.com')
    monkeypatch.delenv(wloc.FLAG)
    assert not wloc.enabled_for('someone@example.com')


def test_pilot_account_sees_it_with_the_switch_off(tmp_path, monkeypatch, forecast):
    monkeypatch.delenv(wloc.FLAG, raising=False)
    assert wloc.enabled_for('alixgrosbard@gmail.com')
    sender, parsed = _letter(tmp_path, email='alixgrosbard@gmail.com')
    assert 'Weather for Greenwich, CT' in sender._generate_html_v2_one_brain(dict(parsed), 1)


def test_letter_for_a_family_off_the_list_has_no_town_line(tmp_path, monkeypatch, forecast):
    monkeypatch.setenv(wloc.FLAG, '1')
    monkeypatch.setenv(wloc.ACCOUNTS_ENV, 'nobody-else@example.com')
    sender, parsed = _letter(tmp_path)
    assert 'Weather for' not in sender._generate_html_v2_one_brain(dict(parsed), 1)
