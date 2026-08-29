"""Is it safe to restart the box right now?

Three deploys on 2026-08-26 landed inside the 7am ET send wave and each
one killed a letter mid-write. Nothing stopped them because nothing could
answer the question. These tests pin the answer.

No wall-clock reads: every case injects an explicit UTC hour.
"""

from datetime import datetime, timezone

import pytest

import send_window as sw


def _at(hour, minute=0):
    return datetime(2026, 8, 26, hour, minute, tzinfo=timezone.utc)


class _DB:
    """Minimal stand-in for the digest_jobs count. No network, no file."""

    def __init__(self, running=0, boom=False):
        self.running = running
        self.boom = boom

    def _connection(self):
        db = self

        class _Conn:
            def __enter__(self_inner):
                if db.boom:
                    raise RuntimeError('disk gone')
                return self_inner

            def __exit__(self_inner, *a):
                return False

            def execute(self_inner, *a, **k):
                class _Cur:
                    def fetchone(_):
                        return (db.running,)
                return _Cur()

        return _Conn()


class TestTheClock:
    def test_the_seven_am_et_wave_is_a_heavy_window(self):
        busy, heavy, why = sw.clock_state(_at(11, 5))
        assert busy and heavy
        assert '26 families' in why

    def test_the_evening_wave_is_a_heavy_window(self):
        busy, heavy, _ = sw.clock_state(_at(23, 40))
        assert busy and heavy

    def test_a_thin_send_hour_is_busy_but_not_heavy(self):
        busy, heavy, why = sw.clock_state(_at(16, 30))
        assert busy is True and heavy is False
        # Alix reads this sentence. One family "starts", several "start".
        assert '1 family starts their briefing' in why
        busy, heavy, why = sw.clock_state(_at(12, 30))
        assert busy is True and heavy is False
        assert '5 families start their briefing' in why

    def test_an_hour_after_a_send_hour_is_still_busy(self):
        # 15:00 has no sends of its own, but 14:00 has five and a letter
        # takes minutes.
        assert sw.SEND_CENSUS_UTC.get(15) is None
        busy, heavy, why = sw.clock_state(_at(15, 10))
        assert busy is True and heavy is False
        assert 'still be running' in why

    def test_the_measured_quiet_band_is_clear(self):
        for hour in (3, 4, 5, 6, 7):
            busy, heavy, _ = sw.clock_state(_at(hour))
            assert busy is False, f'{hour:02d}:00 UTC should be clear'

    def test_the_heavy_windows_are_the_two_real_waves(self):
        assert sw.heavy_hours_utc() == [11, 23]

    def test_next_quiet_hour_looks_forward(self):
        nxt = sw.next_quiet_hour_utc(_at(11))
        assert nxt is not None
        busy, _heavy, _why = sw.clock_state(_at(nxt))
        assert busy is False


class TestTheFloor:
    def test_a_briefing_in_flight_blocks_a_restart_even_in_a_quiet_hour(self):
        out = sw.restart_safety(_DB(running=1), now=_at(4))
        assert out['safe_to_restart'] is False
        assert out['digests_in_flight'] == 1
        assert 'being written' in out['verdict']

    def test_a_quiet_hour_with_nothing_running_is_safe(self):
        out = sw.restart_safety(_DB(running=0), now=_at(4))
        assert out['safe_to_restart'] is True
        assert out['verdict'] == 'Safe to restart.'

    def test_the_send_wave_is_never_safe_even_with_nothing_running(self):
        out = sw.restart_safety(_DB(running=0), now=_at(11, 5))
        assert out['safe_to_restart'] is False
        assert 'heavy send window' in out['verdict']

    def test_an_unreadable_count_is_not_zero(self):
        out = sw.restart_safety(_DB(boom=True), now=_at(4))
        assert out['safe_to_restart'] is False
        assert out['digests_in_flight'] is None

    def test_it_never_raises(self):
        class _Broken:
            def _connection(self):
                raise RuntimeError('nope')

        out = sw.restart_safety(_Broken(), now=_at(4))
        assert out['safe_to_restart'] is False

    def test_the_answer_carries_no_addresses(self):
        out = sw.restart_safety(_DB(running=2), now=_at(11))
        blob = repr(out)
        assert '@' not in blob


class TestTheEndpoint:
    def test_deploy_safety_needs_no_key(self, client):
        r = client.get('/deploy-safety')
        assert r.status_code == 200
        body = r.get_json()
        assert 'safe_to_restart' in body and 'verdict' in body
