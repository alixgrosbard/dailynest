"""A brand pitching the parent is not the kids' week.

A customer who signed up 2026-09-06 is a teacher, a mum of four, and a
paid UGC creator. Of the ~800 recent emails her first scan listed,
several hundred are brands asking for a collab: "UGC Creators Needed
for Upcoming Brand Collaborations", "Paid Collab from Tiktok!",
"Odyssey Creator Hub Invitation", "Yousify Fashion's commission rate
has increased to 15%", "We want to put ad budget behind your video".
Her real kid mail (Seesaw, a Procare child-care account) is a thin seam
through the middle of that.

None of it matched the parent-life needles -- a collab pitch is not a
hotel, a haircut or a cake order -- so this floor is its own class, and
its kid-shaped exemption reads the row's OWN words rather than the
sender's subject line. A pitch aimed at a mum-and-teacher creator
courts her in her own vocabulary, so reading the subject for kid words
hands every pitch a free pass.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od

CHILDREN = [
    {'name': 'Bodey', 'school': 'Mapleton Elementary', 'grade': '2nd'},
    {'name': 'Halle', 'school': 'Mapleton Elementary', 'grade': 'Pre-K'},
]
TODAY = '2026-09-07'


def _letter(events=None, actions=None):
    return {
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': list(events or []),
        'action_items': list(actions or []),
    }


def _creator_letter():
    """One morning of her inbox as the writer would put it in a letter."""
    return _letter(
        events=[
            {'title': 'Mapleton Elementary: picture day', 'date': '2026-09-10',
             'child': 'Bodey'},
            {'title': 'Yousify Fashion: commission rate increased to 15%',
             'date': '2026-09-08', 'child': ''},
            {'title': 'Joyful Beginnings Child Care: classroom chat about '
                      'nap mats', 'date': '2026-09-08', 'child': 'Halle'},
        ],
        actions=[
            {'task': "Sign Bodey's field trip form", 'deadline': '2026-09-09',
             'child': 'Bodey'},
            {'task': 'Reply to Dailee about the UGC collab',
             'deadline': '2026-09-08', 'child': ''},
            {'task': 'Respond to the Odyssey Creator Hub invitation',
             'deadline': None, 'child': ''},
            {'task': 'Confirm free samples from NEWBELLA Tote Bag',
             'deadline': None, 'child': '', '_from_store': True},
            {'task': 'Reply to Glowmode about the TikTok Shop collab invite',
             'deadline': None, 'child': '', '_conserved': True},
            {'task': 'Follow up on the paid partnership monthly retainer',
             'deadline': '2026-09-12', 'child': ''},
            {'task': 'Approve the ad budget behind the Fanka video',
             'deadline': None, 'child': ''},
            {'task': 'Send the media kit to Bask & Lather',
             'deadline': None, 'child': ''},
            # Kid-shaped and stays, needle or not.
            {'task': "Reply to Bodey's teacher about the classroom Amazon "
                     'storefront wish list', 'deadline': None,
             'child': 'Bodey'},
            {'task': 'Joyful Beginnings: influencer visit for the preschool '
                     'class', 'deadline': None, 'child': ''},
            {'task': 'Pay the Mapleton Elementary lunch account',
             'deadline': '2026-09-08', 'child': 'Bodey'},
        ])


PITCHES = {
    'Yousify Fashion: commission rate increased to 15%',
    'Reply to Dailee about the UGC collab',
    'Respond to the Odyssey Creator Hub invitation',
    'Confirm free samples from NEWBELLA Tote Bag',
    'Reply to Glowmode about the TikTok Shop collab invite',
    'Follow up on the paid partnership monthly retainer',
    'Approve the ad budget behind the Fanka video',
    'Send the media kit to Bask & Lather',
}


def _hidden_titles(parsed):
    out = set()
    for key, tk in (('events', 'title'), ('action_items', 'task')):
        for row in parsed.get(key) or []:
            if row.get('_check_hidden'):
                out.add(row[tk])
    return out


def test_brand_pitches_are_found_and_kid_rows_are_not(monkeypatch):
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    findings = od.creator_pitch_findings(_creator_letter(), CHILDREN)
    assert {f['title'] for f in findings} == PITCHES
    assert all(f['action'] == 'hide' and f['cls'] == 'creator_pitch'
               for f in findings)


def test_a_store_carried_pitch_is_not_exempt(monkeypatch):
    """The Remember block is how the Paris hotel rode three mornings."""
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    findings = od.creator_pitch_findings(_creator_letter(), CHILDREN)
    titles = {f['title'] for f in findings}
    assert 'Confirm free samples from NEWBELLA Tote Bag' in titles
    assert 'Reply to Glowmode about the TikTok Shop collab invite' in titles


def test_the_senders_subject_cannot_rescue_a_pitch(monkeypatch):
    """The whole reason this is not the parent-life floor.

    Her creator persona is "Teacher + Mom of 4", so the pitches arrive
    wearing kid words. The parent-life floor reads `source_subject` into
    its exemption, which would keep every one of these.
    """
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    rows = [
        {'task': 'Reply to Dailee about the UGC collab', 'child': '',
         'source_subject': 'Teacher + Mom of 4 UGC Creator for Dailee!'},
        {'task': 'Send Gorchie the media kit', 'child': '',
         'source_subject': 'Back To School Content Ideas'},
    ]
    parsed = _letter(actions=rows + [
        {'task': "Sign Bodey's field trip form", 'child': 'Bodey'}])
    findings = od.creator_pitch_findings(parsed, CHILDREN)
    assert {f['title'] for f in findings} == {r['task'] for r in rows}
    # Both subjects carry kid words ("Teacher", "Back To School"), so the
    # exemption the parent-life floor computes would have kept both rows.
    for row in rows:
        blob = ' '.join(str(row.get(k) or '') for k in
                        ('task', 'description', 'source_subject', 'location'))
        assert od._one_brain_row_is_kid_shaped(
            row, row['task'], blob, CHILDREN) is True


def test_a_kid_pill_the_writer_wrote_still_exempts(monkeypatch):
    """Same rule as the parent-life floor: a pill on a row the writer
    wrote this morning is the writer's word and is trusted; a pill on a
    store-carried row is whatever an earlier morning guessed."""
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    parsed = _letter(actions=[
        {'task': 'Confirm the gifting campaign package', 'child': 'Bodey'},
        {'task': 'Confirm the other gifting campaign shipment',
         'child': 'Bodey', '_from_store': True},
        {'task': "Sign Bodey's field trip form", 'child': 'Bodey'},
    ])
    titles = {f['title']
              for f in od.creator_pitch_findings(parsed, CHILDREN)}
    assert titles == {'Confirm the other gifting campaign shipment'}


def test_teacher_and_school_rows_survive_their_needles(monkeypatch):
    """Teachers really do share Amazon wish lists, and a school really
    can host an influencer. A needle alone is never enough."""
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    findings = od.creator_pitch_findings(_creator_letter(), CHILDREN)
    kept = {f['title'] for f in findings}
    assert "Reply to Bodey's teacher about the classroom Amazon " \
           'storefront wish list' not in kept
    assert ('Joyful Beginnings: influencer visit for the preschool class'
            not in kept)


def test_curated_and_already_hidden_rows_are_skipped(monkeypatch):
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    parsed = _letter(actions=[
        {'task': 'Reply to Dailee about the UGC collab', 'child': '',
         'source_sender': 'admin manual add'},
        {'task': 'Send the media kit to Bask & Lather', 'child': '',
         '_check_hidden': 'stale'},
        {'task': 'Confirm free samples from NEWBELLA', 'child': ''},
        {'task': "Sign Bodey's field trip form", 'child': 'Bodey'},
    ])
    titles = {f['title']
              for f in od.creator_pitch_findings(parsed, CHILDREN)}
    assert titles == {'Confirm free samples from NEWBELLA'}


def test_finalizer_hides_them_and_records_the_footer(monkeypatch):
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _creator_letter(), CHILDREN, today_iso=TODAY)
    hidden = _hidden_titles(parsed)
    assert PITCHES <= hidden
    assert "Sign Bodey's field trip form" not in hidden
    assert 'Mapleton Elementary: picture day' not in hidden
    assert 'Pay the Mapleton Elementary lunch account' not in hidden
    footer = parsed['_one_brain_hidden']
    assert PITCHES <= {e['title'] for e in footer}
    assert all(e['id'] == '' for e in footer)


def test_kill_switch_restores_the_letter(monkeypatch):
    monkeypatch.setenv('ONESHOT_CREATOR_PITCH_FLOOR', '0')
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _creator_letter(), CHILDREN, today_iso=TODAY)
    assert _hidden_titles(parsed) == set()
    assert not parsed.get('_one_brain_hidden')


def test_floor_never_empties_the_letter(monkeypatch):
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _letter(actions=[
            {'task': 'Reply to Dailee about the UGC collab', 'child': ''},
            {'task': 'Send the media kit to Bask & Lather', 'child': ''},
        ]), CHILDREN, today_iso=TODAY)
    assert _hidden_titles(parsed) == set()


class _Db:
    def __init__(self):
        self.hidden = []

    def add_action_item(self, item_id, **kw):
        return item_id

    def add_pending_event(self, event_id, **kw):
        return event_id

    def mark_action_hidden(self, user_id, item_id, reason):
        self.hidden.append(('action', item_id, reason))
        return True

    def mark_event_hidden(self, user_id, event_id, reason):
        self.hidden.append(('event', event_id, reason))
        return True


def test_persist_stores_the_hide_so_remember_cannot_carry_it_back(monkeypatch):
    monkeypatch.delenv('ONESHOT_CREATOR_PITCH_FLOOR', raising=False)
    monkeypatch.delenv('ONE_BRAIN_PARENT_LIFE_FLOOR', raising=False)
    parsed = od.finalize_one_brain_letter(
        _creator_letter(), CHILDREN, today_iso=TODAY)
    db = _Db()
    parsed = od.persist_one_brain_letter(
        db, 'u1', parsed, 'https://dailynest.io')
    assert 'creator_pitch' in {r for _, _, r in db.hidden}
    n_pitch = sum(1 for r in (db.hidden or []) if r[2] == 'creator_pitch')
    assert n_pitch == len(PITCHES)
    # Every footer entry got a real undo id, so the parent can tap one back.
    assert all(e['id'] for e in parsed['_one_brain_hidden'])


def test_every_floor_class_is_stored_hidden():
    """A floor missing from this tuple hides the row from today's letter
    and leaves it open in the store, so tomorrow's Remember block puts
    it straight back."""
    assert 'parent_life' in od._ONE_BRAIN_FLOOR_CLASSES
    assert 'creator_pitch' in od._ONE_BRAIN_FLOOR_CLASSES
