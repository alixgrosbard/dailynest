"""Camp-protection incident 2026-07-24.

A manually-run hygiene sweep on 2026-07-11 soft-dismissed 13 detected_camps
rows. Twelve are keepable under today's rules — including campmohawk.com,
campwalden-ny.com, camptaconic.com, camptlc.com and sldc.com (Spring Lake,
20 emails). A dismissed camp loses force-include protection, so its mail is
filtered as noise: the founder reported Spring Lake mail missing for two
weeks and this is why.

Two guarantees under test:
  1. RESTORE brings back only rows today's rules approve.
  2. Neither cleanup sweep can dismiss a keepable row again — the
     destructive direction is unreachable for a real camp.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from camp_detection import (
    is_camp_row_keepable,
    is_unmistakable_camp,
    is_camp_detection_denylisted,
    normalize_person_named_camp,
)

# The real 2026-07-11 casualties (domain, stored name).
# (domain, stored name, stored detection signals)
KILLED = [
    # Spring Lake: domain hides the camp, the SIGNALS prove it — the report.
    ('sldc.com', 'Sldc', "'camp' in sender display name; 9 camp-logistics mails"),
    ('campwalden-ny.com', 'Campwalden Ny', ''),
    ('campmohawk.com', 'Campmohawk', ''),
    ('camptaconic.com', 'Camptaconic', ''),
    ('camptlc.com', 'Timber Lake Camp', ''),
    ('fscamps.com', 'Fscamps', ''),
]
# Same sweep, correctly dismissed: no camp evidence at all. validuscap.com sent
# 109 mails and is a finance firm, not a camp — the sweep was not ALL wrong, so
# the restore must not resurrect this.
NO_EVIDENCE = [('validuscap.com', 'Validuscap', '')]
# Genuine junk from the same sweep — must STAY dismissed.
JUNK = [
    ('horacemann.org', 'Katie Diaz'),
    ('mail2.veracross.com', 'Joe Santos'),
    ('rollinghillsdaycamp.com', 'Jodi Pfeffer'),
]


class TestKeepableVerdicts:
    def test_every_real_camp_is_keepable(self):
        for dom, name, sig in KILLED:
            assert is_camp_row_keepable(dom, name, sig), f'{dom} must be keepable'

    def test_spring_lake_is_saved_by_its_signals_not_its_domain(self):
        # sldc.com has no camp token; only the stored detection signals show it.
        assert not is_camp_row_keepable('sldc.com', 'Sldc', '')
        assert is_camp_row_keepable(
            'sldc.com', 'Sldc', "'camp' in sender display name")

    def test_no_evidence_rows_stay_dismissed(self):
        for dom, name, sig in NO_EVIDENCE:
            assert not is_camp_row_keepable(dom, name, sig)

    def test_person_named_rows_stay_dismissed(self):
        # A camp DOMAIN outranks a person name (evidence beats naming); a
        # person name on a school/platform domain has no camp evidence.
        assert is_camp_row_keepable('rollinghillsdaycamp.com', 'Jodi Pfeffer')
        for dom, name in [('horacemann.org', 'Katie Diaz'),
                          ('mail2.veracross.com', 'Joe Santos')]:
            assert not is_camp_row_keepable(dom, name), f'{dom} must stay out'

    def test_personal_and_denylisted_never_keepable(self):
        assert not is_camp_row_keepable('gmail.com', 'Bob Smith')

    def test_unmistakable_camp_domains(self):
        assert is_unmistakable_camp('campmohawk.com', 'Campmohawk')
        assert is_unmistakable_camp('camptlc.com', 'Timber Lake Camp')
        assert not is_unmistakable_camp('gmail.com', 'Bob Smith')
        assert not is_unmistakable_camp('validuscap.com', 'Validuscap')

    def test_fail_safe_direction_on_error(self):
        # A type that makes the regex path RAISE must resolve to "protect the
        # row" — the destructive direction never wins on an error. (Empty/None
        # is not an error: it is simply "no camp signal".)
        assert is_unmistakable_camp(123, 456) is True
        assert not is_unmistakable_camp(None, None)


def _seed(db, rows, dismissed=True):
    uid = db.create_user('camp@example.com', 'g-camp-1', 'Camp')
    with db._connection() as conn:
        for dom, name, sig in rows:
            conn.execute(
                "INSERT INTO detected_camps (user_id, domain, camp_name, "
                "email_count, confidence, signals, dismissed_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (uid, dom, name, 20, 0.7, sig,
                 '2026-07-11 04:35:46' if dismissed else None))
        conn.commit()
    return uid


class TestRestoreRepair:
    def test_restore_dry_run_changes_nothing(self, temp_db):
        uid = _seed(temp_db, KILLED)
        res = temp_db.detected_camps_restore(is_camp_row_keepable, execute=False)
        assert res['count'] == len(KILLED)
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert live == 0

    def test_restore_execute_brings_back_real_camps(self, temp_db):
        uid = _seed(temp_db, KILLED)
        res = temp_db.detected_camps_restore(is_camp_row_keepable, execute=True)
        assert res['count'] == len(KILLED)
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert live == len(KILLED)

    def test_restore_leaves_junk_dismissed(self, temp_db):
        uid = _seed(temp_db, [('horacemann.org', 'Katie Diaz', ''),
                              ('gmail.com', 'Bob Smith', ''),
                              ('validuscap.com', 'Validuscap', '')])
        res = temp_db.detected_camps_restore(is_camp_row_keepable, execute=True)
        assert res['count'] == 0
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert live == 0


class TestSweepsCannotKillRealCamps:
    def test_domain_sweep_spares_keepable_rows(self, temp_db):
        uid = _seed(temp_db, KILLED, dismissed=False)
        # A denylist that (wrongly) claims EVERY domain is junk — the shape of
        # whatever fired on 2026-07-11.
        res = temp_db.detected_camps_cleanup(lambda d: True, execute=True)
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert res['count'] == 0
        assert live == len(KILLED), 'a real camp must survive a bad denylist'

    def test_person_sweep_spares_keepable_rows(self, temp_db):
        uid = _seed(temp_db, KILLED, dismissed=False)
        # A classifier that dismisses everything, and one that "normalizes"
        # to an empty value (which falls through to dismissal).
        for bad in (lambda n: ('dismiss', ''), lambda n: ('normalize', '')):
            temp_db.detected_camps_person_name_cleanup(bad, execute=True)
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert live == len(KILLED)

    def test_person_sweep_still_removes_real_person_rows(self, temp_db):
        uid = _seed(temp_db, [('horacemann.org', 'Katie Diaz', '')],
                    dismissed=False)
        res = temp_db.detected_camps_person_name_cleanup(
            normalize_person_named_camp, execute=True)
        assert res['count'] == 1
        with temp_db._connection() as conn:
            live = conn.execute(
                "SELECT count(*) FROM detected_camps WHERE user_id=? "
                "AND dismissed_at IS NULL", (uid,)).fetchone()[0]
        assert live == 0, 'genuine hygiene must still work'


class TestSignalsPrecision:
    """The dry-run catch (2026-07-24): a first cut matched any camp word in the
    stored signals — but the detector labels EVERY row with "N camp-logistics
    mails", so that protected a finance firm with 109 emails. Only the two
    IDENTITY signals count. Strings below are verbatim from prod."""

    IDENTITY = [
        ('sldc.com', 'Sldc',
         "'camp' in sender display name; 9 camp-logistics mails"),
        ('campmohawk.com', 'Campmohawk',
         "'camp' in sender domain; enrollment language: tuition; 3 camp-logistics mails"),
    ]
    CONTENT_ONLY = [
        ('validuscap.com', 'Validuscap',
         'enrollment language: tuition; 8 camp-logistics mails'),
        ('horacemann.org', 'Katie Diaz',
         'enrollment language: welcome to; 4 camp-logistics mails'),
        ('mail2.veracross.com', 'Joe Santos',
         'enrollment language: health forms; 2 camp-logistics mails'),
        ('shared1.ccsend.com', 'Ramah Berkshires Alumni Association',
         'enrollment language: first day of camp; 11 camp-logistics mails'),
    ]

    def test_identity_signals_protect(self):
        for dom, name, sig in self.IDENTITY:
            assert is_camp_row_keepable(dom, name, sig), dom

    def test_content_signals_do_not_protect(self):
        for dom, name, sig in self.CONTENT_ONLY:
            assert not is_camp_row_keepable(dom, name, sig), \
                f'{dom} has no camp IDENTITY signal and must stay dismissed'

    def test_denylist_still_outranks_an_identity_signal(self):
        assert not is_camp_row_keepable(
            'gmail.com', 'X', "'camp' in sender display name")
