"""Camp transportation reminder (v2, 2026-06-04): a bus/pickup email has NO
calendar date (only "Mini-Day #1"), so synthesize ONE reminder dated to the
camp's first-day anchor — read from a season-opener event keyed by SENDER DOMAIN
(the hardened guide reader now produces a reliable "Camp Season Opens / Week 1
Start"). It REPLACES the general parser's hallucinated same-email event rather
than duplicating it. Env-gated globally (CAMP_TRANSPORT_EXTRACT, default on);
ramp-gated to CAMP_TRANSPORT_ALLOWLIST by user email at the call site.
See memory/camp_transportation_extract_gap.md."""
import pytest
from claude_parser import (_build_camp_anchors, recover_camp_transportation_events,
                           _camp_sender_domain, _camp_match_kids)


def test_match_kids_legacy_substring():
    kids = [{'name': 'Lucie', 'camp': 'Ramapo Camp'}]
    k, m = _camp_match_kids(kids, 'office@ramapocamp.com', 'Transportation', 'bus info')
    assert m and 'Lucie' in k


def test_match_kids_token_handles_word_order():
    # children.camp 'Camp Ramapo' must match 'Ramapo Country Day Camp' via the
    # distinctive token 'ramapo' (the real Grosbard registration case).
    kids = [{'name': 'Jack', 'camp': 'Camp Ramapo'}, {'name': 'Lucie', 'camp': 'Camp Ramapo'}]
    k, m = _camp_match_kids(kids, 'Ramapo Country Day Camp <office@ramapocamp.com>',
                            'Transportation Information for Jack and Lucie', 'Your Bus # is 13.')
    assert m and 'Jack' in k and 'Lucie' in k


def test_match_kids_name_fallback_when_no_camp_registered():
    # No camp set -> match by kid names in the email (transport emails name campers).
    kids = [{'name': 'Emmie', 'camp': None}, {'name': 'Myla', 'camp': None}]
    k, m = _camp_match_kids(kids, 'Ramapo Country Day Camp <office@ramapocamp.com>',
                            'Transportation Information for Myla and Emmie Senio', 'Your Bus # is 10.')
    assert m and 'Emmie' in k and 'Myla' in k


def test_match_kids_no_signal_returns_none():
    kids = [{'name': 'Zed', 'camp': 'Vega'}]
    k, m = _camp_match_kids(kids, 'office@ramapocamp.com', 'Transportation', 'bus info')
    assert not m and k is None


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    # Global env switch defaults on; set explicitly so the logic is tested
    # regardless of the ambient environment.
    monkeypatch.setenv('CAMP_TRANSPORT_EXTRACT', '1')


KIDS = [{'name': 'Lucie', 'camp': 'Ramapo Camp'}]
# A season-opener event as the guide reader now emits it: title matches the
# start regex, carries the camp's sender domain (the anchor key). Title does NOT
# contain the camp name on purpose — domain keying must not depend on that.
ANCHOR_EVENTS = [{'title': 'Camp Season Opens / Week 1 Start', 'start_time': '2026-06-29',
                  'source_sender': 'office@ramapocamp.com', 'activity_type': 'camp'}]
REAL_BODY = (
    "Here is your family's pick-up and drop-off information for the summer. "
    "Your Bus # is 13. Your Pick-Up Location is 79th St. & Columbus - NW Corner. "
    "Your approximate Pick-Up Time is 8:00 AM. Your Drop-Off Time is 4:55 PM. "
    "Lucie will go home on Mini-Day #1; drop-off 2:50 pm.")


def _email(subject="Transportation Information for Jack and Lucie Grosbard",
           body=REAL_BODY, eid='t1'):
    return {'id': eid, 'sender': 'Ramapo Country Day Camp <office@ramapocamp.com>',
            'subject': subject, 'body': body}


def test_sender_domain():
    assert _camp_sender_domain('Ramapo <office@ramapocamp.com>') == 'ramapocamp.com'
    assert _camp_sender_domain('laurie@ramapocamp.com') == 'ramapocamp.com'
    assert _camp_sender_domain('no-at-sign') == ''


def test_build_anchor_keyed_by_domain():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    assert a['ramapocamp.com']['date'] == '2026-06-29'


def test_build_anchor_takes_earliest_opener_per_domain():
    # Non-known domain so we test the opener-parse logic itself (known camps are
    # overridden by the verified map — tested separately).
    # Dates are DYNAMIC: _build_camp_anchors floors openers at now-31d, so a
    # hardcoded date rots at midnight (this exact test broke 2026-07-31 when
    # 2026-06-29 aged out of the floor while the suite was mid-flight).
    from datetime import datetime, timedelta
    d_early = (datetime.now() + timedelta(days=10)).strftime('%Y-%m-%d')
    d_late = (datetime.now() + timedelta(days=17)).strftime('%Y-%m-%d')
    evs = [
        {'title': 'Week 1 Start', 'start_time': d_early, 'source_sender': 'office@vega.com'},
        {'title': 'Camp Season Opens', 'start_time': d_late, 'source_sender': 'office@vega.com'},
    ]
    a = _build_camp_anchors(KIDS, evs)
    assert a['vega.com']['date'] == d_early  # earliest wins


def test_anchor_ignores_non_opener_titles():
    # A theme day / generic camp event must NOT become an anchor (non-known domain).
    evs = [{'title': 'Water Day', 'start_time': '2026-07-15', 'source_sender': 'office@vega.com'}]
    assert 'vega.com' not in _build_camp_anchors(KIDS, evs)


def test_anchor_drops_stale_last_year_opener():
    # Wrong-date guard: a last-year opener must NOT win 'earliest per domain'
    # and silently anchor a bus reminder to the wrong day (non-known domain).
    # Dates are relative to now because the anchor floor itself is relative
    # (now - 31d): the original hardcoded 2026-07-01 opener went stale in
    # August 2026 and BOTH rows fell below the floor (KeyError, not a guard
    # test at all).
    from datetime import datetime, timedelta
    this_season = (datetime.now() + timedelta(days=14)).strftime('%Y-%m-%d')
    last_season = (datetime.now() + timedelta(days=14)
                   - timedelta(days=365)).strftime('%Y-%m-%d')
    evs = [
        {'title': 'Camp Season Opens', 'start_time': last_season, 'source_sender': 'office@vega.com'},
        {'title': 'Week 1 Start', 'start_time': this_season, 'source_sender': 'office@vega.com'},
    ]
    a = _build_camp_anchors(KIDS, evs)
    assert a['vega.com']['date'] == this_season  # last-season row dropped by the floor


def test_known_camp_anchor_present_without_any_opener():
    # Verified known-camp first day anchors even with NO opener event (the
    # no-camp-registered / no-committed-opener case — e.g. Rachel).
    a = _build_camp_anchors([], [])
    assert a['ramapocamp.com']['date'] == '2026-06-29'


def test_known_camp_anchor_overrides_mispaired_opener():
    # A mislabeled opener (e.g. 'Week 1 Start' stamped on the LAST day) must NOT
    # beat the verified first day for a known camp.
    evs = [{'title': 'Camp Season Opens / Week 1 Start', 'start_time': '2026-08-21',
            'source_sender': 'office@ramapocamp.com'}]
    a = _build_camp_anchors([], evs)
    assert a['ramapocamp.com']['date'] == '2026-06-29'  # verified constant wins


def test_synthesizes_reminder_anchored_to_camp_start():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert len(added) == 1
    ev = added[0]
    assert ev['date'] == '2026-06-29'        # anchored to first day, not daily
    assert ev['all_day'] is True
    assert ev.get('end_date') is None        # no range -> no daily recurrence
    assert ev['child'] == 'Lucie'
    assert ev['_recovered_from'] == 'camp_transportation'
    assert '13' in ev['title']               # "Camp bus 13"
    assert '8:00' in ev['description']


def test_miniday_note_preserved_in_description():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    ev = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)[0]
    assert 'mini-day' in ev['description'].lower()


def test_replaces_same_source_inbatch_junk():
    # The general parser's hallucinated event from the SAME transport email
    # (same id 't1') must be removed, leaving exactly one clean bus reminder.
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    junk = {'title': 'Ramapo Country Day Camp', 'date': '2026-06-22',
            'child_name': 'Lucie', 'source_email_id': 't1', 'gmail_id': 't1'}
    res = {'events': list(ANCHOR_EVENTS) + [junk]}
    recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    from_t1 = [e for e in res['events']
               if (e.get('source_email_id') or e.get('gmail_id')) == 't1']
    assert len(from_t1) == 1
    assert from_t1[0]['_recovered_from'] == 'camp_transportation'
    # The unrelated season-opener event is untouched.
    assert any(e.get('title', '').startswith('Camp Season Opens') for e in res['events'])


def test_title_safe_against_milestone_dedup():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    ev = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)[0]
    bus_words = set(ev['title'].lower().split())
    milestone_words = {'first', 'day', 'ramapo', 'camp'}
    assert len(bus_words & milestone_words) <= 1


def test_requires_pickup_time_not_bus_mention_alone():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    body = "FYI: bus #13 assignments are now posted in the parent portal."
    added = recover_camp_transportation_events(res, [_email(body=body)], known_children=KIDS, camp_anchors=a)
    assert added == []


def test_non_transport_subject_skipped():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email(subject="Weekly Newsletter")],
                                               known_children=KIDS, camp_anchors=a)
    assert added == []


def test_no_anchor_skipped():
    res = {'events': []}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors={})
    assert added == []


def test_wrong_camp_skipped():
    # Kid registered to a DIFFERENT camp -> _match_camp returns nothing for a
    # Ramapo transport email -> no synthesis.
    kids = [{'name': 'X', 'camp': 'Vega'}]
    a = {'vega.com': {'date': '2026-07-01'}}
    res = {'events': []}
    added = recover_camp_transportation_events(res, [_email()], known_children=kids, camp_anchors=a)
    assert added == []


def test_idempotent_on_rerun():
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    again = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert again == []  # already synthesized for this email


def test_global_env_kill_switch(monkeypatch):
    monkeypatch.setenv('CAMP_TRANSPORT_EXTRACT', '0')
    a = _build_camp_anchors(KIDS, ANCHOR_EVENTS)
    res = {'events': list(ANCHOR_EVENTS)}
    added = recover_camp_transportation_events(res, [_email()], known_children=KIDS, camp_anchors=a)
    assert added == []
