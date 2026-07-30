"""Guards for the shared post-extraction pipeline (2026-07-30).

The class of bug this file pins: two parser entry points drifting apart.
Production (parse_emails) ran a long post-extraction pipeline — completeness
pass, party/camp/first-session backstops, routing, validators, dedup — that
the replay instruments (september_class_audit, sim_september) never saw,
because they call _parse_batch directly. Result: first_session measured 0%
on the corpus while the marking pass was live and proven in production.

The fix extracted the pipeline VERBATIM into
ClaudeParser.run_post_extraction_pipeline so both production and the audit
call the same function. These tests guard:
  1. parse_emails still routes through the shared method (no re-drift);
  2. the pipeline's date filters honor the as_of_date replay clock
     (without it, a 2025 replay would drop every event as 'past'), and
     stay on the real clock in production where as_of_date is unset;
  3. the first-session pass actually runs inside the shared method.

No network: every test either stubs the AI seams or feeds fixtures too
short/plain to trigger the pipeline's optional AI sub-passes.
"""

import pytest

from claude_parser import ClaudeParser


def _mk_parser(**kw):
    return ClaudeParser(model='test-model', **kw)


def _results(**kw):
    base = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': []}
    base.update(kw)
    return base


# ---------------------------------------------------------------------------
# 1. parse_emails routes through the shared pipeline (re-drift guard)
# ---------------------------------------------------------------------------

def test_parse_emails_calls_the_shared_pipeline(monkeypatch):
    parser = _mk_parser()
    seen = {}

    def _fake_batch(self, emails):
        return {'events': [{'title': 'Picture Day', 'date': '2099-01-01',
                            'source_email_num': 1}]}

    def _spy_pipeline(self, all_results, emails):
        seen['all_results'] = all_results
        seen['emails'] = emails
        return all_results

    monkeypatch.setattr(ClaudeParser, '_parse_batch', _fake_batch)
    monkeypatch.setattr(ClaudeParser, 'run_post_extraction_pipeline',
                        _spy_pipeline)
    monkeypatch.setattr(ClaudeParser, '_generate_conversational_summary',
                        lambda self, ar, em: {'summary': ''})

    emails = [{'id': 'g1', 'subject': 'Picture Day', 'body': 'short',
               'sender': 'office@school.org',
               'date': 'Mon, 1 Sep 2025 09:00:00 -0400'}]
    out = parser.parse_emails(emails)

    assert seen['emails'] is emails
    assert [e['title'] for e in seen['all_results']['events']] == \
        ['Picture Day']
    assert [e['title'] for e in out['events']] == ['Picture Day']


# ---------------------------------------------------------------------------
# 2. Replay clock — as_of_date drives the pipeline's date filters
# ---------------------------------------------------------------------------

def test_pipeline_today_honors_replay_clock():
    parser = _mk_parser()
    assert parser.as_of_date is None
    parser.as_of_date = '2025-09-17'
    assert parser._pipeline_today() == '2025-09-17'
    # sim/audit set it via _email_date_to_iso, which appends a weekday.
    parser.as_of_date = '2025-09-17 (Wednesday)'
    assert parser._pipeline_today() == '2025-09-17'


def test_pipeline_today_unset_is_the_real_clock():
    from time_utils import today_iso
    parser = _mk_parser()
    assert parser._pipeline_today() == today_iso(None)


def test_replay_keeps_in_era_events_production_drops_stale_ones():
    email = {'id': 'g1', 'subject': 'Fall schedule',
             'body': 'short', 'sender': 'office@school.org',
             'date': 'Wed, 17 Sep 2025 09:00:00 -0400'}

    def _ev():
        return {'title': 'Harvest Festival', 'date': '2025-10-01',
                'child': 'Unknown', 'gmail_id': 'g1',
                'source_sender': 'office@school.org'}

    # Replay: anchored to the corpus era, the Oct 1 2025 event is FUTURE.
    replay = _mk_parser()
    replay.as_of_date = '2025-09-17'
    out = replay.run_post_extraction_pipeline(_results(events=[_ev()]), [email])
    assert [e['title'] for e in out['events']] == ['Harvest Festival']

    # Production (no replay clock): the same 2025 event is long past and
    # the past-date filter drops it — the pre-existing live behavior.
    prod = _mk_parser()
    out = prod.run_post_extraction_pipeline(_results(events=[_ev()]), [email])
    assert out['events'] == []


# ---------------------------------------------------------------------------
# 3. First-session marking runs inside the shared method
# ---------------------------------------------------------------------------

def test_pipeline_runs_first_session_marking(monkeypatch):
    monkeypatch.setenv('FIRST_SESSION_MARKING', '1')
    parser = _mk_parser()
    parser.as_of_date = '2025-09-17'
    email = {'id': 'g1',
             'subject': 'Fall gymnastics classes begin next week',
             'body': ('Fall gymnastics classes begin Wednesday, '
                      'October 1st.'),
             'sender': 'NYC Elite Gymnastics <info@nycelitegymnastics.com>',
             'date': 'Wed, 17 Sep 2025 09:00:00 -0400'}
    out = parser.run_post_extraction_pipeline(_results(), [email])
    minted = [e for e in out['events']
              if e.get('_first_session') == 'minted']
    assert len(minted) == 1
    assert minted[0]['title'] == 'First gymnastics class'
    assert minted[0]['date'][:10] == '2025-10-01'


def test_pipeline_first_session_flag_off_is_inert(monkeypatch):
    monkeypatch.delenv('FIRST_SESSION_MARKING', raising=False)
    parser = _mk_parser()
    parser.as_of_date = '2025-09-17'
    email = {'id': 'g1',
             'subject': 'Fall gymnastics classes begin next week',
             'body': ('Fall gymnastics classes begin Wednesday, '
                      'October 1st.'),
             'sender': 'NYC Elite Gymnastics <info@nycelitegymnastics.com>',
             'date': 'Wed, 17 Sep 2025 09:00:00 -0400'}
    out = parser.run_post_extraction_pipeline(_results(), [email])
    assert out['events'] == []
