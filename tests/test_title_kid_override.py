"""Title-explicit kid consistency (attribution_rules.apply_title_kid_override,
flag TITLE_KID_OVERRIDE_ENABLED, default OFF).

THE CLASS (delivered wrong-kid, 2026-07-30, Magnus Health per-kid alerts):
Luca's alert email listed CHARLES's form in the body -> stored event
"Complete Charles's ... Authorized Student Pickup form" with child=Luca. The
Charles-alert email later minted the correctly-labeled twin; render dedup
rightly refuses to fold rows with different kids -> the customer saw the
task twice, one wrong kid. The wrong label is the root.

This pass is the SANCTIONED exception to fill-only: it can flip an existing
registered-kid label, so the evidence bar is the strictest we have — the
item's own title must name exactly ONE registered kid in the ownership
frame (possessive "Charles's"/"Charles'" or "for Charles"), no other
registered kid bare-named, Family/Both never touched, user-corrected sender
bindings never overridden.
"""
import json
import os
import shutil
import sys
import tempfile
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from attribution_rules import apply_title_kid_override, PROFILE_RESOLUTION_SOURCES
from database import Database

FLAG = 'TITLE_KID_OVERRIDE_ENABLED'

KIDS = [{'name': 'Charles', 'school': 'Ethical Culture Fieldston School'},
        {'name': 'Luca', 'school': 'Ethical Culture Fieldston School'}]

HEATHER_TITLE = ("Complete Charles's 2026-2027 Ethical Culture Authorized "
                 "Student Pickup form")


def _results(events=None, actions=None):
    return {'events': list(events or []), 'action_items': list(actions or []),
            'schedule_changes': [], 'items_to_bring': []}


def _ev(title, child, **kw):
    d = {'title': title, 'child': child, 'date': '2026-09-10',
         'gmail_id': 'g-magnus-1',
         'source_sender': 'Magnus Health <alerts@magnushealth.com>'}
    d.update(kw)
    return d


# ------------------------------ the anchor ---------------------------------

def test_heather_shape_title_kid_overrides_wrong_label():
    res = _results(events=[_ev(HEATHER_TITLE, 'Luca')])
    assert apply_title_kid_override(res, KIDS) == 1
    ev = res['events'][0]
    assert ev['child'] == 'Charles'
    assert ev['child_name'] == 'Charles'
    assert ev['kid_resolution_source'] == 'title_explicit'
    assert ev['kid_resolution_detail'] == 'old=Luca new=Charles'
    assert ev['_routing_source'] == 'title_explicit'


def test_bare_apostrophe_possessive_also_counts():
    # s-ending names take "Charles'" too — same ownership claim.
    res = _results(events=[_ev("Return Charles' library book", 'Luca')])
    assert apply_title_kid_override(res, KIDS) == 1
    assert res['events'][0]['child'] == 'Charles'


def test_for_kid_frame_counts_on_actions():
    res = _results(actions=[{
        'task': 'Schedule flu shot for Charles', 'child': 'Luca',
        'gmail_id': 'g2', 'source_sender': 'x@school.org'}])
    assert apply_title_kid_override(res, KIDS) == 1
    a = res['action_items'][0]
    assert a['child'] == 'Charles'
    assert a['kid_resolution_source'] == 'title_explicit'


def test_fill_blank_and_unknown():
    res = _results(events=[_ev(HEATHER_TITLE, ''),
                           _ev(HEATHER_TITLE, 'Unknown')])
    assert apply_title_kid_override(res, KIDS) == 2
    for ev in res['events']:
        assert ev['child'] == 'Charles'
    assert res['events'][0]['kid_resolution_detail'] == 'old=blank new=Charles'
    assert res['events'][1]['kid_resolution_detail'] == 'old=Unknown new=Charles'


def test_provenance_source_is_registered():
    assert 'title_explicit' in PROFILE_RESOLUTION_SOURCES


# ------------- anchors ported from the retired override paths --------------
# (consolidation ruling 2026-07-30: NAMED_KID_ATTR_OVERRIDE's branch and
# FIX-1's reattribute branch (a) were deleted; this pass is the one override
# path, so their anchor inputs are pinned HERE with the same outcomes.)

def test_ported_hannahs_inhaler_tagged_lily():
    # ex-NAMED_KID_ATTR_OVERRIDE anchor (possessive-framed -> covered).
    kids = [{'name': 'Hannah'}, {'name': 'Lily'}]
    res = _results(actions=[{
        'task': "Upload Hannah's Inhaler Prescription Form",
        'child': 'Lily', 'gmail_id': 'g', 'source_sender': 'x@school.org'}])
    assert apply_title_kid_override(res, kids) == 1
    assert res['action_items'][0]['child'] == 'Hannah'
    assert res['action_items'][0]['kid_resolution_source'] == 'title_explicit'


def test_ported_two_possessives_left_alone():
    # ex-NAMED_KID_ATTR_OVERRIDE passing-mention anchor: "Bring Jack's
    # cleats to Lucie's tryout" frames TWO registered kids -> no-op.
    kids = [{'name': 'Jack'}, {'name': 'Lucie'}]
    res = _results(events=[_ev("Bring Jack's cleats to Lucie's tryout",
                               'Lucie')])
    assert apply_title_kid_override(res, kids) == 0
    assert res['events'][0]['child'] == 'Lucie'


def test_ported_fix1_title_names_y_reattributes():
    # ex-FIX-1 branch (a): title "Complete Luca's enrollment form" tagged
    # Charles -> Luca (now via the title frame, this pass).
    res = _results(events=[_ev("Complete Luca's enrollment form", 'Charles')])
    assert apply_title_kid_override(res, KIDS) == 1
    ev = res['events'][0]
    assert ev['child'] == 'Luca'
    assert ev['kid_resolution_detail'] == 'old=Charles new=Luca'


def test_ported_fix1_title_for_y_reattributes():
    # ex-FIX-1 branch (a), "for <name>" form.
    res = _results(actions=[{
        'task': 'Sign the permission slip for Luca', 'child': 'Charles',
        'gmail_id': 'g', 'source_sender': 'x@school.org'}])
    assert apply_title_kid_override(res, KIDS) == 1
    assert res['action_items'][0]['child'] == 'Luca'


# ------------------------------- abstains ----------------------------------

def test_unregistered_name_never_fires():
    # Rose isn't on the roster: a classmate's party stays as attributed.
    res = _results(events=[_ev("RSVP to Rose's birthday party", 'Luca')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Luca'


def test_two_registered_kids_in_title_abstains():
    # "Charles and Luca's forms": Luca is framed, but Charles is bare-named —
    # the current kid may be the second subject. No-op both ways.
    for cur in ('Charles', 'Luca'):
        res = _results(events=[_ev("Charles and Luca's forms are due", cur)])
        assert apply_title_kid_override(res, KIDS) == 0
        assert res['events'][0]['child'] == cur


def test_family_and_both_stay_untouched():
    for cur in ('Family', 'Both'):
        res = _results(events=[_ev(HEATHER_TITLE, cur)])
        assert apply_title_kid_override(res, KIDS) == 0
        assert res['events'][0]['child'] == cur


def test_specific_nonregistered_label_stays():
    res = _results(events=[_ev(HEATHER_TITLE, 'Hayes Pennington')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Hayes Pennington'


def test_user_corrected_binding_is_never_overridden():
    # The user corrected magnushealth.com -> Luca; that label is user-backed.
    res = _results(events=[_ev(HEATHER_TITLE, 'Luca')])
    n = apply_title_kid_override(
        res, KIDS, corrected_bindings={'magnushealth.com': {'Luca'}})
    assert n == 0
    assert res['events'][0]['child'] == 'Luca'


def test_binding_to_a_third_kid_does_not_block():
    # A correction naming some OTHER kid doesn't shield the wrong label.
    res = _results(events=[_ev(HEATHER_TITLE, 'Luca')])
    n = apply_title_kid_override(
        res, KIDS, corrected_bindings={'magnushealth.com': {'Charles'}})
    assert n == 1
    assert res['events'][0]['child'] == 'Charles'


def test_whole_word_guard():
    # 'jack' inside 'jacket'/'jackets' never reads as the kid.
    kids = [{'name': 'Jack'}, {'name': 'Luca'}]
    res = _results(events=[_ev("Repair the jacket's zipper for jackets",
                               'Luca')])
    assert apply_title_kid_override(res, kids) == 0
    assert res['events'][0]['child'] == 'Luca'


def test_bare_mention_without_frame_never_fires():
    # A bare name is not an ownership claim ("...and Charles came too").
    res = _results(events=[_ev('Field trip recap: Charles came too', 'Luca')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Luca'


def test_common_word_name_needs_the_frame():
    kids = [{'name': 'May'}, {'name': 'Luca'}]
    res = _results(events=[_ev('The gala is in May', 'Luca')])
    assert apply_title_kid_override(res, kids) == 0
    res = _results(events=[_ev("May's recital permission slip", 'Luca')])
    assert apply_title_kid_override(res, kids) == 1
    assert res['events'][0]['child'] == 'May'


def test_party_invite_recovery_rows_are_skipped():
    # Recovery's synthesized title possessive-names the HONOREE, who can
    # share a registered kid's name; recovery attribution is authoritative.
    res = _results(events=[_ev("Charles's 6th Birthday Party", 'Family',
                               _recovered_from='party_invite')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Family'


def test_schedule_changes_are_out_of_scope():
    res = _results()
    res['schedule_changes'] = [{'change': "Early dismissal for Charles's "
                                          'grade', 'child': 'Luca'}]
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['schedule_changes'][0]['child'] == 'Luca'


def test_already_correct_label_untouched():
    res = _results(events=[_ev(HEATHER_TITLE, 'Charles')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert 'kid_resolution_source' not in res['events'][0]


def test_fail_open_on_malformed_rows():
    res = _results(events=[None, 'junk', _ev(HEATHER_TITLE, 'Luca')])
    assert apply_title_kid_override(res, KIDS) == 1


# --------------------------- flag + entry point ----------------------------

def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert claude_parser._title_kid_override_enabled() is False
    monkeypatch.setenv(FLAG, 'garbage')
    assert claude_parser._title_kid_override_enabled() is False
    monkeypatch.setenv(FLAG, '1')
    assert claude_parser._title_kid_override_enabled() is True


@pytest.fixture
def db():
    d = tempfile.mkdtemp()
    database = Database(db_path=d + '/title_kid.db')
    yield database
    shutil.rmtree(d, ignore_errors=True)


MAGNUS_EMAIL = {
    'id': 'g-magnus-1',
    'threadId': 't-magnus',
    'sender': 'Magnus Health <alerts@magnushealth.com>',
    'subject': 'Action needed: student health forms',
    'body': ("The following requirement is incomplete: Complete Charles's "
             '2026-2027 Ethical Culture Authorized Student Pickup form.'),
    'date': 'Tue, 9 Jun 2026 08:00:00 -0400',
}


def _parser(db, uid, children, monkeypatch):
    from claude_parser import ClaudeParser
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    p = ClaudeParser(user_name='Heather', known_children=children,
                     user_id=uid, db=db)
    monkeypatch.setattr(p, '_parse_batch', lambda batch: {
        'events': [], 'schedule_changes': [], 'items_to_bring': [],
        'entities': [], 'class_life': [], 'media_links': [],
        'notable_announcements': [], 'kid_profile_signals': [],
        'action_items': [{
            'task': HEATHER_TITLE, 'child': 'Luca', 'deadline': None,
            'item_type': 'form', 'source_email_num': 1}],
    })
    return p


def _household(db):
    uid = db.create_user('heather@example.com', 'g-heather', 'Heather')
    db.add_child(uid, 'Charles', school='Ethical Culture Fieldston School')
    db.add_child(uid, 'Luca', school='Ethical Culture Fieldston School')
    return uid


def test_entry_point_off_is_byte_identical(db, monkeypatch):
    # Title-override OFF: that pass does not move the label. The
    # always-on audience-fit floor still takes Luca off — the source
    # names Charles only, so Luca on Charles's form is unevidenced.
    # We do not guess Charles here; that is title-override's job.
    monkeypatch.delenv(FLAG, raising=False)
    uid = _household(db)
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch)
    out = p.parse_emails([dict(MAGNUS_EMAIL)])
    acts = out['action_items']
    assert len(acts) == 1
    assert acts[0]['child'] == ''
    assert acts[0].get('_routing_source') == 'audience_fit_blank'
    assert 'kid_resolution_source' not in acts[0]


def test_entry_point_on_corrects_to_the_title_kid(db, monkeypatch):
    # Audience-fit blanks the unevidenced Luca first; title-override is
    # the last word and fills Charles from the title's ownership frame.
    monkeypatch.setenv(FLAG, '1')
    uid = _household(db)
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch)
    out = p.parse_emails([dict(MAGNUS_EMAIL)])
    acts = out['action_items']
    assert len(acts) == 1
    assert acts[0]['child'] == 'Charles'
    assert acts[0]['kid_resolution_source'] == 'title_explicit'
    assert acts[0]['kid_resolution_detail'] == 'old=blank new=Charles'
