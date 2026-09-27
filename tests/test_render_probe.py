"""Render probe (account_diagnostics.RENDER_PROBE_QUEUE): the proof
mechanism for the d851685 same-source fold on REAL data, with a hard
no-customer-send guarantee.

Contract under test:
  * VERDICT both directions: a >=6-row same-source same-day pile whose fold
    marker is in the rendered HTML reads "unfolded_source now PASSES (pile
    folds)"; a pile with no marker reads "STILL FAILS: N same-day rows...".
    No qualifying pile -> an explicitly vacuous verdict (the probe must not
    claim a fix it didn't exercise).
  * The report lists the pile's source identity (subject + sender), every
    row TITLE, which fold path claimed the pile (data-dn-fold carrier), the
    render byte size, and all other gate findings.
  * Founder control entry carries the three Through-eyebrow/preheader
    booleans.
  * Exactly-once via the 'diag:' claim namespace; fail-open everywhere.
  * NO-SEND: the default runner (DigestSender dry_run lane) never calls
    email_service.send_email for the customer and writes no digest_history
    row; the ONLY email is the founder report.
"""

import datetime
import uuid

import account_diagnostics as ad
import digest_safety_gate as dsg


JP = 'jpkafenbaum@gmail.com'
FOUNDER = 'alixgrosbard@gmail.com'

PILE_SRC = 'gm-friday-notes-1'
PILE_DAY = '2026-06-12'
PILE_SUBJECT = 'Friday Notes: Week of June 8'
PILE_SENDER = 'Trevor Day School <news@trevorday.org>'


def _pile_rows(n=17, src=PILE_SRC, day=PILE_DAY):
    """Durable-store-shaped Coming Up rows (start_time, not date) — the
    shape that used to fall out of both the fold and the gate keying."""
    return [{
        'title': f'School item {i} spring concert',
        'start_time': f'{day} 09:00',
        'gmail_id': src,
        'source_subject_full': PILE_SUBJECT,
        'source_sender': PILE_SENDER,
    } for i in range(n)]


def _marker(src=PILE_SRC, day=PILE_DAY):
    return dsg._fold_marker(src, day)


def _gs_folded_html(src=PILE_SRC, day=PILE_DAY):
    """A render where the General School pile grouping claimed the pile —
    the d851685 source line (div + letter-spacing:1.2px + From {Org})."""
    return (
        '<html><body>'
        f'<div data-dn-fold="{_marker(src, day)}" '
        'style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
        'color:#8a8a94;letter-spacing:1.2px;text-transform:uppercase;'
        'margin:10px 0 2px 0;">From Trevor Day School: Friday Notes</div>'
        '<div>School item 0 spring concert</div>'
        '</body></html>')


def _banner_folded_html(src=PILE_SRC, day=PILE_DAY):
    """A render where the source-group banner claimed the pile (td carrier,
    _v2_source_group_banner_html)."""
    return (
        '<html><body><table><tr>'
        f'<td data-dn-fold="{_marker(src, day)}" '
        'style="padding:18px 0 0 0;vertical-align:top;">'
        '<div style="letter-spacing:1.8px;text-transform:uppercase;">'
        'From Trevor Day School: Friday Notes</div></td>'
        '</tr></table>'
        '<div>School item 0 spring concert</div>'
        '</body></html>')


_UNFOLDED_HTML = ('<html><body><div>School item 0 spring concert</div>'
                  '<div>School item 1 spring concert</div></body></html>')


def _runner(html, coming_up, actions=(), subject='Today from DailyNest'):
    def run(db, user):
        return {'html': html, 'subject': subject,
                'coming_up': list(coming_up), 'actions': list(actions)}
    return run


def _seed_user(db, email=JP, name='JP'):
    return db.create_user(email, f'g-{email}-{uuid.uuid4().hex[:6]}', name)


# ---------------------------------------------------------------------------
# Verdicts — both directions, plus the honest vacuous case.
# ---------------------------------------------------------------------------

class TestVerdicts:
    def test_unfolded_pile_reads_still_fails_with_count(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, _pile_rows(17)))
        assert probe['verdict'].startswith('STILL FAILS: 17 same-day rows')

    def test_folded_pile_reads_passes(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_gs_folded_html(), _pile_rows(17)))
        assert probe['verdict'].startswith(
            'unfolded_source now PASSES (pile folds)')

    def test_passing_verdict_agrees_with_the_real_gate(self, temp_db):
        """The probe's own pile math and the gate's check_unfolded_source
        share the keyer — a PASSES verdict must coincide with the gate NOT
        firing unfolded_source, and STILL FAILS with it firing."""
        _seed_user(temp_db)
        passing = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_gs_folded_html(), _pile_rows(17)))
        assert not any(f['check_id'] == 'unfolded_source'
                       for f in passing['findings'])
        failing = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, _pile_rows(17)))
        assert any(f['check_id'] == 'unfolded_source'
                   for f in failing['findings'])

    def test_no_qualifying_pile_is_explicitly_vacuous(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, _pile_rows(3)))
        assert probe['verdict'].startswith('NO QUALIFYING PILE')
        assert '3 row(s)' in probe['verdict']
        assert 'neither proves nor disproves' in probe['verdict']

    def test_durable_coming_up_shape_is_counted(self, temp_db):
        """The pile rows carry start_time (no `date`) — the gap d851685
        closed. The probe must key them anyway (shared source_day)."""
        _seed_user(temp_db)
        rows = _pile_rows(8)
        for r in rows:
            assert 'date' not in r
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, rows))
        assert probe['pile'] and probe['pile']['n'] == 8

    def test_action_pile_counts_on_deadline(self, temp_db):
        _seed_user(temp_db)
        actions = [{'task': f'Return form {i}', 'deadline': PILE_DAY,
                    'gmail_id': PILE_SRC,
                    'source_subject_full': PILE_SUBJECT,
                    'source_sender': PILE_SENDER} for i in range(7)]
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, [], actions))
        assert probe['verdict'].startswith('STILL FAILS: 7 same-day rows')


# ---------------------------------------------------------------------------
# Report content: titles, source identity, fold path, bytes, gate findings.
# ---------------------------------------------------------------------------

class TestReportContent:
    def test_report_names_pile_source_and_every_title(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, _pile_rows(17)))
        subject, body = ad.compose_render_probe_email(probe)
        assert subject == f'Render probe: {JP}'
        assert body.startswith('VERDICT:')
        assert PILE_SUBJECT in body
        assert PILE_SENDER in body
        for i in range(17):
            assert f'School item {i} spring concert' in body

    def test_report_carries_marker_and_render_bytes(self, temp_db):
        _seed_user(temp_db)
        html = _gs_folded_html()
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(html, _pile_rows(17)))
        _, body = ad.compose_render_probe_email(probe)
        assert _marker() in body
        assert 'marker found in render: YES' in body
        assert f"{len(html.encode('utf-8')):,} bytes" in body

    def test_gs_fold_path_classified(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_gs_folded_html(), _pile_rows(17)))
        assert 'General School pile grouping' in probe['pile']['fold_path']
        assert 'From Trevor Day School' in probe['pile']['banner_text']
        _, body = ad.compose_render_probe_email(probe)
        assert 'General School pile grouping' in body
        assert 'From Trevor Day School: Friday Notes' in body

    def test_banner_fold_path_classified(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP,
            render_runner=_runner(_banner_folded_html(), _pile_rows(17)))
        assert 'source banner above full member rows' in probe['pile']['fold_path']

    def test_other_gate_findings_included(self, temp_db):
        """An oversized render must surface in the report alongside the
        fold verdict — 'all other gate findings'."""
        _seed_user(temp_db)
        fat = _gs_folded_html() + ('x' * 103_000)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(fat, _pile_rows(17)))
        _, body = ad.compose_render_probe_email(probe)
        assert 'gmail_clip' in body

    def test_clean_pass_reports_no_findings(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_gs_folded_html(), _pile_rows(17)))
        _, body = ad.compose_render_probe_email(probe)
        assert 'every check passes' in body


# ---------------------------------------------------------------------------
# Founder controls (Through-eyebrow + preheader booleans).
# ---------------------------------------------------------------------------

def _founder_html(through=True, stale_wed=False,
                  preheader="Daniel's 4th Birthday Party at 2pm"):
    bits = ['<html><body>']
    bits.append('<div style="display:none;overflow:hidden;line-height:1;">'
                f'{preheader}&nbsp;&nbsp;</div>')
    if stale_wed:
        bits.append('<div>Wed, Jun 10 · NYC Elite June Awards Week</div>')
    if through:
        bits.append('<div>Through Jun 14 · NYC Elite June Awards Week</div>')
    bits.append('</body></html>')
    return ''.join(bits)


class TestFounderControls:
    def test_three_booleans_true_in_founder_report(self, temp_db):
        _seed_user(temp_db, email=FOUNDER, name='Alix')
        actions = [{'task': "RSVP for Daniel's 4th Birthday Party if you "
                            "haven't done so yet",
                    'deadline': PILE_DAY, 'gmail_id': 'rsvp-1',
                    'source_subject_full': "Daniel's 4th Birthday Party",
                    'source_sender': 'Paperless Post <i@paperlesspost.com>'}]
        probe = ad.gather_render_probe(
            temp_db, FOUNDER,
            render_runner=_runner(_founder_html(), [], actions))
        fc = probe['founder_controls']
        assert fc['wed_jun_10_absent'] is True
        assert fc['through_jun_14_present'] is True
        assert fc['preheader_leads_with_party'] is True
        assert fc['preheader_party_title'] == "Daniel's 4th Birthday Party"
        _, body = ad.compose_render_probe_email(probe)
        assert 'FOUNDER CONTROLS' in body
        assert "'Wed, Jun 10' absent:      True" in body
        assert "'Through Jun 14' present:  True" in body
        assert 'preheader leads with party: True' in body

    def test_booleans_flip_on_the_defect_shapes(self, temp_db):
        _seed_user(temp_db, email=FOUNDER, name='Alix')
        html = _founder_html(
            through=False, stale_wed=True,
            preheader="RSVP for Daniel's 4th Birthday Party if you haven't "
                      "done so yet")
        probe = ad.gather_render_probe(temp_db, FOUNDER,
                                       render_runner=_runner(html, []))
        fc = probe['founder_controls']
        assert fc['wed_jun_10_absent'] is False
        assert fc['through_jun_14_present'] is False
        assert fc['preheader_leads_with_party'] is False

    def test_jp_report_has_no_founder_controls(self, temp_db):
        _seed_user(temp_db)
        probe = ad.gather_render_probe(
            temp_db, JP, render_runner=_runner(_UNFOLDED_HTML, _pile_rows(17)))
        assert probe['founder_controls'] is None
        _, body = ad.compose_render_probe_email(probe)
        assert 'FOUNDER CONTROLS' not in body


# ---------------------------------------------------------------------------
# Processor: exactly-once, fail-open, founder-report-only.
# ---------------------------------------------------------------------------

class TestProcessor:
    def test_sends_once_then_skips(self, temp_db, monkeypatch):
        _seed_user(temp_db)
        monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE', (('rp-1', JP),))
        runner = _runner(_gs_folded_html(), _pile_rows(17))
        sent = []
        s1 = ad.process_queued_render_probes(
            db=temp_db, send=lambda s, b: (sent.append((s, b)) or {'id': 'test-receipt'}),
            render_runner=runner)
        s2 = ad.process_queued_render_probes(
            db=temp_db, send=lambda s, b: (sent.append((s, b)) or {'id': 'test-receipt'}),
            render_runner=runner)
        assert s1['sent'] == 1 and s2['sent'] == 0 and s2['skipped'] == 1
        assert len(sent) == 1
        assert sent[0][0] == f'Render probe: {JP}'
        assert 'unfolded_source now PASSES' in sent[0][1]

    def test_claim_namespace_shared_with_diag_lane(self, temp_db):
        # 'diag:'-prefixed claims; a plain code-test-send claim on the same
        # key must not block the probe.
        assert temp_db.claim_code_test_send('rp-ns', JP) is True
        assert temp_db.claim_code_test_send('diag:rp-ns', JP) is True

    def test_render_error_fails_open_and_still_reports(self, temp_db,
                                                       monkeypatch):
        _seed_user(temp_db)
        monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE', (('rp-2', JP),))

        def boom(db, user):
            raise RuntimeError('renderer exploded')

        sent = []
        s = ad.process_queued_render_probes(
            db=temp_db, send=lambda s_, b: (sent.append((s_, b)) or {'id': 'test-receipt'}),
            render_runner=boom)
        assert s['sent'] == 1
        assert 'PROBE FAILED: render raised: renderer exploded' in sent[0][1]
        assert 'RENDER TRACEBACK' in sent[0][1]

    def test_user_not_found_still_reports(self, temp_db, monkeypatch):
        monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE',
                            (('rp-3', 'nobody@example.com'),))
        sent = []
        s = ad.process_queued_render_probes(
            db=temp_db, send=lambda s_, b: (sent.append(b) or {'id': 'test-receipt'}))
        assert s['sent'] == 1
        assert 'PROBE FAILED: user not found' in sent[0]

    def test_send_error_contained_per_entry(self, temp_db, monkeypatch):
        _seed_user(temp_db)
        monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE',
                            (('rp-4a', JP), ('rp-4b', JP)))
        runner = _runner(_UNFOLDED_HTML, _pile_rows(17))
        calls = []

        def flaky(subj, body):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('resend down')
            return {'id': 'test-receipt'}

        s = ad.process_queued_render_probes(db=temp_db, send=flaky,
                                            render_runner=runner)
        assert s['errors'] == 1 and s['sent'] == 1

    def test_queue_targets_jp_and_founder_control(self):
        keys = dict(ad.RENDER_PROBE_QUEUE)
        assert keys.get('render-probe-jp-2026-06-12-a') == JP
        assert keys.get('render-probe-alix-2026-06-12-a') == FOUNDER


# ---------------------------------------------------------------------------
# NO-SEND guarantee through the REAL dry-run lane (default runner).
# ---------------------------------------------------------------------------

class TestNoSendGuarantee:
    _PILE_TITLES = (
        'Bake sale fundraiser', 'Picture day retakes',
        'Spring concert rehearsal', 'Field trip permission slips',
        'Library books due', 'Pajama spirit day', 'Soccer team photos',
    )

    def _seed_durable_pile(self, db, uid, n=7):
        day = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        for i in range(n):
            db.add_pending_event(
                event_id=f'np-{uid[:6]}-{i}', user_id=uid,
                title=self._PILE_TITLES[i % len(self._PILE_TITLES)],
                start_time=f'{day} 0{i % 9}:30',
                source_email_id=PILE_SRC,
                source_subject=PILE_SUBJECT, source_sender=PILE_SENDER)
        return day

    def test_default_runner_never_emails_the_customer(self, temp_db,
                                                      monkeypatch):
        """The real DigestSender dry_run lane: email_service.send_email must
        never be invoked, digest_history must stay empty, and the only
        outbound mail is the injected founder report."""
        uid = _seed_user(temp_db)
        self._seed_durable_pile(temp_db, uid)

        import email_service
        customer_sends = []
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda *a, **k: customer_sends.append((a, k)) or True)

        monkeypatch.setattr(ad, 'RENDER_PROBE_QUEUE', (('rp-nosend-1', JP),))
        founder_reports = []
        s = ad.process_queued_render_probes(
            db=temp_db,
            send=lambda subj, body: (founder_reports.append((subj, body)) or {'id': 'test-receipt'}))

        assert s['sent'] == 1
        assert customer_sends == [], 'dry-run render must never send mail'
        assert len(founder_reports) == 1
        assert founder_reports[0][0] == f'Render probe: {JP}'
        with temp_db._connection() as conn:
            n_hist = conn.execute(
                'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
                (uid,)).fetchone()[0]
        assert n_hist == 0, 'dry-run render must not write digest_history'

    def test_default_runner_renders_real_durable_rows(self, temp_db,
                                                      monkeypatch):
        """The default runner produces a real render whose bytes are
        non-trivial and whose probe keys the seeded pile."""
        uid = _seed_user(temp_db)
        self._seed_durable_pile(temp_db, uid, n=7)
        import email_service
        monkeypatch.setattr(email_service, 'send_email',
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError('send_email called')))
        probe = ad.gather_render_probe(temp_db, JP)
        assert probe['render_error'] is None
        assert probe['render_bytes'] > 1000
        assert probe['largest_group_n'] == 7
        assert probe['pile'] is not None
        assert probe['pile']['source_subject'] == PILE_SUBJECT
