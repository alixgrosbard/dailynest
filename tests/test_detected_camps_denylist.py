"""FIX 4 (2026-07-08) — detected_camps denylist.

Prod detected_camps was ~32% junk: Amazon returns, Google Play, Substack
(Deuxmoi / Mo News), personal gmails, jewelry, doctors, financial firms. A camp
is never a personal inbox or a consumer-commerce store, so those senders are
denylisted BEFORE they can register — and an existing-row cleanup dismisses the
junk already stored. Real camp platforms are never touched.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import camp_detection as cd


# ---------- denylist predicate ------------------------------------------------

def test_personal_inboxes_denylisted():
    for d in ('gmail.com', 'icloud.com', 'yahoo.com', 'hotmail.com', 'aol.com'):
        assert cd.is_camp_detection_denylisted(d) is True, d


def test_consumer_commerce_denylisted():
    for d in ('amazon.com', 'google.com', 'apple.com', 'paypal.com',
              'substack.com', 'wave-18b2c5f9306e.intercom-mail.com'):
        assert cd.is_camp_detection_denylisted(d) is True, d


def test_marketing_domains_denylisted():
    # A domain in attribution_rules._MARKETING_DOMAINS is junk for detection too.
    assert cd.is_camp_detection_denylisted('doordash.com') is True


def test_real_camp_platforms_not_denylisted():
    for d in ('campminder.com', 'mail.campsite-mail.com', 'ses.iclasspro.com',
              'campbrain.com', 'hisawyer.com'):
        assert cd.is_camp_detection_denylisted(d) is False, d


def test_real_camp_domains_not_denylisted():
    for d in ('ramapocamp.com', 'campvega.com', 'campmohawk.com',
              'hamptoncountrydaycamp.com'):
        assert cd.is_camp_detection_denylisted(d) is False, d


def test_empty_and_garbage_fail_open():
    assert cd.is_camp_detection_denylisted('') is False
    assert cd.is_camp_detection_denylisted(None) is False


# ---------- filter at detection time ------------------------------------------

class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def get_scanner_seen_mail(self, user_id):
        return self._rows


def test_junk_filtered_at_detect():
    """A gmail sender with two camp-signal subjects must NOT register."""
    rows = [
        {'sender': 'Jennifer Katz <jkatz@gmail.com>',
         'subject': 'Camp forms and schedule', 'date': '2026-06-01'},
        {'sender': 'Jennifer Katz <jkatz@gmail.com>',
         'subject': 'Session and packing list', 'date': '2026-06-02'},
    ]
    out = cd.detect_camps_for_user(_FakeDB(rows), 'u1')
    assert all(c.domain != 'gmail.com' for c in out)


def test_amazon_returns_filtered_at_detect():
    rows = [
        {'sender': 'return@amazon.com',
         'subject': 'Your camp gear return + schedule', 'date': '2026-06-01'},
        {'sender': 'return@amazon.com',
         'subject': 'Camp order forms confirmed', 'date': '2026-06-02'},
    ]
    out = cd.detect_camps_for_user(_FakeDB(rows), 'u1')
    assert all(c.domain != 'amazon.com' for c in out)


def test_real_camp_still_detected_with_denylist_active():
    """The denylist must not suppress a genuine camp-platform sender."""
    rows = [
        {'sender': 'Mohawk Day Camp <camp@mail.campsite-mail.com>',
         'subject': 'Welcome to camp! Your camper forms', 'date': '2026-06-01'},
        {'sender': 'Mohawk Day Camp <camp@mail.campsite-mail.com>',
         'subject': 'Packing list and bus schedule', 'date': '2026-06-02'},
    ]
    out = cd.detect_camps_for_user(_FakeDB(rows), 'u1')
    assert any(c.domain == 'mail.campsite-mail.com' for c in out)


# ---------- cleanup DB method (dry / execute) ---------------------------------

class _CleanupDB:
    """Minimal stand-in exercising Database.detected_camps_cleanup's contract."""
    def __init__(self, rows):
        # rows: list of dicts {user_id, domain, camp_name, dismissed_at}
        self.rows = rows

    # borrow the real method, bound to this fake
    from database import Database as _RealDB
    detected_camps_cleanup = _RealDB.detected_camps_cleanup

    class _Conn:
        def __init__(self, outer):
            self.outer = outer
            self.row_factory = None

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=()):
            s = sql.lower()
            if s.startswith('select'):
                self._result = [r for r in self.outer.rows
                                if r.get('dismissed_at') is None]
                return self
            if s.startswith('update'):
                _now, uid, dom = params
                for r in self.outer.rows:
                    if (r['user_id'] == uid and r['domain'] == dom
                            and r.get('dismissed_at') is None):
                        r['dismissed_at'] = _now
                return self
            return self

        def fetchall(self):
            return self._result

        def commit(self):
            pass

    def _connection(self):
        return _CleanupDB._Conn(self)


def test_cleanup_dry_mutates_nothing():
    rows = [
        {'user_id': 'u1', 'domain': 'amazon.com', 'camp_name': 'return',
         'dismissed_at': None},
        {'user_id': 'u1', 'domain': 'campminder.com', 'camp_name': 'Real Camp',
         'dismissed_at': None},
    ]
    db = _CleanupDB(rows)
    res = db.detected_camps_cleanup(cd.is_camp_detection_denylisted,
                                    execute=False)
    assert res['count'] == 1
    assert res['matched'][0]['domain'] == 'amazon.com'
    # nothing dismissed on dry run
    assert all(r['dismissed_at'] is None for r in rows)


def test_cleanup_execute_dismisses_junk_only():
    rows = [
        {'user_id': 'u1', 'domain': 'amazon.com', 'camp_name': 'return',
         'dismissed_at': None},
        {'user_id': 'u2', 'domain': 'gmail.com', 'camp_name': 'A Person',
         'dismissed_at': None},
        {'user_id': 'u1', 'domain': 'campminder.com', 'camp_name': 'Real Camp',
         'dismissed_at': None},
    ]
    db = _CleanupDB(rows)
    res = db.detected_camps_cleanup(cd.is_camp_detection_denylisted,
                                    execute=True)
    assert res['count'] == 2
    by_dom = {r['domain']: r for r in rows}
    assert by_dom['amazon.com']['dismissed_at'] is not None
    assert by_dom['gmail.com']['dismissed_at'] is not None
    assert by_dom['campminder.com']['dismissed_at'] is None  # real camp untouched
