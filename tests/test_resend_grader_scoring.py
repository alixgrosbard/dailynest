"""Offline tests for the two grading passes of the real-digest grader.

Split out of tests/test_resend_grader.py, which had already reached ~1330
lines covering the delivered corpus, the demand corpus and the screen. The
scoring passes are a distinct subject and the file was getting hard to read.

Nothing here calls Anthropic. Every grade batch is an injected fake, so the
assertions are about the REQUEST WE BUILD and the SCORING WE DERIVE, which are
the two things that can be wrong offline. Model behavior is not testable here
and is not pretended to be: where a rule's correctness depends on the model
reading it, the test asserts the rule is actually in the prompt we send.

All fixtures are SYNTHETIC: no real subjects, no real addresses, no real kids.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import resend_grader as rg  # noqa: E402
import sim_september as sim  # noqa: E402


WINDOW = {'start': '2026-09-01', 'end_exclusive': '2026-09-15'}

# Captured before the autouse fixture below can pin it, so the one test whose
# subject IS the model resolution can restore the real thing.
_REAL_RESOLVE = rg._resolve_grader_models


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def src(eid, subject, body, sender='office@maple.test', date='2026-09-03'):
    return {'id': eid, 'subject': subject, 'sender': sender, 'body': body,
            'date': date}


def demand(emails, window=None):
    return {'source_emails': list(emails),
            'window': dict(window or WINDOW),
            'window_truncated': False}


def block(bid, sent_at, text, source='resend', footer_count=None,
          subject='Your day'):
    return {'digest_history_id': bid, 'sent_at': sent_at, 'subject': subject,
            'text': text, 'source': source, 'footer_count': footer_count}


def delivered(blocks=(), hidden=(), **kw):
    out = {
        'blocks': list(blocks),
        'hidden_items': list(hidden),
        'degraded': False,
        'degraded_digests': [],
        'conservation_issues': [],
        'digests_examined': len(blocks),
        'digests_resend_ok': len(blocks),
        'digests_fallback_used': 0,
        'digests_available': len(blocks),
        'truncated': False,
        'max_digests': None,
        'window': dict(WINDOW, digest_end_exclusive='2026-09-17',
                       lag_days=rg.DIGEST_LAG_DAYS),
    }
    out.update(kw)
    return out


def hidden_event(title, when, kid='Robin', reason='family_noise',
                 hidden_at='2026-09-04 07:00:00'):
    return {'kind': 'event', 'title_or_task': title, 'date_or_deadline': when,
            'kid': kid, 'hidden_reason': reason, 'hidden_at': hidden_at}


class Recorder:
    """A fake grade_batch. Records every create_kwargs it was handed and
    returns canned responses in order (the last one repeats)."""

    def __init__(self, *responses):
        self.responses = list(responses) or [{}]
        self.calls = []

    def __call__(self, create_kwargs, model):
        self.calls.append({'kwargs': create_kwargs, 'model': model})
        idx = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[idx]


def recall_response(*rows):
    return {'emails': list(rows)}


def email_row(index, events=(), tasks=(), findings=()):
    return {'email_index': index, 'ideal_events': list(events),
            'ideal_tasks': list(tasks), 'findings': list(findings)}


def digest_row(index, shown=(), findings=()):
    return {'digest_index': index, 'shown_items': list(shown),
            'findings': list(findings)}


def finding(cls, detail='.'):
    return {'class': cls, 'detail': detail}


@pytest.fixture(autouse=True)
def _no_config_surprises(monkeypatch):
    """Pin the model resolution so these tests never depend on the repo's live
    config.yaml. Individual tests override this where the config IS the
    subject."""
    monkeypatch.setattr(
        rg, '_resolve_grader_models',
        lambda model=None: (model or 'claude-opus-4-7',
                            model or 'claude-opus-4-7', None))


# ---------------------------------------------------------------------------
# The prompt itself
# ---------------------------------------------------------------------------

def test_the_sims_load_bearing_rules_survive_into_both_variants():
    """The class definitions and conventions are carried over verbatim, so the
    two bases stay comparable. Spot-check the phrases that encode a decision
    somebody had to make, not the boilerplate."""
    for prompt in (rg._RESEND_RECALL_SYSTEM, rg._RESEND_PRECISION_SYSTEM):
        assert 'CATCH-ALL LABELS ARE NOT A CHILD' in prompt
        assert 'roster-supported inference is CORRECT, not a guess' in prompt
        assert 'Blank is a legitimate, often correct' in prompt
        assert 'UNPLACEABLE:' in prompt
        assert 'TRUNCATED BODY rule' in prompt
        assert 'WRONG_DATE' in prompt


def test_the_tray_rule_points_at_the_hidden_list_not_at_the_digest_prose():
    p = rg._RESEND_RECALL_SYSTEM
    assert 'HIDDEN ITEMS list' in p
    assert 'never names them' in p
    assert 'Do NOT try to infer what was hidden from the digest text' in p


def test_precision_carries_the_a7_uncertainty_rule_and_names_the_class():
    p = rg._RESEND_PRECISION_SYSTEM
    assert rg.UNVERIFIABLE_CLASS in p
    assert 'Resolve every genuine doubt toward UNVERIFIABLE_PRE_WINDOW' in p
    assert 'never toward OK' in p


def test_the_unverifiable_class_is_not_one_of_the_sims_classes():
    """Deliberate: sim._aggregate only counts classes it knows, so an
    unverifiable item lands in neither the precision numerator nor its
    denominator."""
    assert rg.UNVERIFIABLE_CLASS not in sim.DISCREPANCY_CLASSES


def test_the_lag_instruction_carries_this_windows_real_dates():
    text = rg._lag_block('2026-09-01', '2026-09-15')
    assert '2026-09-01' in text          # window start
    assert '2026-09-15' in text          # window end, exclusive
    assert '2026-09-17' in text          # digest end = end + lag
    assert '2026-09-13' in text          # lag start = end - lag
    assert 'Absence from the EARLIER blocks is NOT evidence of a miss' in text


def test_an_unparseable_email_date_is_treated_as_not_in_the_lag_window():
    """The direction that can only cost us recall, never flatter it."""
    assert rg._lag_tail_flag('', '2026-09-01', '2026-09-15') == 'unknown'
    assert 'treated as NOT in the lag window' in rg._lag_block(
        '2026-09-01', '2026-09-15')


def test_lag_tail_flag_splits_on_the_last_two_days():
    assert rg._lag_tail_flag('2026-09-12', '2026-09-01', '2026-09-15') == 'no'
    assert rg._lag_tail_flag('2026-09-13', '2026-09-01', '2026-09-15') == 'yes'
    assert rg._lag_tail_flag('2026-09-14', '2026-09-01', '2026-09-15') == 'yes'


# ---------------------------------------------------------------------------
# Request construction: caching, corpora, batching
# ---------------------------------------------------------------------------

def test_recall_puts_a_cache_breakpoint_on_the_shared_corpus_block():
    rec = Recorder(recall_response(email_row(1, findings=[finding('OK')])))
    rg.grade_recall(demand([src('m1', 'Picture Day', 'Sept 12.')]),
                    delivered([block(1, '2026-09-04', 'Picture Day Sat')]),
                    grade_batch=rec)
    system = rec.calls[0]['kwargs']['system']
    assert system[-1]['cache_control'] == {'type': 'ephemeral'}
    # Exactly ONE breakpoint: prefix caching covers everything above it.
    assert sum(1 for b in system if 'cache_control' in b) == 1


def test_precision_puts_a_cache_breakpoint_on_the_source_corpus_block():
    rec = Recorder({'digests': [digest_row(1, findings=[finding('OK')])]})
    rg.grade_precision(delivered([block(1, '2026-09-04', 'Picture Day Sat')]),
                       demand([src('m1', 'Picture Day', 'Sept 12.')]),
                       grade_batch=rec)
    system = rec.calls[0]['kwargs']['system']
    assert system[-1]['cache_control'] == {'type': 'ephemeral'}
    assert sum(1 for b in system if 'cache_control' in b) == 1


def test_the_cached_prefix_is_byte_identical_across_batches():
    """If the shared prefix moved between batches, nothing would ever hit the
    cache and the whole mechanism would be silently useless."""
    emails = [src(f'm{i}', f'Subject {i}', f'Body {i}')
              for i in range(sim.GRADE_BATCH_SIZE + 3)]
    rec = Recorder(recall_response())
    rg.grade_recall(demand(emails),
                    delivered([block(1, '2026-09-04', 'Something')]),
                    grade_batch=rec)
    assert len(rec.calls) == 2
    assert rec.calls[0]['kwargs']['system'] == rec.calls[1]['kwargs']['system']
    assert (rec.calls[0]['kwargs']['messages']
            != rec.calls[1]['kwargs']['messages'])


def test_the_recall_prefix_carries_the_whole_delivered_corpus_and_the_tray():
    rec = Recorder(recall_response())
    rg.grade_recall(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'Bake sale Friday'),
                   block(2, '2026-09-05', 'Swim meet Saturday')],
                  hidden=[hidden_event('Karate promo night', '2026-09-09')]),
        grade_batch=rec)
    prefix = rec.calls[0]['kwargs']['system'][-1]['text']
    assert 'Bake sale Friday' in prefix
    assert 'Swim meet Saturday' in prefix
    assert 'Karate promo night' in prefix
    assert '=== HIDDEN ITEMS ===' in prefix


def test_an_unreadable_digest_is_marked_unknown_in_the_corpus_not_dropped():
    text = rg._delivered_corpus_text(
        delivered([block(1, '2026-09-04', '', source='missing')]))
    assert 'COULD NOT BE READ' in text
    assert 'not as empty' in text


def test_recall_batches_at_the_sims_own_constant():
    emails = [src(f'm{i}', 'S', 'B') for i in range(sim.GRADE_BATCH_SIZE * 2)]
    rec = Recorder(recall_response())
    rg.grade_recall(demand(emails), delivered([block(1, '2026-09-04', 'x')]),
                    grade_batch=rec)
    assert len(rec.calls) == 2


def test_the_lag_flag_is_stamped_per_email_so_the_grader_does_no_date_math():
    rec = Recorder(recall_response())
    rg.grade_recall(
        demand([src('m1', 'Early', 'B', date='2026-09-02'),
                src('m2', 'Late', 'B', date='2026-09-14')]),
        delivered([block(1, '2026-09-04', 'x')]), grade_batch=rec)
    body = rec.calls[0]['kwargs']['messages'][0]['content']
    assert 'Arrived in the trailing lag window: no' in body
    assert 'Arrived in the trailing lag window: yes' in body


def test_a_long_body_is_middle_truncated_and_labelled_as_such():
    long_body = 'A' * (rg.GRADE_BODY_CHARS + 5000) + 'ZZTAILZZ'
    rec = Recorder(recall_response())
    rg.grade_recall(demand([src('m1', 'S', long_body)]),
                    delivered([block(1, '2026-09-04', 'x')]), grade_batch=rec)
    body = rec.calls[0]['kwargs']['messages'][0]['content']
    assert 'TRUNCATED' in body
    assert 'ZZTAILZZ' in body    # the tail survives, as the marker promises


def test_the_roster_block_accepts_children_dicts_and_renders_the_sims_way():
    rec = Recorder(recall_response())
    rg.grade_recall(demand([src('m1', 'S', 'B')]),
                    delivered([block(1, '2026-09-04', 'x')]),
                    grade_batch=rec,
                    roster=[{'name': 'Robin', 'school': 'Maple', 'grade': 3}])
    ctx = rec.calls[0]['kwargs']['system'][1]['text']
    assert 'Robin' in ctx and 'Maple' in ctx
    assert 'HOUSEHOLD ROSTER' in ctx


def test_precision_holds_source_bodies_to_the_shorter_support_budget():
    long_body = 'B' * (rg.PRECISION_SOURCE_BODY_CHARS * 3)
    rec = Recorder({'digests': [digest_row(1, findings=[finding('OK')])]})
    rg.grade_precision(delivered([block(1, '2026-09-04', 'Bake sale')]),
                       demand([src('m1', 'S', long_body)]), grade_batch=rec)
    prefix = rec.calls[0]['kwargs']['system'][-1]['text']
    assert len(prefix) < rg.PRECISION_SOURCE_BODY_CHARS * 2


def test_the_precision_corpus_has_a_total_budget_and_says_what_it_cut():
    """One request carries the whole corpus; past the context window the call
    errors rather than degrades. The cut must be visible, and it must push
    items toward UNVERIFIABLE, never toward EXTRA_ITEM."""
    emails = [src(f'm{i}', 'S', 'B' * 3000) for i in range(80)]
    text, included, omitted = rg._source_corpus_text(
        emails, total_cap=20000)
    assert omitted > 0
    assert included + omitted == 80
    assert len(text) < 25000
    assert 'did not fit in this corpus' in text
    assert 'UNVERIFIABLE_PRE_WINDOW, never in EXTRA_ITEM' not in text
    assert 'UNVERIFIABLE_PRE_WINDOW' in text


def test_nothing_is_omitted_when_the_corpus_fits():
    text, included, omitted = rg._source_corpus_text(
        [src('m1', 'S', 'B'), src('m2', 'S', 'B')])
    assert (included, omitted) == (2, 0)
    assert 'did not fit' not in text


def test_a_size_cut_in_the_precision_corpus_reaches_the_caveats(monkeypatch):
    monkeypatch.setattr(rg, 'PRECISION_CORPUS_CHARS', 2000)
    rec = Recorder(
        recall_response(),
        {'digests': [digest_row(1, findings=[finding('OK')])]},
    )
    out = rg.grade_resend_window(
        demand([src(f'm{i}', 'S', 'B' * 1500) for i in range(10)]),
        delivered([block(1, '2026-09-04', 'Bake sale')]), grade_batch=rec)
    assert out['precision']['source_emails_omitted_for_size'] > 0
    assert any('did not fit in the precision corpus' in c
               for c in out['caveats'])


def test_precision_skips_a_digest_it_could_not_read_and_counts_it():
    rec = Recorder({'digests': [digest_row(1, findings=[finding('OK')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', '', source='missing'),
                   block(2, '2026-09-05', 'Bake sale')]),
        demand([src('m1', 'S', 'B')]), grade_batch=rec)
    assert out['blocks_unreadable'] == 1
    assert out['blocks_graded'] == 1


# ---------------------------------------------------------------------------
# RECALL scoring
# ---------------------------------------------------------------------------

def test_an_item_present_in_the_delivered_corpus_scores_as_a_hit():
    rec = Recorder(recall_response(email_row(
        1,
        events=[{'title': 'Picture Day', 'date': '2026-09-12', 'kid': 'Robin'}],
        findings=[finding('OK', 'in the Sept 4 digest')])))
    out = rg.grade_recall(
        demand([src('m1', 'Picture Day', 'Sept 12.')]),
        delivered([block(1, '2026-09-04', 'Picture Day Sept 12 for Robin')]),
        grade_batch=rec)
    s = out['summary']
    assert s['should_have_ideal_items'] == 1
    assert s['window_hits'] == 1
    assert s['hit_rate_v2'] == 1.0
    assert out['grading_status'] == 'ok'


def test_a_hidden_item_is_trayed_at_half_credit_never_a_miss():
    rec = Recorder(recall_response(email_row(
        1,
        events=[{'title': 'Karate promo night', 'date': '2026-09-09',
                 'kid': 'Robin'}],
        findings=[finding('DEMOTED_TO_TRAY', 'matches a HIDDEN ITEMS row')])))
    out = rg.grade_recall(
        demand([src('m1', 'Karate', 'Promo night Sept 9.')]),
        delivered([block(1, '2026-09-04', 'Nothing else today')],
                  hidden=[hidden_event('Karate promo night', '2026-09-09')]),
        grade_batch=rec)
    s = out['summary']
    assert s['window_trayed'] == 1
    assert s['window_hits'] == 0
    assert s['hit_rate_v2'] == sim.TRAY_HIT_WEIGHT
    assert s['by_class']['MISSED_EVENT'] == 0


def test_an_item_in_neither_the_corpus_nor_the_tray_is_a_miss():
    rec = Recorder(recall_response(email_row(
        1,
        events=[{'title': 'Bake sale', 'date': '2026-09-10', 'kid': ''}],
        findings=[finding('MISSED_EVENT', 'nowhere in the corpus or tray')])))
    out = rg.grade_recall(
        demand([src('m1', 'Bake sale', 'Sept 10.')]),
        delivered([block(1, '2026-09-04', 'Nothing else today')]),
        grade_batch=rec)
    s = out['summary']
    assert s['should_have_ideal_items'] == 1
    assert s['hit_rate_v2'] == 0.0
    assert s['by_class']['MISSED_EVENT'] == 1


def test_a_late_window_email_gets_the_trailing_blocks_and_the_lag_rule():
    """Model behavior is not testable offline. What IS testable, and what the
    phantom-miss failure actually needs, is that the trailing digest blocks are
    in the corpus we send and the lag instruction is in the prompt."""
    rec = Recorder(recall_response())
    rg.grade_recall(
        demand([src('m1', 'Late notice', 'Field trip Sept 16.',
                    date='2026-09-14')]),
        # A digest sent AFTER the source window closes, which is exactly what
        # build_delivered_corpus's widened read is for.
        delivered([block(1, '2026-09-13', 'Nothing yet'),
                   block(2, '2026-09-16', 'Field trip Wednesday')]),
        grade_batch=rec)
    system = rec.calls[0]['kwargs']['system']
    assert 'Field trip Wednesday' in system[-1]['text']
    assert 'TRAILING-LAG RULE' in system[1]['text']
    assert 'Arrived in the trailing lag window: yes' in \
        rec.calls[0]['kwargs']['messages'][0]['content']


def test_recall_never_publishes_a_precision_number_it_did_not_measure():
    rec = Recorder(recall_response(email_row(
        1, events=[{'title': 'X', 'date': '2026-09-10', 'kid': ''}],
        findings=[finding('OK')])))
    out = rg.grade_recall(demand([src('m1', 'S', 'B')]),
                          delivered([block(1, '2026-09-04', 'X')]),
                          grade_batch=rec)
    assert out['summary']['precision'] is None
    assert 'not measured' in out['summary']['precision_note']


def test_a_correctly_empty_email_does_not_inflate_recall():
    rec = Recorder(recall_response(
        email_row(1, findings=[finding('OK', 'correctly empty')]),
        ))
    out = rg.grade_recall(demand([src('m1', 'Shipping notice', 'Your order')]),
                          delivered([block(1, '2026-09-04', 'x')]),
                          grade_batch=rec)
    assert out['summary']['true_negatives'] == 1
    assert out['summary']['should_have_ideal_items'] == 0
    assert out['summary']['hit_rate_v2'] is None


# ---------------------------------------------------------------------------
# PRECISION scoring
# ---------------------------------------------------------------------------

def test_an_unsupported_shown_item_is_an_extra_item():
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Gala fundraiser', 'date': '2026-09-08', 'kid': '',
                'kind': 'event'}],
        findings=[finding('EXTRA_ITEM', 'adult-only, no source email')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Gala fundraiser Sept 8')]),
        demand([src('m1', 'Picture Day', 'Sept 12.')]), grade_batch=rec)
    s = out['summary']
    assert s['extra_items'] == 1
    assert s['surfaced_items'] == 1
    assert s['precision'] == 0.0
    assert out['unverifiable_pre_window'] == 0


def test_an_unverifiable_item_is_neither_a_pass_nor_a_failure():
    """A-7: doubt resolves toward UNVERIFIABLE, and UNVERIFIABLE is excluded
    from BOTH sides of precision rather than quietly credited or charged."""
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Camp continues', 'date': '2026-09-08', 'kid': 'Robin',
                'kind': 'event'},
               {'title': 'Picture Day', 'date': '2026-09-12', 'kid': 'Robin',
                'kind': 'event'}],
        findings=[finding(rg.UNVERIFIABLE_CLASS, 'likely announced in June'),
                  finding('OK', 'matches the Maple email')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Camp continues. Picture Day.')]),
        demand([src('m1', 'Picture Day', 'Sept 12.')]), grade_batch=rec)
    s = out['summary']
    assert out['unverifiable_pre_window'] == 1
    assert s['extra_items'] == 0            # never charged as a failure
    assert s['surfaced_items'] == 1         # never counted as a pass either
    assert s['precision'] == 1.0
    assert out['unverifiable_examples'][0]['detail'] == 'likely announced in June'


def test_precision_never_publishes_a_recall_number_it_did_not_measure():
    rec = Recorder({'digests': [digest_row(
        1, shown=[{'title': 'X', 'date': '', 'kid': '', 'kind': 'event'}],
        findings=[finding('OK')])]})
    out = rg.grade_precision(delivered([block(1, '2026-09-04', 'X')]),
                             demand([src('m1', 'S', 'B')]), grade_batch=rec)
    for m in ('hit_rate_v2', 'tray_rate', 'hit_rate'):
        assert out['summary'][m] is None
    assert 'not measured' in out['summary']['recall_note']


def test_a_wrong_date_on_a_shown_item_docks_precision():
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Picture Day', 'date': '2026-09-19', 'kid': 'Robin',
                'kind': 'event'}],
        findings=[finding('WRONG_DATE', 'source says the 12th')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Picture Day Sept 19')]),
        demand([src('m1', 'Picture Day', 'Sept 12.')]), grade_batch=rec)
    assert out['summary']['precision'] == 0.0
    assert out['summary']['by_class']['WRONG_DATE'] == 1


# ---------------------------------------------------------------------------
# Grader independence, retry, failure
# ---------------------------------------------------------------------------

def test_a_batch_that_fails_once_is_retried_on_the_same_family():
    calls = []

    def flaky(create_kwargs, model):
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError('rate limited')
        return recall_response(email_row(1, findings=[finding('OK')]))

    out = rg.grade_recall(demand([src('m1', 'S', 'B')]),
                          delivered([block(1, '2026-09-04', 'x')]),
                          grade_batch=flaky)
    assert calls == ['claude-opus-4-7', 'claude-opus-4-7']
    assert out['grading_status'] == 'ok'
    assert out['grader']['grader_fallback_used'] is True


def test_a_fallback_model_equal_to_the_parser_model_is_refused(monkeypatch):
    """Mirrors run_september_sim: configuring the parser as the grader's
    fallback silently violates A1 independence, so it is refused AND the run is
    failed loud rather than quietly producing a compromised number."""
    monkeypatch.setattr(rg, '_resolve_grader_models',
                        _REAL_RESOLVE)   # undo the autouse pin
    monkeypatch.setattr(
        'main.load_config',
        lambda: {'claude': {'model': 'claude-sonnet-4-6',
                            'sim_grader_model': 'claude-opus-4-7',
                            'grader_fallback_model': 'claude-sonnet-4-6'}})
    grader, retry, rejected = rg._resolve_grader_models()
    assert rejected == 'claude-sonnet-4-6'
    assert retry == 'claude-opus-4-7'
    assert retry != 'claude-sonnet-4-6'

    rec = Recorder(recall_response(email_row(
        1, events=[{'title': 'X', 'date': '2026-09-10', 'kid': ''}],
        findings=[finding('OK')])))
    out = rg.grade_recall(demand([src('m1', 'S', 'B')]),
                          delivered([block(1, '2026-09-04', 'x')]),
                          grade_batch=rec)
    assert out['grading_status'] == 'failed'
    assert out['grader']['grader_fallback_rejected'] == 'claude-sonnet-4-6'
    assert out['summary']['hit_rate_v2'] is None


def test_a_batch_that_fails_twice_blanks_the_metrics_and_says_unmeasured():
    def dead(create_kwargs, model):
        raise RuntimeError('grader down')

    out = rg.grade_recall(demand([src('m1', 'S', 'B')]),
                          delivered([block(1, '2026-09-04', 'x')]),
                          grade_batch=dead)
    assert out['grading_status'] == 'failed'
    assert out['batches_failed'] == 1
    assert out['emails_graded'] == 0
    for m in ('hit_rate_v2', 'precision', 'tray_rate'):
        assert out['summary'][m] is None
    assert out['grader']['grader_error'].startswith('RuntimeError')


def test_a_failed_batch_is_skipped_not_synthesized_as_a_clean_grade():
    """The failure mode this guards: an empty grade reads as all-clean and
    would make a dead grader look like a perfect inbox."""
    calls = []

    def half_dead(create_kwargs, model):
        calls.append(model)
        if len(calls) <= 2:          # first batch: primary + retry both die
            raise RuntimeError('down')
        return recall_response(*[
            email_row(i, events=[{'title': f'E{i}', 'date': '2026-09-10',
                                  'kid': ''}],
                      findings=[finding('OK')])
            for i in range(1, 4)])

    emails = [src(f'm{i}', 'S', 'B') for i in range(sim.GRADE_BATCH_SIZE + 3)]
    out = rg.grade_recall(demand(emails),
                          delivered([block(1, '2026-09-04', 'x')]),
                          grade_batch=half_dead)
    # The 10 emails of the dead batch contributed NOTHING, in either direction.
    assert out['emails_graded'] == 3
    assert out['batches_failed'] == 1
    assert out['grading_status'] == 'failed'
    assert out['summary']['hit_rate_v2'] is None
    # The forensic counts survive, so somebody can see what did grade.
    assert out['summary']['by_class']['OK'] == 3


def test_precision_failure_also_blanks_and_flags():
    def dead(create_kwargs, model):
        raise RuntimeError('grader down')

    out = rg.grade_precision(delivered([block(1, '2026-09-04', 'x')]),
                             demand([src('m1', 'S', 'B')]), grade_batch=dead)
    assert out['grading_status'] == 'failed'
    assert out['summary']['precision'] is None


# ---------------------------------------------------------------------------
# The whole window
# ---------------------------------------------------------------------------

def _window_grade(**kw):
    rec = Recorder(
        recall_response(email_row(
            1, events=[{'title': 'Picture Day', 'date': '2026-09-12',
                        'kid': 'Robin'}],
            findings=[finding('OK')])),
        {'digests': [digest_row(
            1,
            shown=[{'title': 'Picture Day', 'date': '2026-09-12',
                    'kid': 'Robin', 'kind': 'event'}],
            findings=[finding('OK')])]},
    )
    kw.setdefault('grade_batch', rec)
    out = rg.grade_resend_window(
        kw.pop('demand_corpus', demand([src('m1', 'Picture Day', 'Sept 12.')])),
        kw.pop('delivered_corpus',
               delivered([block(1, '2026-09-04', 'Picture Day Sept 12')])),
        **kw)
    return out, rec


def test_the_window_grade_reports_both_numbers_and_names_them():
    out, _ = _window_grade()
    assert out['basis'] == 'delivered_digest_vs_real_mail'
    assert out['grading_status'] == 'ok'
    assert out['headline']['recall_hit_rate_v2'] == 1.0
    assert out['headline']['precision'] == 1.0
    assert out['headline']['should_have_ideal_items'] == 1
    assert out['headline']['unverifiable_pre_window'] == 0


def test_the_screen_narrows_recall_and_its_failures_ride_along():
    plausible = [src('m1', 'Picture Day', 'Sept 12.')]
    screened_out = [src('m9', '50% off', 'Sale', sender='promo@shop.test')]
    failures = [{'batch': 0, 'ids': ['m4'], 'error': 'boom'}]
    out, rec = _window_grade(
        demand_corpus=demand(plausible + screened_out),
        screen_result=(plausible, screened_out, failures))
    assert out['screen']['applied'] is True
    assert out['screen']['graded'] == 1
    assert out['screen']['screened_out'] == 1
    assert out['screen']['screen_failures'] == failures
    body = rec.calls[0]['kwargs']['messages'][0]['content']
    assert '50% off' not in body
    assert any('did not actually rule on them' in c for c in out['caveats'])


def test_conservation_and_degraded_pass_through_untouched():
    issues = [{'digest_history_id': 1, 'sent_at': '2026-09-04',
               'footer_says': 3, 'db_shows': 1, 'detail': 'mismatch'}]
    dc = delivered([block(1, '2026-09-04', 'Picture Day Sept 12')],
                   degraded=True,
                   degraded_digests=[{'digest_history_id': 2}],
                   conservation_issues=issues)
    out, _ = _window_grade(delivered_corpus=dc)
    assert out['conservation_issues'] == issues
    assert out['degraded'] is True
    assert any('could not be read' in c for c in out['caveats'])


def test_the_leakage_audit_rides_under_its_own_key_never_summed():
    audit = {'audit_kind': 'screen_leakage', 'ran': True,
             'estimated_dropped_emails_with_items': 4}
    out, _ = _window_grade(leakage_audit=audit)
    assert out['screen_leakage_audit'] == audit
    assert out['screen_leakage_audit']['audit_kind'] == 'screen_leakage'
    assert any('hole in this instrument' in c for c in out['caveats'])


def test_one_failed_pass_fails_the_whole_window():
    def dead(create_kwargs, model):
        raise RuntimeError('down')

    out = rg.grade_resend_window(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'x')]), grade_batch=dead)
    assert out['grading_status'] == 'failed'
    assert out['headline']['recall_hit_rate_v2'] is None
    assert out['headline']['precision'] is None
    assert any('UNMEASURED' in c for c in out['caveats'])


# ---------------------------------------------------------------------------
# The roster reaches BOTH passes
# ---------------------------------------------------------------------------

def test_precision_gets_the_roster_too_or_every_inference_reads_as_wrong_kid():
    """The shared rules tell the grader that roster-supported attribution is
    correct inference, not a guess. Without the roster in front of it the
    precision pass has nothing to check an inference against, so a correctly
    inferred kid on a shown item reads as a child the source never named."""
    rec = Recorder({'digests': [digest_row(1, findings=[finding('OK')])]})
    rg.grade_precision(delivered([block(1, '2026-09-04', 'Picture Day')]),
                       demand([src('m1', 'Picture Day', 'Sept 12.')]),
                       grade_batch=rec,
                       roster=[{'name': 'Robin', 'school': 'Maple',
                                'grade': 3}])
    ctx = rec.calls[0]['kwargs']['system'][1]['text']
    assert 'HOUSEHOLD ROSTER' in ctx
    assert 'Robin' in ctx and 'Maple' in ctx


def test_a_roster_supported_attribution_on_a_shown_item_scores_ok():
    """The grader's own verdict, once it can see the roster: an item attributed
    to the single roster child who attends that school is OK, and OK is a
    precision PASS, not a WRONG_KID."""
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Maple Picture Day', 'date': '2026-09-12',
                'kid': 'Robin', 'kind': 'event'}],
        findings=[finding('OK', 'roster: Robin is the only Maple child')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Maple Picture Day Sept 12')]),
        demand([src('m1', 'Picture Day', 'Sept 12.')]), grade_batch=rec,
        roster=[{'name': 'Robin', 'school': 'Maple', 'grade': 3}])
    assert out['summary']['by_class']['WRONG_KID'] == 0
    assert out['summary']['precision'] == 1.0


def test_the_window_grade_hands_the_same_roster_to_both_passes():
    roster = [{'name': 'Robin', 'school': 'Maple', 'grade': 3}]
    out, rec = _window_grade(roster=roster)
    assert out['grading_status'] == 'ok'
    # call 0 is the recall batch, call 1 the precision batch.
    recall_ctx = rec.calls[0]['kwargs']['system'][1]['text']
    precision_ctx = rec.calls[1]['kwargs']['system'][1]['text']
    assert 'HOUSEHOLD ROSTER' in recall_ctx
    assert 'HOUSEHOLD ROSTER' in precision_ctx
    assert rg._roster_block(roster) in recall_ctx
    assert rg._roster_block(roster) in precision_ctx


# ---------------------------------------------------------------------------
# Precision only grades where the evidence can exist
# ---------------------------------------------------------------------------

def test_a_trailing_lag_digest_is_read_for_recall_but_not_graded_for_precision():
    """The delivered corpus runs two days past the source window on purpose,
    because recall needs those blocks. Precision cannot use them: they are
    built partly from mail dated after the source window, which the corpus
    deliberately excludes."""
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'In window', 'date': '2026-09-12', 'kid': '',
                'kind': 'event'}],
        findings=[finding('OK')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-10', 'In window'),
                   block(9, '2026-09-15', 'Sent on the window end'),
                   block(10, '2026-09-16', 'Trailing lag digest')]),
        demand([src('m1', 'S', 'B')]), grade_batch=rec)

    assert out['blocks_submitted'] == 3
    assert out['blocks_out_of_scope_trailing_lag'] == 2
    assert out['blocks_graded'] == 1
    assert [gb['digest_history_id'] for gb in out['graded_blocks']] == [1]
    # And the trailing text never even reached the request.
    body = rec.calls[0]['kwargs']['messages'][0]['content']
    assert 'Trailing lag digest' not in body
    assert 'Sent on the window end' not in body


def test_a_trailing_lag_digests_findings_never_reach_the_headline():
    """The failure this closes: a whole extra batch of blocks graded against a
    corpus that provably cannot support them, every one of their unsupported
    items landing in precision's denominator."""
    rec = Recorder(
        recall_response(email_row(1, findings=[finding('OK', 'empty')])),
        {'digests': [digest_row(
            1,
            shown=[{'title': 'Real', 'date': '2026-09-10', 'kid': '',
                    'kind': 'event'}],
            findings=[finding('OK')]),
            digest_row(
            2,
            shown=[{'title': 'Phantom', 'date': '2026-09-18', 'kid': '',
                    'kind': 'event'}],
            findings=[finding('EXTRA_ITEM', 'no source')])]},
    )
    out = rg.grade_resend_window(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-10', 'Real'),
                   block(2, '2026-09-16', 'Phantom')]),
        grade_batch=rec)
    assert out['precision']['blocks_graded'] == 1
    assert out['headline']['extra_items'] == 0
    assert out['headline']['precision'] == 1.0
    assert any('not graded for PRECISION' in c for c in out['caveats'])


def test_the_leading_edge_is_a_named_residual_limitation_not_a_silent_one():
    """The window's first-day digest draws partly on mail predating the corpus.
    It is graded anyway (a same-day evening send is largely gradeable), so the
    limitation is stated rather than hidden."""
    rec = Recorder(
        recall_response(),
        {'digests': [digest_row(1, findings=[finding('OK')])]},
    )
    out = rg.grade_resend_window(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-01 19:00:00', 'First evening')]),
        grade_batch=rec)
    assert out['precision']['blocks_on_leading_edge'] == 1
    assert out['precision']['blocks_graded'] == 1
    assert any("window's first day" in c for c in out['caveats'])


def test_the_precision_prompt_states_the_source_window():
    text = rg._precision_window_block('2026-09-01', '2026-09-15')
    assert '2026-09-01' in text and '2026-09-15' in text
    assert rg.UNVERIFIABLE_CLASS in text
    assert 'PREDATES this window' in text


# ---------------------------------------------------------------------------
# A-7 with a mechanism: EXTRA_ITEM downgraded on incomplete evidence
# ---------------------------------------------------------------------------

def _extra_item_precision(**kw):
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Unsourced thing', 'date': '2026-09-08', 'kid': '',
                'kind': 'event'}],
        findings=[finding('EXTRA_ITEM', 'no source email')])]})
    return rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Unsourced thing')]),
        demand([src('m1', 'S', 'B')]), grade_batch=rec, **kw), rec


def test_an_extra_item_is_downgraded_when_the_corpus_was_truncated(monkeypatch):
    """"No source email backs this" is only meaningful when the grader was
    shown the source emails. The budget cut means it was not, so the finding
    cannot be charged to the product."""
    monkeypatch.setattr(rg, 'PRECISION_CORPUS_CHARS', 200)
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'Unsourced thing', 'date': '2026-09-08', 'kid': '',
                'kind': 'event'}],
        findings=[finding('EXTRA_ITEM', 'no source email')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Unsourced thing')]),
        demand([src('m1', 'S', 'B' * 500), src('m2', 'S', 'B' * 500)]),
        grade_batch=rec)

    assert out['source_emails_omitted_for_size'] > 0
    assert out['extra_items_downgraded'] == 1
    assert out['summary']['extra_items'] == 0
    assert out['unverifiable_pre_window'] == 1
    assert out['graded_blocks'][0]['findings'][0]['class'] == \
        rg.UNVERIFIABLE_CLASS
    assert out['graded_blocks'][0]['findings'][0]['detail'].startswith(
        'DOWNGRADED (incomplete evidence):')


def test_an_extra_item_is_downgraded_when_the_screen_dropped_source_mail():
    out, _ = _extra_item_precision(screened_out_count=3)
    assert out['extra_items_downgraded'] == 1
    assert out['summary']['extra_items'] == 0
    assert out['unverifiable_pre_window'] == 1
    assert 'removed by the screen' in \
        out['graded_blocks'][0]['findings'][0]['detail']


def test_an_extra_item_survives_when_the_evidence_was_complete():
    """The downgrade is one-directional and conditional. With nothing omitted
    and nothing screened out, an EXTRA_ITEM is a real finding and still docks
    precision."""
    out, _ = _extra_item_precision(screened_out_count=0)
    assert out['source_emails_omitted_for_size'] == 0
    assert out['extra_items_downgraded'] == 0
    assert out['summary']['extra_items'] == 1
    assert out['unverifiable_pre_window'] == 0
    assert out['summary']['precision'] == 0.0


def test_the_downgrade_is_mechanical_not_a_prompt_instruction():
    """The direction was prompt-only before, and a prompt cannot see how much
    of the corpus we cut."""
    blocks = [{'digest_history_id': 1, 'sent_at': '2026-09-04',
               'findings': [finding('EXTRA_ITEM', 'x'), finding('OK'),
                            finding('WRONG_DATE')]}]
    n = rg._downgrade_unsupportable_extras(blocks, corpus_omitted=2,
                                           screened_out_count=0)
    assert n == 1
    assert [f['class'] for f in blocks[0]['findings']] == [
        rg.UNVERIFIABLE_CLASS, 'OK', 'WRONG_DATE']


def test_the_window_grade_passes_the_screened_out_count_into_precision():
    plausible = [src('m1', 'Picture Day', 'Sept 12.')]
    screened_out = [src('m9', '50% off', 'Sale', sender='promo@shop.test')]
    rec = Recorder(
        recall_response(email_row(1, findings=[finding('OK', 'empty')])),
        {'digests': [digest_row(
            1,
            shown=[{'title': 'Mystery item', 'date': '2026-09-08', 'kid': '',
                    'kind': 'event'}],
            findings=[finding('EXTRA_ITEM', 'no source email')])]},
    )
    out = rg.grade_resend_window(
        demand(plausible + screened_out),
        delivered([block(1, '2026-09-04', 'Mystery item')]),
        screen_result=(plausible, screened_out, []), grade_batch=rec)
    assert out['precision']['extra_items_downgraded'] == 1
    assert out['headline']['extra_items'] == 0
    assert out['headline']['unverifiable_pre_window'] == 1
    assert any('reclassified as unverifiable' in c for c in out['caveats'])


# ---------------------------------------------------------------------------
# The precision summary cannot be mistaken for a recall row
# ---------------------------------------------------------------------------

def test_the_precision_summary_blanks_every_recall_named_field():
    """It reuses sim._aggregate, so it comes back carrying recall's field NAMES
    with shown-item meanings, and UNVERIFIABLE_PRE_WINDOW is not in the sim's
    outcome map, so an unverifiable item's slot scores 'miss' in that leftover
    math. weekly_number.pool sums exactly these names."""
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'A', 'date': '2026-09-08', 'kid': '',
                'kind': 'event'},
               {'title': 'B', 'date': '2026-09-09', 'kid': '',
                'kind': 'event'}],
        findings=[finding(rg.UNVERIFIABLE_CLASS, 'cannot trace'),
                  finding('OK')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'A and B')]),
        demand([src('m1', 'S', 'B')]), grade_batch=rec)
    s = out['summary']
    for field in rg._RECALL_ONLY_FIELDS:
        assert s[field] is None, field
    assert s['pass'] == 'precision'
    # The precision side still means what it says.
    assert s['precision'] == 1.0
    assert s['surfaced_items'] == 1
    assert s['item_hits'] == 1


def test_a_precision_summary_pooled_by_mistake_contributes_no_recall():
    """The wiring mistake this defends against: pool() sums row-level counts by
    name. With them blanked, a precision row leaks zero into pooled recall
    instead of leaking noise."""
    import weekly_number as wn

    rec = Recorder({'digests': [digest_row(
        1,
        shown=[{'title': 'A', 'date': '2026-09-08', 'kid': '',
                'kind': 'event'}],
        findings=[finding(rg.UNVERIFIABLE_CLASS, 'cannot trace')])]})
    p = rg.grade_precision(delivered([block(1, '2026-09-04', 'A')]),
                           demand([src('m1', 'S', 'B')]), grade_batch=rec)
    row = dict(p['summary'], status='ok')
    pooled = wn.pool([row])
    assert pooled['should_have_ideal_items'] == 0
    assert pooled['window_hits'] == 0
    assert pooled['recall'] is None


# ---------------------------------------------------------------------------
# The headline's precision numerator
# ---------------------------------------------------------------------------

def test_the_headline_item_hits_comes_from_precision_never_from_recall():
    """pool() recomputes pooled precision as item_hits / surfaced_items. The
    recall pass forbids EXTRA_ITEM by design, so its own item_hits over its
    surfaced_items is 1.0 by construction; sourcing the headline from there
    publishes a perfect precision nobody measured."""
    rec = Recorder(
        # Recall: three clean hits, so recall's item_hits is 3.
        recall_response(email_row(
            1,
            events=[{'title': 'E1', 'date': '2026-09-10', 'kid': ''},
                    {'title': 'E2', 'date': '2026-09-11', 'kid': ''},
                    {'title': 'E3', 'date': '2026-09-12', 'kid': ''}],
            findings=[finding('OK'), finding('OK'), finding('OK')])),
        # Precision: one hit and one extra, so precision's item_hits is 1.
        {'digests': [digest_row(
            1,
            shown=[{'title': 'E1', 'date': '2026-09-10', 'kid': '',
                    'kind': 'event'},
                   {'title': 'Phantom', 'date': '2026-09-13', 'kid': '',
                    'kind': 'event'}],
            findings=[finding('OK'), finding('EXTRA_ITEM', 'no source')])]},
    )
    out = rg.grade_resend_window(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'E1 E2 E3')]), grade_batch=rec)

    assert out['recall']['summary']['item_hits'] == 3
    assert out['precision']['summary']['item_hits'] == 1
    assert out['headline']['item_hits'] == 1
    assert out['headline']['surfaced_items'] == 2
    # And the identity pool() would recompute holds on the headline alone.
    assert round(out['headline']['item_hits']
                 / out['headline']['surfaced_items'], 4) == \
        out['headline']['precision']


# ---------------------------------------------------------------------------
# The read-only guarantee is computed, not asserted
# ---------------------------------------------------------------------------

def _demand_with_state(before, path='/tmp/not-read.db'):
    d = demand([src('m1', 'S', 'B')])
    d['safety'] = {'shadow_db_path': '/tmp/shadow.db', 'real_db_path': path,
                   'state_digest_before': before}
    return d


def test_the_window_grade_computes_state_untouched_itself(monkeypatch):
    before = {'pending_events': (3, 9), 'action_items': (1, 4)}
    monkeypatch.setattr(sim, '_state_tables_digest', lambda p: dict(before))
    out, _ = _window_grade(demand_corpus=_demand_with_state(before))
    assert out['safety']['state_untouched'] is True


def test_a_write_to_the_real_db_is_caught_not_reported_clean(monkeypatch):
    before = {'pending_events': (3, 9), 'action_items': (1, 4)}
    monkeypatch.setattr(sim, '_state_tables_digest',
                        lambda p: {'pending_events': (4, 10),
                                   'action_items': (1, 4)})
    out, _ = _window_grade(demand_corpus=_demand_with_state(before))
    assert out['safety']['state_untouched'] is False
    assert 'pending_events' in out['safety']['state_diff']


def test_state_untouched_is_an_honest_none_when_it_cannot_be_computed():
    """Never a missing key: a caller checking `is False` reads a missing key as
    a pass, which would assert the read-only guarantee while never checking
    it."""
    out, _ = _window_grade()      # a demand corpus with no before-digest
    assert 'safety' in out
    assert out['safety']['state_untouched'] is None
    assert 'UNVERIFIED' in out['safety']['reason']


def test_state_untouched_is_none_when_the_after_read_fails(monkeypatch):
    before = {'pending_events': (3, 9)}
    monkeypatch.setattr(sim, '_state_tables_digest', lambda p: {})
    out, _ = _window_grade(demand_corpus=_demand_with_state(before))
    assert out['safety']['state_untouched'] is None
    assert 'could not read' in out['safety']['reason']


# ---------------------------------------------------------------------------
# Cheap honesty counters
# ---------------------------------------------------------------------------

def test_an_email_the_grader_skipped_in_a_good_batch_is_counted():
    """The batch succeeded, so nothing is 'failed', but the grader answered for
    only one of two emails. The second contributed nothing in either direction
    and was, until now, indistinguishable from an email read and found empty."""
    rec = Recorder(recall_response(email_row(
        1, events=[{'title': 'E', 'date': '2026-09-10', 'kid': ''}],
        findings=[finding('OK')])))
    out = rg.grade_recall(
        demand([src('m1', 'S', 'B'), src('m2', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'E')]), grade_batch=rec)
    assert out['grading_status'] == 'ok'
    assert out['emails_graded'] == 2
    assert out['emails_missing_grader_row'] == 1
    assert out['summary']['emails_missing_grader_row'] == 1


def test_nothing_is_counted_missing_when_the_grader_answered_in_full():
    rec = Recorder(recall_response(
        email_row(1, findings=[finding('OK', 'correctly empty')]),
        email_row(2, findings=[finding('OK', 'correctly empty')])))
    out = rg.grade_recall(
        demand([src('m1', 'S', 'B'), src('m2', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'x')]), grade_batch=rec)
    assert out['emails_missing_grader_row'] == 0


def _shown(title, date='2026-09-08', kid='Robin', kind='event'):
    return {'title': title, 'date': date, 'kid': kid, 'kind': kind}


def test_a_digest_the_grader_skipped_in_a_good_batch_is_counted():
    """Precision's mirror of the recall counter above. The batch succeeded and
    the grader answered for one of two digests; the second entered graded_blocks
    with no shown items and no findings, so whatever it actually showed her
    never reached the precision denominator, indistinguishable until now from a
    digest read and found empty."""
    rec = Recorder({'digests': [digest_row(
        1, shown=[_shown('Picture Day')], findings=[finding('OK')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Picture Day Sept 8'),
                   block(2, '2026-09-05', 'Bake sale Sept 9')]),
        demand([src('m1', 'Picture Day', 'Sept 8.')]), grade_batch=rec)
    assert out['grading_status'] == 'ok'
    assert out['blocks_graded'] == 2
    assert out['blocks_missing_grader_row'] == 1
    assert out['summary']['blocks_missing_grader_row'] == 1
    # The OTHER counter must stay clean: a missing row's items are charged
    # once, to the counter above, and never again here.
    assert out['shown_items_missing_findings'] == 0


def test_shown_items_the_grader_listed_but_never_judged_are_counted():
    """The under-answer that moves the number the FLATTERING way. Three shown
    items, one finding: _aggregate walks findings, so the two unjudged items
    are neither hits nor failures. They vanish from the denominator while
    item_hits stands still, and precision reads 1.0 off a digest two thirds of
    which nobody graded."""
    rec = Recorder({'digests': [digest_row(
        1,
        shown=[_shown('Picture Day'), _shown('Bake sale'),
               _shown('Soccer practice')],
        findings=[finding('OK')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Picture Day. Bake sale. Soccer.')]),
        demand([src('m1', 'Picture Day', 'Sept 8.')]), grade_batch=rec)
    assert out['shown_items_missing_findings'] == 2
    assert out['summary']['shown_items_missing_findings'] == 2
    assert out['blocks_missing_grader_row'] == 0
    # The inflation the counter exists to expose, asserted rather than
    # described: one graded item, one hit, a perfect score over a third of it.
    assert out['summary']['surfaced_items'] == 1
    assert out['summary']['precision'] == 1.0


def test_a_fully_answered_precision_batch_trips_neither_counter():
    rec = Recorder({'digests': [
        digest_row(1, shown=[_shown('Picture Day')],
                   findings=[finding('OK')]),
        digest_row(2, shown=[_shown('Bake sale')],
                   findings=[finding('OK'), finding('EXTRA_ITEM', 'noise')]),
    ]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'Picture Day'),
                   block(2, '2026-09-05', 'Bake sale')]),
        demand([src('m1', 'Picture Day', 'Sept 8.')]), grade_batch=rec)
    assert out['blocks_missing_grader_row'] == 0
    assert out['shown_items_missing_findings'] == 0


def test_the_shortfall_is_measured_before_extras_are_downgraded():
    """_downgrade_unsupportable_extras rewrites EXTRA_ITEM findings that EXIST.
    It has nothing to say about findings the grader never returned, so the
    shortfall is taken against the raw answer and a run whose evidence was
    incomplete reports the same hole as one whose evidence was whole."""
    rec = Recorder({'digests': [digest_row(
        1, shown=[_shown('A'), _shown('B'), _shown('C')],
        findings=[finding('EXTRA_ITEM', 'no source email')])]})
    out = rg.grade_precision(
        delivered([block(1, '2026-09-04', 'A. B. C.')]),
        demand([src('m1', 'S', 'B')]), grade_batch=rec,
        screened_out_count=12)
    assert out['extra_items_downgraded'] == 1
    assert out['shown_items_missing_findings'] == 2


# ---------------------------------------------------------------------------
# The A1 refusal costs nothing
# ---------------------------------------------------------------------------

def _refusing_resolve(model=None):
    return 'claude-opus-4-7', 'claude-opus-4-7', 'claude-sonnet-4-6'


def test_an_a1_refusal_spends_no_grading_budget_on_either_pass(monkeypatch):
    """The refusal already failed the run and blanked the headline. What it did
    not do was refuse BEFORE the batch loop, so a refused account paid the full
    Opus bill for an answer thrown away on arrival."""
    monkeypatch.setattr(rg, '_resolve_grader_models', _refusing_resolve)
    rec = Recorder(recall_response(email_row(1, findings=[finding('OK')])))

    r = rg.grade_recall(demand([src(f'm{i}', 'S', 'B') for i in range(25)]),
                        delivered([block(1, '2026-09-04', 'x')]),
                        grade_batch=rec)
    p = rg.grade_precision(delivered([block(1, '2026-09-04', 'x')]),
                           demand([src('m1', 'S', 'B')]), grade_batch=rec)

    assert rec.calls == []
    for out in (r, p):
        assert out['grading_status'] == 'failed'
        assert out['grader']['grader_fallback_rejected'] == 'claude-sonnet-4-6'
        assert out['grader']['grader_error'].startswith('ConfigError')
        assert out['batches'] == 0
        assert out['summary']['hit_rate_v2'] is None
        assert out['summary']['precision'] is None
    assert r['emails_submitted'] == 25
    assert r['emails_graded'] == 0
    assert p['blocks_graded'] == 0


def test_a_refused_precision_run_still_carries_both_under_answer_counters(
        monkeypatch):
    """Same summary SHAPE as a graded run, which is the whole point of the
    blanked dict: a downstream reader that pulls these keys off a refused run
    gets an honest 0 rather than a KeyError or a silently absent number."""
    monkeypatch.setattr(rg, '_resolve_grader_models', _refusing_resolve)
    p = rg.grade_precision(delivered([block(1, '2026-09-04', 'x')]),
                           demand([src('m1', 'S', 'B')]),
                           grade_batch=Recorder({}))
    for key in ('blocks_missing_grader_row', 'shown_items_missing_findings'):
        assert p[key] == 0
        assert p['summary'][key] == 0


def test_a_refused_window_still_returns_the_whole_shape(monkeypatch):
    """Stage 3 reads this dict off a refused run too, so the keys it assembles
    the report from must all be there."""
    monkeypatch.setattr(rg, '_resolve_grader_models', _refusing_resolve)
    out = rg.grade_resend_window(
        demand([src('m1', 'S', 'B')]),
        delivered([block(1, '2026-09-04', 'x')]),
        grade_batch=Recorder(recall_response()))
    assert out['grading_status'] == 'failed'
    assert out['headline']['recall_hit_rate_v2'] is None
    assert out['headline']['precision'] is None
    # Counts survive a failure, rates do not (the sim's own convention), and
    # pool() drops a failed row wholesale anyway.
    assert out['headline']['item_hits'] == 0
    assert 'safety' in out
    assert any('UNMEASURED' in c for c in out['caveats'])


# ---------------------------------------------------------------------------
# The default batch runner (no network: a fake client)
# ---------------------------------------------------------------------------

class _FakeMsg:
    def __init__(self, text, stop_reason='end_turn'):
        self.content = [type('B', (), {'text': text})()]
        self.usage = type('U', (), {'input_tokens': 10, 'output_tokens': 5})()
        self.model = 'fake'
        self.stop_reason = stop_reason


class _FakeClient:
    def __init__(self, text, stop_reason='end_turn'):
        self.text = text
        self.stop_reason = stop_reason
        self.kwargs = None

    class _Messages:
        def __init__(self, outer):
            self.outer = outer

        def create(self, **kwargs):
            self.outer.kwargs = kwargs
            return _FakeMsg(self.outer.text, self.outer.stop_reason)

    @property
    def messages(self):
        return self._Messages(self)


def test_the_default_batch_forwards_the_cache_control_block_verbatim():
    client = _FakeClient(json.dumps({'emails': []}))
    kwargs = {'system': [{'type': 'text', 'text': 'rules'},
                         {'type': 'text', 'text': 'corpus',
                          'cache_control': {'type': 'ephemeral'}}],
              'messages': [{'role': 'user', 'content': 'batch'}]}
    rg._default_resend_grade_batch(kwargs, 'claude-opus-4-7', client=client)
    sent = client.kwargs
    assert sent['system'][-1]['cache_control'] == {'type': 'ephemeral'}
    assert sent['model'] == 'claude-opus-4-7'
    assert sent['max_tokens'] == rg.GRADE_MAX_TOKENS


def test_the_default_batch_omits_temperature_on_opus_and_sends_it_otherwise():
    kwargs = {'system': [{'type': 'text', 'text': 'r'}],
              'messages': [{'role': 'user', 'content': 'b'}]}
    c1 = _FakeClient(json.dumps({'emails': []}))
    rg._default_resend_grade_batch(kwargs, 'claude-opus-4-7', client=c1)
    assert 'temperature' not in c1.kwargs

    c2 = _FakeClient(json.dumps({'emails': []}))
    rg._default_resend_grade_batch(kwargs, 'claude-sonnet-4-6', client=c2)
    assert c2.kwargs['temperature'] == sim.DEFAULT_GRADER_TEMPERATURE


def test_the_default_batch_strips_code_fences():
    client = _FakeClient('```json\n{"emails": [{"email_index": 1}]}\n```')
    out = rg._default_resend_grade_batch(
        {'system': [{'type': 'text', 'text': 'r'}],
         'messages': [{'role': 'user', 'content': 'b'}]},
        'claude-opus-4-7', client=client)
    assert out['emails'][0]['email_index'] == 1


def test_the_default_batch_logs_usage_under_its_own_caller_tag(monkeypatch):
    """Distinct from the screen pass's tag, so Stage 3 can slice the two."""
    seen = {}
    import claude_usage
    monkeypatch.setattr(claude_usage, 'log',
                        lambda resp, caller, model='', user_id=None:
                        seen.update(caller=caller, model=model))
    rg._default_resend_grade_batch(
        {'system': [{'type': 'text', 'text': 'r'}],
         'messages': [{'role': 'user', 'content': 'b'}]},
        'claude-opus-4-7', client=_FakeClient(json.dumps({'emails': []})))
    assert seen['caller'] == 'resend_grader'
    assert seen['model'] == 'claude-opus-4-7'


def test_the_grade_pass_borrows_the_sims_scoring_math_rather_than_copying_it():
    """A second copy of the recall formula drifts, and the drift shows up as a
    metric change nobody ordered."""
    import inspect
    source = inspect.getsource(rg.grade_recall)
    assert 'sim._aggregate' in source
    for banned in ('TRAY_HIT_WEIGHT =', 'def _canonical_item_key',
                   'def _window_item_outcomes'):
        assert banned not in inspect.getsource(rg)


# ---------------------------------------------------------------------------
# Output-budget exhaustion: the first live run's actual failure
# ---------------------------------------------------------------------------

class _NoContentMsg:
    """A truncated response whose content is unreadable on purpose. If the
    stop_reason check ever moves below the content read, this fixture turns the
    test red with an AttributeError instead of quietly still passing."""

    def __init__(self):
        self.content = None
        self.usage = type('U', (), {'input_tokens': 10, 'output_tokens': 5})()
        self.model = 'fake'
        self.stop_reason = 'max_tokens'


class _TruncatingClient:
    def __init__(self):
        self.kwargs = None

    class _Messages:
        def __init__(self, outer):
            self.outer = outer

        def create(self, **kwargs):
            self.outer.kwargs = kwargs
            return _NoContentMsg()

    @property
    def messages(self):
        return self._Messages(self)


def test_a_max_tokens_stop_raises_a_named_error_before_anything_is_parsed():
    """The live symptom was 'Unterminated string' on every precision batch,
    which reads as a flaky model and took a log pull to identify as a token
    ceiling. It should name itself."""
    with pytest.raises(rg.GraderResponseTruncatedError) as exc:
        rg._default_resend_grade_batch(
            {'system': [{'type': 'text', 'text': 'r'}],
             'messages': [{'role': 'user', 'content': 'b'}]},
            'claude-opus-4-7', client=_TruncatingClient())
    msg = str(exc.value)
    assert 'claude-opus-4-7' in msg
    assert str(rg.GRADE_MAX_TOKENS) in msg
    assert 'truncated' in msg


def test_a_normal_stop_reason_still_parses(monkeypatch):
    """The happy path is untouched: only stop_reason == max_tokens diverts."""
    client = _FakeClient(json.dumps({'digests': [digest_row(1)]}),
                         stop_reason='end_turn')
    out = rg._default_resend_grade_batch(
        {'system': [{'type': 'text', 'text': 'r'}],
         'messages': [{'role': 'user', 'content': 'b'}]},
        'claude-opus-4-7', client=client)
    assert out['digests'][0]['digest_index'] == 1


def test_the_output_budget_is_16k_and_actually_reaches_the_request():
    """Asserting the constant alone would pass even if the kwarg stopped being
    sent, which is the half of this that matters."""
    assert rg.GRADE_MAX_TOKENS == 16000
    client = _FakeClient(json.dumps({'emails': []}))
    rg._default_resend_grade_batch(
        {'system': [{'type': 'text', 'text': 'r'}],
         'messages': [{'role': 'user', 'content': 'b'}]},
        'claude-opus-4-7', client=client)
    assert client.kwargs['max_tokens'] == 16000


def test_the_grade_client_gets_the_longer_timeout(monkeypatch):
    """Only exercised when no client is injected, which is the production
    path."""
    import anthropic
    seen = {}

    class _Stub:
        def __init__(self, **kw):
            seen.update(kw)

        @property
        def messages(self):
            outer = self

            class _M:
                def create(self, **kwargs):
                    return _FakeMsg(json.dumps({'emails': []}))
            return _M()

    monkeypatch.setattr(anthropic, 'Anthropic', _Stub)
    rg._default_resend_grade_batch(
        {'system': [{'type': 'text', 'text': 'r'}],
         'messages': [{'role': 'user', 'content': 'b'}]},
        'claude-opus-4-7')
    assert seen['timeout'] == 180.0


def test_precision_batches_digest_blocks_at_its_own_smaller_constant():
    """A digest block is not a source email: one carries ~20-25 items, each
    needing its own finding, so precision cannot share recall's per-email batch
    size. Seven blocks is one call at the sim's 10 and three at ours."""
    assert rg.PRECISION_GRADE_BATCH_SIZE < sim.GRADE_BATCH_SIZE
    blocks = [block(i, '2026-09-04', f'Item {i}') for i in range(1, 8)]
    rec = Recorder({'digests': []})
    rg.grade_precision(delivered(blocks), demand([src('m1', 'S', 'B')]),
                       grade_batch=rec)
    assert len(rec.calls) == 3


def test_recall_still_batches_source_emails_at_the_sims_constant():
    """Regression guard on the fix above: precision shrank, recall did not.
    Thirteen emails is two calls at 10 and five at 3."""
    emails = [src(f'm{i}', 'S', 'B') for i in range(sim.GRADE_BATCH_SIZE + 3)]
    rec = Recorder(recall_response())
    rg.grade_recall(demand(emails), delivered([block(1, '2026-09-04', 'x')]),
                    grade_batch=rec)
    assert len(rec.calls) == 2


def test_a_truncated_batch_fails_the_run_like_any_other_batch_failure():
    """The new exception gets NO special handling: retried once, then the batch
    is UNMEASURED and the headline blanks. Same contract as
    test_precision_failure_also_blanks_and_flags, retargeted."""
    calls = []

    def truncating(create_kwargs, model):
        calls.append(model)
        raise rg.GraderResponseTruncatedError('hit max_tokens=16000')

    out = rg.grade_precision(delivered([block(1, '2026-09-04', 'x')]),
                             demand([src('m1', 'S', 'B')]),
                             grade_batch=truncating)
    assert len(calls) == 2                     # primary + the one retry
    assert out['grading_status'] == 'failed'
    assert out['batches_failed'] == 1
    assert out['summary']['precision'] is None
    assert out['grader']['grader_error'].startswith(
        'GraderResponseTruncatedError')


def test_the_grade_retry_catches_broadly_enough_for_the_new_error():
    """Belt and braces on the line above: the retry machinery was not widened
    for this, it was already broad, and it must stay that way."""
    import inspect
    assert 'except Exception' in inspect.getsource(rg._grade_with_retry)


def test_the_grader_does_not_reuse_the_parsers_truncation_window():
    """Compaction is borrowed from claude_parser (a classmethod, no instance);
    truncation is OURS, because adopting the parser's window would make an item
    in the cut middle structurally invisible to the ideal set."""
    import inspect
    source = inspect.getsource(rg)
    assert 'prepare_email_body_for_prompt' not in source.split(
        'DELIBERATELY NOT')[0]
    assert rg.GRADE_BODY_CHARS > 0
    # And the compaction path really is instance-free.
    assert rg._compact_for_grader('a   b') == 'a b'
