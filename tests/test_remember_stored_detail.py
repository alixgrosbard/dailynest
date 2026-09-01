"""A stored row's DETAIL must reach the writer, not just its title.

J Korver's 2026-08-28 letter (his second) rendered "Pace JV Volleyball
practice" with the description "Scheduled JV volleyball practice." — a
restatement, because the email describing that practice was older than the
2-day window and the MEMORY line the writer saw carried only title/date/kid.

Same defect stored_clock.py fixed for the clock, one field over.
Offline, no network.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


ROW = {
    'title': 'Pace JV Volleyball practice',
    'start_time': '2026-08-28 16:00',
    'child_name': 'Kyra',
    'description': 'Practice 4:00-6:00 PM in Boyd. Bring water and knee pads.',
}


class TestTheDetailReachesTheWriter:
    def test_stored_detail_is_carried(self):
        out = oneshot_digest.remember_detail_suffix(
            ROW, 'Pace JV Volleyball practice')
        assert 'Boyd' in out and 'knee pads' in out

    def test_long_detail_is_clipped_at_a_word_boundary(self):
        row = dict(ROW, description='word ' * 100)
        out = oneshot_digest.remember_detail_suffix(row, ROW['title'])
        assert len(out) <= oneshot_digest.REMEMBER_DETAIL_CHARS + 1
        assert out.endswith('…')
        assert not out.rstrip('…').endswith(' ')

    def test_restatement_is_not_fed_back(self):
        """Feeding a restatement back would teach the writer to make another.

        Uses the shared comparator, so it catches what that catches: an
        equal, subset, or reworded title. A near-restatement that adds a
        real word ("Scheduled ...") passes through, which costs a few
        tokens and cannot make the letter worse than it is today. No
        filler-word vocabulary is invented here on purpose.
        """
        for same in ('JV volleyball practice',
                     'Pace JV Volleyball practice',
                     'Volleyball practice for Pace'):
            assert oneshot_digest.remember_detail_suffix(
                dict(ROW, description=same), ROW['title']) == '', same

    def test_real_detail_is_never_mistaken_for_a_restatement(self):
        for real in ('Practice 4:00-6:00 PM in Boyd.',
                     'Bring water and knee pads; enter by the north gate.',
                     'Moved to the auxiliary gym this week.'):
            assert oneshot_digest.remember_detail_suffix(
                dict(ROW, description=real), ROW['title']), real

    def test_empty_and_broken_rows_cost_only_the_detail(self):
        assert oneshot_digest.remember_detail_suffix(
            dict(ROW, description=''), ROW['title']) == ''
        assert oneshot_digest.remember_detail_suffix(
            dict(ROW, description=None), ROW['title']) == ''
        assert oneshot_digest.remember_detail_suffix(
            object(), ROW['title']) == ''

    def test_kill_switch(self, monkeypatch):
        monkeypatch.setenv('REMEMBER_STORED_DETAIL', '0')
        assert oneshot_digest.remember_detail_suffix(ROW, ROW['title']) == ''
        monkeypatch.delenv('REMEMBER_STORED_DETAIL', raising=False)
        assert oneshot_digest.remember_detail_suffix(ROW, ROW['title'])


class TestTheMemoryBlockItself:
    def _db(self, monkeypatch):
        from unittest.mock import MagicMock
        db = MagicMock()
        db.get_dismissed_titles.return_value = []
        db.get_open_action_items.return_value = []
        db.get_week_ahead_events.return_value = [ROW]
        db.get_user_digest_history.return_value = []
        return db

    def test_memory_line_carries_the_detail(self, monkeypatch):
        monkeypatch.delenv('REMEMBER_STORED_DETAIL', raising=False)
        block = oneshot_digest.build_remember_block(
            self._db(monkeypatch), 'u1', 'new@example.com', '2026-08-28')
        line = [l for l in block.split('\n')
                if l.startswith('- Pace JV Volleyball practice')]
        assert line, block
        assert 'Boyd' in line[0], line[0]
        assert 'Kyra' in line[0], line[0]

    def test_off_keeps_the_old_line(self, monkeypatch):
        monkeypatch.setenv('REMEMBER_STORED_DETAIL', '0')
        block = oneshot_digest.build_remember_block(
            self._db(monkeypatch), 'u1', 'new@example.com', '2026-08-28')
        line = [l for l in block.split('\n')
                if l.startswith('- Pace JV Volleyball practice')]
        assert line and 'Boyd' not in line[0], line
