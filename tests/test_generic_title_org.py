"""CLASS 4 (2026-07-10, anne.s.bruder spot-check): force the org name into a
GENERIC title even when a kid pill exists.

Anchor: 'Lesson cancelled' (Caroline pill, Sun Jul 12) from a Story Time Chess
thread signed by a person (gmail sender, no org display name) — the title gives
no WHAT, and the ordinary org-prefix path skips a kid-specific row. CLASS 4 pulls
the org from the SUBJECT ('Story Time Chess Lessons for Caroline!' -> 'Story Time
Chess') and forces 'Story Time Chess: Lesson cancelled'.

Flag GENERIC_TITLE_ORG, default OFF. The prefix helpers are deterministic; these
tests drive them directly on a bare DigestSender instance.
"""
import digest_sender as d


def _inst():
    return d.DigestSender.__new__(d.DigestSender)


CHESS_SENDER = 'Karen <karenkang3@gmail.com>'
CHESS_SUBJECT = 'Re: Story Time Chess Lessons for Caroline!'


def test_anchor_generic_lesson_cancelled_prefixed():
    it = {'source_sender': CHESS_SENDER, 'source_subject': CHESS_SUBJECT}
    out = _inst()._v2_generic_title_org_prefix('Lesson cancelled', it, kid='Caroline')
    assert out == 'Story Time Chess: Lesson cancelled'


def test_specific_title_untouched():
    # A specific title (names the instrument/venue) is not the generic shape.
    it = {'source_sender': CHESS_SENDER, 'source_subject': CHESS_SUBJECT}
    out = _inst()._v2_generic_title_org_prefix(
        'Piano recital cancelled at Carnegie', it, kid='Caroline')
    assert out == 'Piano recital cancelled at Carnegie'


def test_no_org_sender_and_generic_subject_untouched():
    it = {'source_sender': 'Karen <karenkang3@gmail.com>',
          'source_subject': 'Re: Lessons'}
    out = _inst()._v2_generic_title_org_prefix('Lesson cancelled', it, kid='Caroline')
    assert out == 'Lesson cancelled'  # no org extractable -> stays generic


def test_org_from_org_display_sender():
    # When the SENDER carries an org-token display name, that wins (no subject
    # needed). 'Chess Academy' passes _v2_display_name_is_org.
    it = {'source_sender': 'Chess Academy <hello@chessacademy.example>',
          'source_subject': 'Re: schedule'}
    out = _inst()._v2_generic_title_org_prefix('Class cancelled', it, kid='Sam')
    assert out == 'Chess Academy: Class cancelled'


def test_various_generic_shapes_match():
    for t in ('Lesson cancelled', 'Class rescheduled', 'Practice moved',
              'Session postponed', 'Rehearsal changed', 'lessons canceled'):
        assert d._GENERIC_STATUS_TITLE_RE.match(t), t


def test_non_generic_shapes_do_not_match():
    for t in ('Piano recital cancelled at Carnegie',
              'Story Time Chess lesson with Karen',
              'Swim lesson',
              'Lesson',                         # no status verb
              'Field trip to the zoo cancelled'):  # names a specific trip
        assert not d._GENERIC_STATUS_TITLE_RE.match(t), t


def test_subject_org_drops_kid_possessive_head():
    inst = _inst()
    assert inst._v2_org_from_subject("Caroline's chess lessons") == ''
    assert inst._v2_org_from_subject(CHESS_SUBJECT) == 'Story Time Chess'


def test_flag_default_off():
    import os
    os.environ.pop('GENERIC_TITLE_ORG', None)
    assert d._generic_title_org_enabled() is False


def test_flag_on_when_set(monkeypatch):
    monkeypatch.setenv('GENERIC_TITLE_ORG', '1')
    assert d._generic_title_org_enabled() is True


def test_fail_open_on_bad_title():
    out = _inst()._v2_generic_title_org_prefix(None, {'source_subject': CHESS_SUBJECT})
    assert out is None
