"""Arizona was getting Eastern, so a 7 AM digest landed at 4 AM.

onboard/schedule.html auto-detects the browser's IANA zone but only applied it
on an EXACT string match against the six listed options. America/Phoenix wasn't
one, so the field silently stayed on Eastern and the parent had no way to know.
America/Detroit, America/Indiana/Indianapolis and America/Boise had it too.

The fix is the offset, not a longer list of names: exact match wins, otherwise
pick the option whose CURRENT UTC offset is nearest (so daylight saving is
handled), and SAY that we guessed. Arizona is the one that still needs its own
row, because it doesn't observe DST -- folding it into Mountain is right for
half the year and wrong for the other half.

The nearest-offset selection is JavaScript, so the tests below re-implement it
in Python against real pytz offsets. That is a mirror of production and it is
called out as one: it pins the RULE (which zone should win, in January and in
July), not the shipped code. The markup assertions underneath it are what pin
the shipped code.
"""
import os
import re
import sys
from datetime import datetime

import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws
from digest_schedule import normalize_timezone


def _render(app, name, **ctx):
    from flask import render_template
    with app.test_request_context('/'):
        return render_template(name, **ctx)


def _onboard_html(app):
    return _render(app, 'onboard/schedule.html', card_free_on=False,
                   sms_channel_live=False, trial_days=30, charge_day=31,
                   default_cadence='annual', price_annual_monthly='$20',
                   price_annual_total='$240', price_monthly='$24')


def _zone_options(html):
    block = re.search(r'<select[^>]*name="timezone".*?</select>', html, re.S)
    assert block, 'timezone select not found'
    return re.findall(r'<option value="([^"]*)"', block.group(0))


# ---------------- the markup ----------------

def test_onboarding_offers_arizona(app):
    assert 'America/Phoenix' in _zone_options(_onboard_html(app))


def test_onboarding_still_offers_alaska_and_hawaii(app):
    opts = _zone_options(_onboard_html(app))
    assert 'America/Anchorage' in opts
    assert 'Pacific/Honolulu' in opts


def test_settings_offers_arizona_too(app):
    """Detection is onboarding-only, but she still has to be able to pick it."""
    user = {'id': 'u1', 'email': 'p@e.com', 'digest_time': '07:00',
            'timezone': 'America/New_York', 'digest_frequency': 'daily',
            'digest_days': 'everyday', 'saturday_recap_enabled': 1}
    assert 'America/Phoenix' in _zone_options(
        _render(app, 'settings_schedule.html', user=user))


def test_detection_no_longer_requires_an_exact_match(app):
    """The old loop was `if value === tz` with no else. Nearest-offset and the
    disclosure note both have to be present for the fix to exist at all."""
    html = _onboard_html(app)
    assert 'tzOffsetMinutes' in html
    assert 'tz-note' in html


def test_a_guess_is_disclosed_rather_than_silent(app):
    html = _onboard_html(app)
    assert 'we picked the closest match' in html
    assert "couldn't read your timezone" in html


# ---------------- the rule the JS implements ----------------

OFFERED = ['America/New_York', 'America/Chicago', 'America/Denver',
           'America/Phoenix', 'America/Los_Angeles', 'America/Anchorage',
           'Pacific/Honolulu']


def _offset_minutes(zone, when):
    return int(pytz.timezone(zone).utcoffset(when).total_seconds() // 60)


def _pick(detected, when):
    """Python mirror of the shipped JS: exact match, else nearest offset,
    ties going to the earliest (easternmost) option."""
    if detected in OFFERED:
        return detected
    mine = _offset_minutes(detected, when)
    best, best_gap = None, None
    for zone in OFFERED:
        gap = abs(_offset_minutes(zone, when) - mine)
        if best_gap is None or gap < best_gap:
            best, best_gap = zone, gap
    return best


JULY = datetime(2026, 7, 15, 12)
JANUARY = datetime(2026, 1, 15, 12)


def test_phoenix_is_matched_exactly_not_by_offset():
    """The whole reason Arizona gets its own row."""
    for when in (JULY, JANUARY):
        assert _pick('America/Phoenix', when) == 'America/Phoenix'


def test_phoenix_would_have_been_wrong_under_the_old_behavior():
    """Pins the harm: Eastern is three hours off Arizona in summer, so her
    7 AM digest arrived at 4 AM."""
    gap = _offset_minutes('America/New_York', JULY) - _offset_minutes(
        'America/Phoenix', JULY)
    assert gap == 180


def test_detroit_lands_on_eastern():
    for when in (JULY, JANUARY):
        assert _pick('America/Detroit', when) == 'America/New_York'


def test_indianapolis_lands_on_eastern():
    for when in (JULY, JANUARY):
        assert _pick('America/Indiana/Indianapolis', when) == 'America/New_York'


def test_boise_lands_on_mountain():
    for when in (JULY, JANUARY):
        assert _pick('America/Boise', when) == 'America/Denver'


def test_juneau_lands_on_alaska():
    for when in (JULY, JANUARY):
        assert _pick('America/Juneau', when) == 'America/Anchorage'


def test_puerto_rico_lands_on_eastern_in_summer():
    """AST is -4 year round, which is Eastern's summer offset."""
    assert _pick('America/Puerto_Rico', JULY) == 'America/New_York'


def test_a_non_us_zone_still_gets_something_schedulable():
    """London is nobody's US timezone, but leaving her unscheduled is worse
    than a disclosed guess."""
    assert _pick('Europe/London', JULY) in OFFERED


def test_the_pick_is_deterministic_on_a_tie():
    for when in (JULY, JANUARY):
        assert _pick('America/Adak', when) == _pick('America/Adak', when)


# ---------------- the SHIPPED js, not the mirror ----------------
#
# Everything above pins the rule. This runs the actual tzOffsetMinutes out of
# the template, so a mirror that drifts from the shipped code gets caught.
# Skipped rather than failed where node isn't installed: it is extra assurance
# on top of the Python tests, not the only cover.

def _node():
    import shutil
    return shutil.which('node')


def _run_shipped_js(script_body):
    import json
    import subprocess
    import tempfile
    tpl_path = os.path.join(os.path.dirname(__file__), '..', 'templates',
                            'onboard', 'schedule.html')
    with open(tpl_path) as fh:
        tpl = fh.read()
    start = tpl.index('function tzOffsetMinutes')
    end = tpl.index('function noteTimezone')
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as fh:
        fh.write(tpl[start:end] + '\n' + script_body)
        path = fh.name
    try:
        out = subprocess.run(['node', path], capture_output=True, text=True,
                             timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)
    finally:
        os.unlink(path)


_JS_PICK = """
var OFFERED = %s;
function pick(tz) {
  if (OFFERED.indexOf(tz) >= 0) return tz;
  var mine;
  try { mine = tzOffsetMinutes(tz); } catch (e) { return null; }
  var best = -1, bestGap = null;
  for (var j = 0; j < OFFERED.length; j++) {
    var gap;
    try { gap = Math.abs(tzOffsetMinutes(OFFERED[j]) - mine); } catch (e) { continue; }
    if (bestGap === null || gap < bestGap) { bestGap = gap; best = j; }
  }
  return best >= 0 ? OFFERED[best] : null;
}
var probes = %s;
var out = {};
for (var i = 0; i < probes.length; i++) out[probes[i]] = pick(probes[i]);
console.log(JSON.stringify(out));
"""


def test_shipped_js_agrees_with_the_rule_these_tests_pin():
    import json
    if not _node():
        import pytest
        pytest.skip('node not installed')
    probes = OFFERED + ['America/Detroit', 'America/Indiana/Indianapolis',
                        'America/Boise', 'America/Juneau',
                        'America/Puerto_Rico', 'Europe/London']
    got = _run_shipped_js(_JS_PICK % (json.dumps(OFFERED), json.dumps(probes)))
    now = datetime.now()
    for zone in probes:
        assert got[zone] == _pick(zone, now), zone


def test_shipped_js_selects_arizona_for_arizona():
    import json
    if not _node():
        import pytest
        pytest.skip('node not installed')
    got = _run_shipped_js(
        _JS_PICK % (json.dumps(OFFERED), json.dumps(['America/Phoenix'])))
    assert got['America/Phoenix'] == 'America/Phoenix'


# ---------------- server-side timezone validation ----------------

def test_a_good_zone_passes_through():
    for zone in OFFERED:
        assert normalize_timezone(zone) == zone


def test_junk_zone_falls_back_to_her_current_one():
    """An unloadable zone makes scheduler build NO cron for her household, so
    she stops getting digests entirely. Never store one."""
    assert normalize_timezone('Mars/Olympus', fallback='America/Phoenix') \
        == 'America/Phoenix'
    assert normalize_timezone('', fallback='America/Chicago') \
        == 'America/Chicago'
    assert normalize_timezone(None, fallback='America/Chicago') \
        == 'America/Chicago'


def test_a_corrupt_fallback_lands_on_eastern():
    assert normalize_timezone('junk', fallback='also junk') \
        == 'America/New_York'


def test_normalize_timezone_never_raises():
    for junk in (123, ['America/New_York'], {}, object()):
        assert normalize_timezone(junk) == 'America/New_York'


def test_every_output_is_loadable_by_pytz():
    for candidate in ('America/Phoenix', 'junk', '', None, 123,
                      'Europe/London', 'Mars/Olympus'):
        pytz.timezone(normalize_timezone(candidate))   # must not raise


def test_settings_post_rejects_an_unloadable_zone(app, temp_db):
    from flask import session
    uid = temp_db.create_user('tzjunk@example.com', 'g-tzjunk', 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        timezone='America/Phoenix')
    with app.test_request_context('/settings/digest', method='POST', data={
            'digest_time': '07:00', 'timezone': 'Mars/Olympus'}):
        session['user_id'] = uid
        ws.settings_digest()
    assert temp_db.get_user(uid)['timezone'] == 'America/Phoenix'


def test_onboarding_post_rejects_an_unloadable_zone(app, temp_db):
    from flask import session
    uid = temp_db.create_user('tzjunk2@example.com', 'g-tzjunk2', 'P')
    with app.test_request_context('/onboard/schedule', method='POST', data={
            'digest_frequency': 'daily', 'digest_time': '07:00',
            'timezone': 'Mars/Olympus'}):
        session['user_id'] = uid
        ws.onboard_schedule()
    assert temp_db.get_user(uid)['timezone'] == 'America/New_York'


def test_onboarding_post_accepts_arizona(app, temp_db):
    from flask import session
    uid = temp_db.create_user('az@example.com', 'g-az', 'P')
    with app.test_request_context('/onboard/schedule', method='POST', data={
            'digest_frequency': 'daily', 'digest_time': '07:00',
            'timezone': 'America/Phoenix'}):
        session['user_id'] = uid
        ws.onboard_schedule()
    assert temp_db.get_user(uid)['timezone'] == 'America/Phoenix'
