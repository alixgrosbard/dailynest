"""The subject must flag what is happening TODAY.

Founder, 2026-07-28: "The subject line should be flagging the thing that is
today." Her digest that morning went out as

    Tomorrow: Ramapo Camp Office: Magic Show (Week 5) + 16 more

while a TODAY item sat in the email: "Bake Sale at Ethical Culture Fieldston
School, Bring Brownies - Today".

Cause: general-school items are PARTITIONED OUT of the lists the subject
composer draws from, into their own block. They render, but they were
invisible to the subject, so a today-dated general-school item could never
win no matter how imminent. Today-ness must beat which section a row happens
to render in.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender  # noqa: E402


class _DB:
    def get_user_children(self, *a, **k):
        return [{'name': 'Jack'}, {'name': 'Lucie'}]

    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


def _sender():
    s = DigestSender(None, 'https://dailynest.io', _DB(), user_id='u1')
    s._render_variant = 'new'
    return s


class TestGeneralSchoolItemsAreSubjectCandidates:
    def test_today_general_school_item_is_offered_to_the_composer(self):
        s = _sender()
        s._v2_rendered_op_items = []
        s._v2_general_school_items = [{
            'title': 'Bake Sale at Ethical Culture Fieldston School, '
                     'Bring Brownies',
            'child': 'Family', 'date': '2026-07-28',
        }]
        cands = s._v2_subject_voice_candidates({})
        assert any('Bake Sale' in (c.get('text') or '') for c in cands), (
            'a rendered today-dated general-school item must be a subject '
            'candidate')

    def test_its_date_is_carried_so_today_can_win(self):
        s = _sender()
        s._v2_rendered_op_items = []
        s._v2_general_school_items = [
            {'title': 'Bake Sale', 'child': 'Family', 'date': '2026-07-28'}]
        c = [x for x in s._v2_subject_voice_candidates({})
             if 'Bake Sale' in (x.get('text') or '')][0]
        assert c['date'] == '2026-07-28'

    def test_action_shaped_general_item_uses_its_deadline(self):
        s = _sender()
        s._v2_rendered_op_items = []
        s._v2_general_school_items = [
            {'task': 'Bring brownies', 'child': 'Family',
             'deadline': '2026-07-28'}]
        c = [x for x in s._v2_subject_voice_candidates({})
             if 'brownies' in (x.get('text') or '')][0]
        assert c['date'] == '2026-07-28'
        assert c['kind'] == 'action'

    def test_absent_attribute_is_harmless(self):
        s = _sender()
        s._v2_rendered_op_items = []
        assert isinstance(s._v2_subject_voice_candidates({}), list)

    def test_non_dict_entries_do_not_raise(self):
        s = _sender()
        s._v2_rendered_op_items = []
        s._v2_general_school_items = ['junk', None, 42]
        assert isinstance(s._v2_subject_voice_candidates({}), list)


class TestPerRenderIsolation:
    """One user's general-school block must never leak into another's
    subject line."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'digest_sender.py')).read()

    def test_reset_before_each_partition(self):
        src = self._src()
        i_reset = src.index('self._v2_general_school_items = []')
        i_assign = src.index('self._v2_general_school_items = list(_gs_items')
        assert i_reset < i_assign, 'reset must precede assignment'

    def test_only_assigned_when_the_block_actually_renders(self):
        # A partition whose block did not render is rolled back, so its items
        # are NOT in the email and must not be named by the subject.
        src = self._src()
        i_guard = src.index('if _gs_block:')
        i_assign = src.index('self._v2_general_school_items = list(_gs_items')
        assert i_guard < i_assign
