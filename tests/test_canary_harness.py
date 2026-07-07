"""Tests for the offline canary harness (eval/canary/).

Two layers:

  DETERMINISTIC (always run, real CI value without any AI key):
    - the corpus is well-formed (schema, unique ids, resolvable date tokens,
      known guards);
    - the family fixture seeds a real DB with the two kids + grades;
    - the scanner's keyword pre-filter runs live and does NOT auto-include the
      retail-marketing email (it must fall through to the AI classifier that
      drops it);
    - the render path (real DigestSender) renders a synthetic parsed_data;
    - the diff/score matcher returns the right PASS / FAIL / PENDING verdicts,
      including the tight attribution window and the dedup max_count check.

  REPLAY END-TO-END (skipped until fixtures exist):
    - `run('replay')` drives scanner->parser->render off the committed
      fixtures/ai_cache.json and every scored expectation is green. Recording
      those fixtures is a one-time human-triggered command that needs
      ANTHROPIC_API_KEY (see eval/canary/README.md). Until then this test
      skips WITH A REASON rather than silently passing.

conftest.py already stubs the Gmail/Google/crypto SDKs, so importing the
pipeline modules works here without those heavy packages.
"""
import datetime as dt
import json
import os

import pytest

from eval.canary import run_canary as rc


ANCHOR = dt.date(2026, 7, 6)


@pytest.fixture(autouse=True)
def _no_env_leak():
    """The harness pins prod flags into os.environ at call time (pin_prod_flags).
    Snapshot and fully restore os.environ around every test so those flags never
    bleed into later tests in the session. The module-stub install
    (ensure_stub_deps) is now strictly non-destructive, so sys.modules needs no
    teardown — it only ever fills GENUINELY-missing modules and never overwrites
    conftest's fakes."""
    saved = dict(os.environ)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


# --------------------------------------------------------------------------- #
#  Corpus + fixture well-formedness
# --------------------------------------------------------------------------- #

def test_family_fixture_shape():
    with open(rc.FAMILY_PATH) as f:
        fam = json.load(f)
    assert fam['frozen_today'] == '2026-07-06'
    names = {k['name'] for k in fam['children']}
    assert names == {'Maya', 'Eli'}
    grades = {k['name']: k['grade'] for k in fam['children']}
    assert grades['Maya'] == 3 and grades['Eli'] == 0   # Eli = kindergarten


def test_corpus_wellformed():
    corpus = rc.load_corpus(ANCHOR)
    assert len(corpus) >= 24, 'expected ~25 scripted emails'
    ids = [e.id for e in corpus]
    assert len(ids) == len(set(ids)), 'corpus ids must be unique'
    valid_guards = rc.SCORED_GUARDS | rc.PENDING_GUARDS
    for e in corpus:
        assert e.sender and e.subject and e.body
        assert '{{DATE' not in e.body, f'{e.id}: unresolved date token in body'
        assert '{{DATE' not in e.subject, f'{e.id}: unresolved token in subject'
        # Most emails carry an expectation; a couple (the intentional re-send)
        # exist only as duplicate INPUT and are verified via another email's
        # expectation (c04's dedup max_count), so empty is allowed.
        for exp in e.expectations:
            assert exp.kind in ('must_appear', 'must_not_appear')
            assert exp.guard in valid_guards, f'{e.id}: unknown guard {exp.guard!r}'
    total = sum(len(e.expectations) for e in corpus)
    assert total >= 20, f'expected a rich expectation set, got {total}'


def test_corpus_covers_the_defect_classes():
    """Every defect class the harness is meant to guard is represented."""
    corpus = rc.load_corpus(ANCHOR)
    guards = {exp.guard for e in corpus for exp in e.expectations}
    for needed in ('classify', 'extraction', 'attribution', 'grade_guard',
                   'theme_recovery', 'dedup', 'safety', 'judge'):
        assert needed in guards, f'no corpus email exercises guard {needed!r}'
    # The safety (Lily) class must be a must_appear, never a must_not.
    safety = [exp for e in corpus for exp in e.expectations if exp.guard == 'safety']
    assert safety and all(s.kind == 'must_appear' for s in safety)


# --------------------------------------------------------------------------- #
#  Deterministic pipeline scaffolding
# --------------------------------------------------------------------------- #

def test_family_seeds_real_db():
    with open(rc.FAMILY_PATH) as f:
        fam = json.load(f)
    db, uid = rc.seed_family(fam)
    kids = db.get_user_children(uid)
    by_name = {k['name']: k for k in kids}
    assert set(by_name) == {'Maya', 'Eli'}
    assert by_name['Maya']['grade'] == 3


def test_keyword_prefilter_does_not_auto_include_retail_marketing():
    import types
    from smart_scanner import SmartScanner
    with open(rc.FAMILY_PATH) as f:
        fam = json.load(f)
    rc.ensure_stub_deps(); rc.pin_prod_flags()
    db, uid = rc.seed_family(fam)
    corpus = rc.load_corpus(rc._anchor(fam))
    sc = SmartScanner(gmail_client=types.SimpleNamespace(service=None),
                      user_id=uid, db=db)
    auto_ids, remaining = sc._keyword_pre_filter(rc._meta(corpus))
    # The retail promo must NOT be keyword-auto-included; it has to reach the
    # AI classifier (which is where it gets dropped). If a keyword tier ever
    # starts auto-including it, that's a recognition-precision regression.
    assert 'c06_retail_marketing' not in set(auto_ids)
    assert 'c06_retail_marketing' in {m['id'] for m in remaining}


def test_render_path_runs_on_synthetic_parsed():
    with open(rc.FAMILY_PATH) as f:
        fam = json.load(f)
    rc.ensure_stub_deps(); rc.pin_prod_flags()
    db, uid = rc.seed_family(fam)
    d = (ANCHOR + dt.timedelta(days=2)).isoformat()
    parsed = {'events': [{'title': 'Camp picture day', 'date': d + ' 09:00',
                          'child': 'Family'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html, subject = rc.run_render(fam, db, uid, parsed)
    assert isinstance(html, str) and len(html) > 500
    assert 'picture day' in rc._visible_text(html).lower()
    assert isinstance(subject, str) and subject.strip()


# --------------------------------------------------------------------------- #
#  Diff / score matcher (pure, no pipeline)
# --------------------------------------------------------------------------- #

def _corpus_with(exp_kwargs):
    exp = rc.Expectation(email_id='t1', **exp_kwargs)
    return [rc.CorpusEmail(id='t1', sender='s', subject='s', body='b',
                           snippet='b', date='', defect_class='',
                           expectations=[exp])]


def _run_eval(html, corpus, subject='Today: something'):
    return rc.evaluate(ANCHOR, corpus, html, subject)


def test_must_appear_pass_and_fail():
    html = '<div>Maya -- soccer scrimmage on Thursday</div>'
    corpus = _corpus_with(dict(kind='must_appear', title_core='scrimmage',
                               guard='extraction'))
    assert _run_eval(html, corpus)[0].status == 'PASS'
    corpus = _corpus_with(dict(kind='must_appear', title_core='ballet recital',
                               guard='extraction'))
    assert _run_eval(html, corpus)[0].status == 'FAIL'


def test_must_not_appear_pass_and_fail():
    html = '<div>Maya -- soccer scrimmage</div>'
    corpus = _corpus_with(dict(kind='must_not_appear', title_core='flash sale',
                               guard='classify'))
    assert _run_eval(html, corpus)[0].status == 'PASS'
    # leak: the marketing phrase is present in a surface -> FAIL.
    html2 = '<div>40% off flash sale ends tonight</div>'
    corpus = _corpus_with(dict(kind='must_not_appear', title_core='flash sale',
                               guard='classify'))
    assert _run_eval(html2, corpus)[0].status == 'FAIL'


def test_must_not_appear_checks_subject_surface():
    html = '<div>Nothing here</div>'
    corpus = _corpus_with(dict(kind='must_not_appear', title_core='flash sale',
                               guard='classify'))
    # leaked into the subject line, not the body -> still a FAIL.
    assert _run_eval(html, corpus, subject='flash sale today')[0].status == 'FAIL'


def test_attribution_window_rejects_wrong_kid_but_allows_elsewhere():
    # Eli appears in a DIFFERENT row; Maya owns the dental row. Correct.
    html = ('<div>Eli -- parent-teacher conference</div>'
            '<div>Maya -- dental cleaning with Dr. Chen</div>')
    corpus = _corpus_with(dict(kind='must_appear', title_core='dental',
                               guard='attribution', kid='Maya', not_kid='Eli'))
    assert _run_eval(html, corpus)[0].status == 'PASS'
    # Now the wrong kid is prefixed onto the dental row -> FAIL.
    html_bad = '<div>Eli -- dental cleaning with Dr. Chen</div>'
    corpus = _corpus_with(dict(kind='must_appear', title_core='dental',
                               guard='attribution', kid='Maya', not_kid='Eli'))
    assert _run_eval(html_bad, corpus)[0].status == 'FAIL'


def test_date_form_check():
    d = ANCHOR + dt.timedelta(days=3)
    html = f'<div>Zoo trip on {d.strftime("%b %-d")}</div>'
    corpus = _corpus_with(dict(kind='must_appear', title_core='zoo trip',
                               guard='extraction', date_offset=3))
    assert _run_eval(html, corpus)[0].status == 'PASS'
    corpus = _corpus_with(dict(kind='must_appear', title_core='zoo trip',
                               guard='extraction', date_offset=99))
    assert _run_eval(html, corpus)[0].status == 'FAIL'


def test_dedup_max_count():
    html = '<div>Color Run</div><div>Color Run</div>'
    corpus = _corpus_with(dict(kind='must_appear', title_core='color run',
                               guard='dedup', max_count=1))
    assert _run_eval(html, corpus)[0].status == 'FAIL'   # rendered twice
    html_ok = '<div>Color Run</div>'
    corpus = _corpus_with(dict(kind='must_appear', title_core='color run',
                               guard='dedup', max_count=1))
    assert _run_eval(html_ok, corpus)[0].status == 'PASS'


def test_pending_guard_is_not_scored():
    html = '<div>Alumni Gala tickets $250</div>'   # leaked, but judge = PENDING
    corpus = _corpus_with(dict(kind='must_not_appear', title_core='alumni gala',
                               guard='judge'))
    r = _run_eval(html, corpus)[0]
    assert r.status == 'PENDING'


# --------------------------------------------------------------------------- #
#  Replay end-to-end — skipped until fixtures are recorded
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(
    not os.path.exists(rc.AI_CACHE_PATH),
    reason='no eval/canary/fixtures/ai_cache.json yet — record it once with '
           'ANTHROPIC_API_KEY: python -m eval.canary.run_canary --record '
           '(see eval/canary/README.md).')
def test_replay_end_to_end_all_scored_green():
    out = rc.run('replay')
    s = out['summary']
    assert s['scored'] > 0
    assert s['failed'] == 0, (
        'canary regressions:\n' + '\n'.join(
            f'  {r.guard} {r.email_id} {r.kind} {r.title_core!r}: {r.detail}'
            for r in out['results'] if r.status == 'FAIL'))
    assert s['overall'] == 'PASS'


def test_replay_without_fixtures_raises_helpful_error():
    """When fixtures are absent, replay must fail loudly with guidance, not
    silently pass or hit the network."""
    if os.path.exists(rc.AI_CACHE_PATH):
        pytest.skip('fixtures present; the missing-fixtures path is covered '
                    'only when they are absent')
    with pytest.raises(rc.MissingFixtures):
        rc.run('replay')
