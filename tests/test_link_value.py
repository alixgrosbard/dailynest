"""Does the link reader ever earn its keep? (measurement, 2026-09-01)

The camp link reader has followed up to eight links per email since
2026-08-26 and has never logged whether any of it reached a parent.
Founder: "we don't need all these links!! did we ever even check them at
all before?" The answer was no.

These pin the instrument, not the feature. The thing that matters most
is the LAST class: a measurement that can break a letter is worse than
no measurement.
"""

import pytest

import link_value as lv

ENV = 'LINK_VALUE_AUDIT'


@pytest.fixture(autouse=True)
def _clean():
    lv.reset()
    yield
    lv.reset()


def _parsed(*titles, **kw):
    return {'events': [{'title': t, 'description': kw.get('desc', '')}
                       for t in titles]}


class TestCredit:
    def test_a_fetch_whose_words_reach_a_row_is_earned(self):
        lv.record('m1', 'Camp Yavneh <info@campyavneh.org>', 'Shabbat',
                  body_before='Click here for the guide.',
                  appended='Session dates: Machaneh Yavneh runs June 24.')
        out = lv.audit('a@b.com',
                       _parsed('Machaneh Yavneh session begins June 24'))
        assert out['earned'] == 1 and out['wasted'] == 0

    def test_a_fetch_nothing_uses_is_wasted(self):
        lv.record('m1', 'Ulta Beauty <u-mail@e.ulta.com>', 'New skin care',
                  body_before='Shop now.',
                  appended='Peach Lily moisturiser hyaluronic serum bundle')
        out = lv.audit('a@b.com', _parsed('Soccer practice Tuesday'))
        assert out['earned'] == 0 and out['wasted'] == 1
        assert 'Ulta' in out['senders_wasted'][0]

    def test_words_the_email_already_said_earn_nothing(self):
        """The whole point. If the body already carried it, the fetch
        bought us nothing even though the row uses those words."""
        lv.record('m1', 'Camp <info@camp.org>', 'Dates',
                  body_before='Machaneh Yavneh runs June 24.',
                  appended='Machaneh Yavneh runs June 24.')
        out = lv.audit('a@b.com',
                       _parsed('Machaneh Yavneh session begins June 24'))
        assert out['earned'] == 0, 'duplicate content must not get credit'

    def test_one_coincidental_word_is_not_credit(self):
        lv.record('m1', 'X <x@x.com>', 'S', body_before='',
                  appended='trampoline')
        out = lv.audit('a@b.com', _parsed('Trampoline park birthday'))
        assert out['earned'] == 0

    def test_generic_words_cannot_buy_credit(self):
        """'register', 'information', 'session' appear in every email
        ever written; they prove nothing about where a row came from."""
        lv.record('m1', 'X <x@x.com>', 'S', body_before='',
                  appended='Please register today for more information')
        out = lv.audit('a@b.com',
                       _parsed('Register for information session'))
        assert out['earned'] == 0


class TestScoping:
    def test_one_familys_fetch_is_not_credited_to_the_next(self):
        lv.record('m1', 'Camp <info@camp.org>', 'S', body_before='',
                  appended='Machaneh Yavneh bunk assignments')
        lv.reset()
        out = lv.audit('next@family.com',
                       _parsed('Machaneh Yavneh bunk assignments'))
        assert out['fetches'] == 0

    def test_audit_clears_so_a_second_letter_starts_empty(self):
        lv.record('m1', 'C <c@c.org>', 'S', body_before='', appended='alpha')
        lv.audit('a@b.com', _parsed('x'))
        assert lv.audit('a@b.com', _parsed('x'))['fetches'] == 0

    def test_tracking_is_bounded(self):
        for i in range(lv._MAX_TRACKED + 50):
            lv.record(f'm{i}', 'C <c@c.org>', 'S', body_before='',
                      appended='alpha bravo')
        assert lv.audit('a@b.com', _parsed('x'))['fetches'] <= lv._MAX_TRACKED


class TestKillSwitch:
    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv(ENV, raising=False)
        assert lv.audit_enabled() is True

    def test_off_records_and_reports_nothing(self, monkeypatch):
        monkeypatch.setenv(ENV, '0')
        lv.record('m1', 'C <c@c.org>', 'S', body_before='', appended='alpha')
        assert lv.audit('a@b.com', _parsed('alpha'))['fetches'] == 0


class TestNeverBreaksALetter:
    """A measurement that can break a letter is worse than no
    measurement. Every one of these used to be a real outage shape."""

    @pytest.mark.parametrize('bad', [None, 123, object(), b'bytes', []])
    def test_record_swallows_any_garbage(self, bad):
        lv.record(bad, bad, bad, bad, bad)  # must not raise

    @pytest.mark.parametrize('bad', [None, 123, 'string', [], object()])
    def test_audit_swallows_any_garbage(self, bad):
        lv.audit(bad, bad)  # must not raise

    def test_audit_survives_rows_that_are_not_dicts(self):
        lv.record('m1', 'C <c@c.org>', 'S', body_before='', appended='alpha')
        out = lv.audit('a@b.com', {'events': ['not a dict', None, 42]})
        assert out['fetches'] == 1

    def test_it_is_not_imported_by_any_send_path_at_module_level(self):
        """Imported lazily inside try/except at both call sites, so a
        broken instrument cannot stop a letter being written."""
        for path in ('gmail_client.py', 'oneshot_digest.py'):
            src = open(path).read()
            assert '\nimport link_value' not in src, (
                f'{path} imports link_value at module level')
            assert 'import link_value' in src, f'{path} lost the wiring'


class TestItDoesNotOverclaim:
    """House rule: grade the Resend HTML, never a local view of the
    letter. This instrument reads the WRITER's rows, one step earlier,
    so it must never present itself as the shipped letter."""

    def test_the_log_line_names_its_stage(self, capsys):
        lv.record('m1', 'C <c@c.org>', 'S', body_before='',
                  appended='machaneh yavneh bunk')
        lv.audit('a@b.com', _parsed('Machaneh Yavneh bunk assignments'))
        line = capsys.readouterr().out
        assert 'stage=writer_rows' in line
        assert 'earned_upper_bound=' in line, (
            'earned must be labelled an upper bound -- the checker can '
            'still hide the row it is crediting')
