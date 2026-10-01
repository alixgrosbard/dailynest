"""briefing_state_pg must not grow a second copy of the rules again.

It fell behind briefing_state (no self-contained source-backed amendments, no
amendment identity origin in Remember state) while it was a hand-translated
copy. It is now a thin adapter over the one implementation; these pin that.
"""
import inspect

import briefing_state
import briefing_state_pg

PUBLIC = ('register_item_source', 'apply_state_updates',
          'annotate_sms_candidates', 'build_remember_state')


def test_every_public_entry_point_has_a_postgres_twin():
    for name in PUBLIC:
        assert callable(getattr(briefing_state_pg, name)), name
        assert (inspect.signature(getattr(briefing_state_pg, name)).parameters.keys()
                == inspect.signature(getattr(briefing_state, name)).parameters.keys()), name


def test_the_twin_delegates_instead_of_copying():
    for name in PUBLIC:
        source = inspect.getsource(getattr(briefing_state_pg, name))
        assert '_shared.%s(' % name in source, name


def test_the_adapter_only_rewrites_placeholders():
    seen = []

    class _Cursor:
        def execute(self, sql, params):
            seen.append((sql, params))

    class _Conn:
        def cursor(self, cursor_factory=None):
            return _Cursor()

    cursor = briefing_state_pg._PgConn(_Conn()).execute(
        'SELECT 1 FROM t WHERE a=? AND b=?', ('x', 2))
    assert isinstance(cursor, _Cursor)
    assert seen == [('SELECT 1 FROM t WHERE a=%s AND b=%s', ('x', 2))]
