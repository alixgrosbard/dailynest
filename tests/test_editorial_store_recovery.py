"""An empty letter must ask its writer about saved candidates, not print them."""
import copy
import json
from types import SimpleNamespace

import pytest

import oneshot_digest as od


class Store:
    def get_user(self, user_id):
        return {'id': user_id, 'email': 'parent@example.test', 'is_active': 1}


def empty():
    return {'events': [], 'action_items': [], '_empty_proven': True}


def saved(**changes):
    row = {'id': 'action-1', 'user_id': 'owner',
           'task': 'target="_blank">RSVP Here', 'deadline': None,
           'source_email_id': 'original-1', 'source_subject': 'Invitation',
           'source_mailbox_user_id': 'owner', 'parent_actionable': 1,
           'user_unhidden_at': '2026-08-30 12:00:00',
           'user_unhidden_source': 'user'}
    return dict(row, **changes)


def original(**changes):
    return dict({'gmail_id': 'original-1', 'source_mailbox_user_id': 'owner',
                 'subject': 'Invitation', 'sender': 'school@example.test',
                 'date': '2026-08-29',
                 'body': 'An adult advertising webinar took place August 27.'},
                **changes)


@pytest.fixture(autouse=True)
def isolation(monkeypatch):
    # Source verification is covered with actual source refs below; no provider
    # calls or persisted model-usage records are permitted by these fixtures.
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    monkeypatch.setattr(od, 'stamp_stored_school_days', lambda *a, **k: a[3])
    monkeypatch.setattr(od, 'recover_published_school_days', lambda parsed, *a, **k: parsed)


def writer(monkeypatch, result, prompts):
    def respond(client, **kwargs):
        prompts.append(kwargs['messages'][0]['content'])
        return SimpleNamespace(content=[SimpleNamespace(
            type='text', text=json.dumps(result))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)


def run(rows, emails, **kwargs):
    return od.ensure_one_brain_letter_has_row(
        Store(), 'owner', 'parent@example.test', empty(), emails,
        [{'name': 'Maya'}], '2026-09-13', object(), 'test-model',
        user={'id': 'owner', 'email': 'parent@example.test'},
        open_actions=rows, open_events=[], emails_injected=True, **kwargs)


def test_raw_old_marketing_row_never_fills_letter_and_unhide_is_preserved(monkeypatch):
    row = saved()
    before = copy.deepcopy(row)
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    out, _ = run([row], [original()])
    assert out['action_items'] == []
    assert len(prompts) == 1
    assert 'adult advertising webinar' in prompts[0]
    assert 'user_unhidden_at' in prompts[0]
    assert row == before
    assert '_empty_fill' not in out


def test_real_obligation_survives_same_writer_with_proven_original(monkeypatch):
    from oneshot_source_binding import build_registry
    email = original(body='Please return Maya’s health form by September 18.')
    ref = build_registry([email], 'parent@example.test', mailbox_user_id='owner').entries[0].source_ref
    prompts = []
    writer(monkeypatch, {'events': [], 'source_groups': [{'source_ref': ref, 'action_items': [{
        'task': 'Return Maya’s health form', 'child': 'Maya',
        'deadline': '2026-09-18', 'source_evidence': {
            'identity': 'Please return Maya’s health form', 'date': 'September 18'}}]}]}, prompts)
    row = saved(task='Return the form')
    out, sources = run([row], [email])
    assert out['action_items'][0]['task'] == 'Return Maya’s health form'
    assert out['action_items'][0]['source_email_id'] == 'original-1'
    assert out['action_items'][0]['source_mailbox_user_id'] == 'owner'
    assert sources == [email]
    assert 'Return the form' in prompts[0]


def test_missing_injected_original_is_retryable_not_false_empty(monkeypatch):
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda *a: pytest.fail('offline provider lookup'))
    out, _ = run([saved()], [])
    assert out['action_items'] == []
    assert out.get('error') == od.EMPTY_LETTER_RESCUE_ERROR
    assert not out.get('_empty_proven')


def test_source_free_obligation_is_reviewed_without_fabricated_source(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': [{
        'task': 'Bring Maya’s signed form', 'child': 'Maya'}]}, prompts)
    out, sources = run([saved(task='Bring Maya’s signed form', source_email_id='',
                              source_mailbox_user_id=None)], [])
    assert out['action_items'][0]['task'] == 'Bring Maya’s signed form'
    assert not out['action_items'][0].get('source_email_id')
    assert sources == []
    assert 'Bring Maya’s signed form' in prompts[0]


def test_nonempty_letter_never_fetches_or_rewrites_saved_rows(monkeypatch):
    parsed = {'events': [{'title': 'Picture day', 'date': '2026-09-14'}]}
    monkeypatch.setattr(od, '_messages_create', lambda *a, **k: pytest.fail('writer'))
    out, _ = od.ensure_one_brain_letter_has_row(
        Store(), 'owner', 'parent@example.test', copy.deepcopy(parsed), [], [],
        '2026-09-13', None, 'test-model', open_actions=[saved()])
    assert out['events'] == parsed['events']


@pytest.mark.parametrize('title,want', [
    ('target="_blank">RSVP Here', 'RSVP Here'),
    ('Return form target="_blank">today', 'Return form today'),
    ('Practice target="blue" skills', 'Practice target="blue" skills'),
    ('For ages < 5', 'For ages < 5'),
    ('For <5 years', 'For <5 years'),
    ('Ages &lt; 5 and children &gt; 2', 'Ages < 5 and children > 2'),
])
def test_orphan_html_attributes_are_presentation_only(title, want):
    assert od._strip_title_markup(title) == want


def test_foreign_mailbox_cannot_supply_same_id(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    out, _ = run([saved(source_mailbox_user_id='stranger')],
                 [original(source_mailbox_user_id='stranger')])
    assert out['error'] == od.EMPTY_LETTER_RESCUE_ERROR
    assert all('adult advertising webinar' not in prompt for prompt in prompts)
    assert not out.get('_empty_proven')


def test_explicit_owner_does_not_read_partner_copy(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    out, _ = run([saved()], [original(source_mailbox_user_id='partner')])
    assert out['error'] == od.EMPTY_LETTER_RESCUE_ERROR
    assert all('adult advertising webinar' not in prompt for prompt in prompts)


def test_writer_failure_is_not_successful_empty_review(monkeypatch):
    def fail(*a, **k):
        raise RuntimeError('synthetic provider failure')
    monkeypatch.setattr(od, '_messages_create', fail)
    out, _ = run([saved()], [original()])
    assert out['error'] == od.EMPTY_LETTER_RESCUE_ERROR
    assert not out.get('_empty_proven')
    assert out['action_items'] == []


def test_recovery_does_not_forward_writer_completion_commands(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': [{
        'task': 'Bring the form'}], 'state_updates': [{
            'kind': 'action', 'item_id': 'action-1', 'status': 'completed'}]}, prompts)
    out, _ = run([saved(source_email_id='')], [])
    assert out['action_items'][0]['task'] == 'Bring the form'
    assert not out.get('_state_updates')


def test_one_brain_render_removes_only_html_markup(monkeypatch):
    from digest_sender import DigestSender
    sender = DigestSender.__new__(DigestSender)
    sender._user_id = None
    sender._user_email = ''
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: False)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: False)
    rendered = sender._v2_one_brain_row(
        {'task': 'target="_blank">Return the form', 'child': 'Unknown'}, 'action', todo=True)
    assert 'Return the form' in rendered
    assert 'target=&quot;' not in rendered


class Checkpoint:
    def __init__(self):
        self.saved = {}

    def load(self, stage, inputs, **kwargs):
        return copy.deepcopy(self.saved.get((stage, json.dumps(inputs, sort_keys=True, default=str))))

    def save(self, stage, inputs, value, **kwargs):
        self.saved[(stage, json.dumps(inputs, sort_keys=True, default=str))] = copy.deepcopy(value)


def test_exact_old_source_fetch_keeps_attachments_and_resumes(monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    import auth
    import gmail_client
    fetches = []
    details = dict(original(), id='original-1',
                   body='The health form is attached. [PDF TEXT] Return by September 18.',
                   attachment_extraction_status='complete')
    class Gmail:
        service = SimpleNamespace(_http=SimpleNamespace(timeout=None))
        def __init__(self, credentials):
            assert credentials == 'owner-credentials'
        def _get_email_details(self, mid, include_source_parts=False):
            fetches.append(mid)
            return copy.deepcopy(details)
    monkeypatch.setattr(auth, 'get_user_credentials', lambda mailbox: mailbox + '-credentials')
    monkeypatch.setattr(gmail_client, 'GmailClient', Gmail)
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    checkpoint = Checkpoint()
    for _ in range(2):
        out, sources = review_stored_candidates(
            Store(), 'owner', empty(), [], [saved()], [], [], '2026-09-13',
            object(), 'test-model', user={'email': 'parent@example.test'},
            checkpoint_context=checkpoint)
        assert out['_stored_recovery'] == 'reviewed'
        assert sources[0]['source_mailbox_user_id'] == 'owner'
        assert '[PDF TEXT]' in sources[0]['body']
    assert fetches == ['original-1']
    assert '[PDF TEXT]' in prompts[0]


@pytest.mark.parametrize('problem', [
    {'id': 'different-id'}, {'attachment_extraction_status': 'pending'},
    {'pdf_extraction_failed': True},
])
def test_incomplete_provider_read_is_never_checkpointed(monkeypatch, problem):
    import auth
    import gmail_client
    from stored_letter_recovery import review_stored_candidates
    class Gmail:
        service = SimpleNamespace(_http=SimpleNamespace(timeout=None))
        def __init__(self, credentials):
            pass
        def _get_email_details(self, *a, **k):
            return dict(original(), id='original-1', **{k: v for k, v in problem.items() if k != 'id'}) if 'id' not in problem else dict(original(), **problem)
    monkeypatch.setattr(auth, 'get_user_credentials', lambda *a: object())
    monkeypatch.setattr(gmail_client, 'GmailClient', Gmail)
    checkpoint = Checkpoint()
    out, sources = review_stored_candidates(
        Store(), 'owner', empty(), [], [saved()], [], [], '2026-09-13',
        object(), 'test-model', checkpoint_context=checkpoint)
    assert out['error'] == od.EMPTY_LETTER_RESCUE_ERROR
    assert not checkpoint.saved
    assert not sources


def test_each_household_original_stays_with_its_own_candidates(monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    from oneshot_source_binding import build_registry
    class Household(Store):
        def get_user(self, user_id):
            return dict(super().get_user(user_id), household_id='family')
        def fetch_household(self, household_id):
            return {'primary_user_id': 'owner'}
    messages = [original(body='Return the green form.'),
                original(source_mailbox_user_id='partner', body='Return the blue form.')]
    calls = []
    def respond(client, **kwargs):
        prompt = kwargs['messages'][0]['content']
        calls.append(prompt)
        registry = build_registry(messages, 'parent@example.test', mailbox_user_id='owner')
        result = {'source_groups': []}
        for entry, task in zip(registry.entries, ['Return the green form', 'Return the blue form']):
            assert task + '.' in prompt
            result['source_groups'].append({'source_ref': entry.source_ref, 'action_items': [{
                'task': task, 'source_evidence': {'identity': task}}]})
        return SimpleNamespace(content=[SimpleNamespace(type='text', text=json.dumps(result))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)
    monkeypatch.setenv('ONESHOT_MAX_BRIEF_CHUNKS', '1')
    out, _ = review_stored_candidates(
        Household(), 'owner', empty(), messages,
        [saved(task='Green form'), saved(id='action-2', task='Blue form', source_mailbox_user_id='partner')],
        [], [], '2026-09-13', object(), 'test-model',
        user={'email': 'parent@example.test'}, injected=True)
    assert {row['task']: row['source_mailbox_user_id'] for row in out['action_items']} == {
        'Return the green form': 'owner', 'Return the blue form': 'partner'}


def test_injected_pending_attachment_is_not_complete_evidence(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    out, _ = run([saved()], [original(attachment_extraction_status='pending')])
    assert out['error'] == od.EMPTY_LETTER_RESCUE_ERROR
    assert not out.get('_empty_proven')
    assert all('adult advertising webinar' not in prompt for prompt in prompts)


def test_graded_recovery_retains_originals_for_source_validation(monkeypatch):
    from unittest.mock import MagicMock
    from oneshot_source_binding import build_registry
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    email = original(body='Please return Maya’s health form by September 18.')
    ref = build_registry([email], 'parent@example.test', mailbox_user_id='owner').entries[0].source_ref
    db = MagicMock()
    db.get_user.return_value = Store().get_user('owner')
    db.get_user_children.return_value = [{'name': 'Maya'}]
    db.get_open_action_items.return_value = [saved(task='Return the form')]
    db.get_week_ahead_events.return_value = []
    prompts = []
    writer(monkeypatch, {'source_groups': [{'source_ref': ref, 'action_items': [{
        'task': 'Return Maya’s health form', 'source_evidence': {
            'identity': 'Please return Maya’s health form'}}]}]}, prompts)
    observed = []
    real_validate = od.validate_source_series_metadata
    def validate(parsed, emails):
        observed.extend(emails)
        return real_validate(parsed, emails)
    monkeypatch.setattr(od, 'validate_source_series_metadata', validate)
    out = od.run_oneshot_digest(
        db, 'owner', parsed=empty(), emails=[email], client=object(),
        persist=False, as_of='2026-09-13', school_retry_may1_emails=[])
    assert observed == [email]
    assert out['action_items'][0]['source_email_id'] == 'original-1'


def test_many_originals_are_reviewed_in_bounded_complete_batches(monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    rows = [saved(id=f'item-{n}', task=f'Obligation {n:02d}',
                  source_email_id=f'original-{n}') for n in range(35)]
    emails = [original(gmail_id=f'original-{n}', body=f'Original contents {n:02d}') for n in range(35)]
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), emails, rows, [], [], '2026-09-13',
        object(), 'test-model', injected=True)
    assert out['_stored_recovery'] == 'reviewed'
    assert len(prompts) == 2
    for n in range(35):
        paired = [prompt for prompt in prompts if f'Obligation {n:02d}' in prompt]
        assert len(paired) == 1
        assert f'Original contents {n:02d}' in paired[0]
    from oneshot_source_binding import memory_sources_from_block
    source_ids = {key for prompt in prompts for key in memory_sources_from_block(prompt)}
    assert source_ids == {f'item-{n}' for n in range(35)}


def test_reworded_memory_keeps_durable_id_and_original_record(temp_db, monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    uid = temp_db.create_user('recovery@example.test', 'recovery-google')
    temp_db.add_action_item('saved-form', 'Bring the signed form', uid,
                            child_name='Maya', parent_actionable=1)
    before = temp_db.get_action_item('saved-form')
    prompts = []
    writer(monkeypatch, {'action_items': [{
        'task': 'Bring Maya’s signed form', 'child': 'Maya',
        'item_id': 'saved-form', 'source_kind': 'memory', 'source_email_id': ''}]}, prompts)
    out, _ = review_stored_candidates(
        temp_db, uid, empty(), [], [before], [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user=temp_db.get_user(uid), injected=True)
    assert out['action_items'][0]['_stored_control_id'] == 'saved-form'
    assert not out['action_items'][0].get('_state_id_accepted')
    persisted = od.persist_one_brain_letter(temp_db, uid, out, 'https://example.test')
    assert persisted['action_items'][0]['_action_id'] == 'saved-form'
    assert temp_db.get_action_item('saved-form') == before


@pytest.mark.parametrize('kind', ['action', 'event'])
def test_render_and_normalization_preserve_real_comparisons(kind):
    from title_utils import strip_title_html
    from digest_sender import DigestSender
    text = 'Activity for children &lt;5 years'
    assert strip_title_html(text) == 'Activity for children <5 years'
    key, title_key = ('events', 'title') if kind == 'event' else ('action_items', 'task')
    normalized = od._normalize_parsed({key: [{title_key: text}]}, [], one_brain=True)
    sender = DigestSender(gmail_client=None, base_url='https://example.test',
                          database=None, user_id=None)
    rendered = sender._v2_one_brain_row(normalized[key][0], kind, todo=kind == 'action')
    assert 'children &lt;5 years' in rendered


def test_normal_empty_path_fetches_old_original_and_keeps_its_link(temp_db, monkeypatch):
    import auth
    import gmail_client
    from oneshot_source_binding import build_registry
    uid = temp_db.create_user('normal-recovery@example.test', 'normal-recovery-google')
    temp_db.add_action_item('form', 'Bring the form', uid, child_name='Maya',
                            source_email_id='old-original', source_mailbox_user_id=uid,
                            parent_actionable=1)
    before = temp_db.get_action_item('form')
    email = original(gmail_id='old-original', source_mailbox_user_id=uid,
                     body='Please return the signed form for Maya.')
    class Gmail:
        service = SimpleNamespace(_http=SimpleNamespace(timeout=None))
        def __init__(self, credentials):
            pass
        def _get_email_details(self, mid, **kwargs):
            assert mid == 'old-original'
            return dict(email, id=mid)
    monkeypatch.setattr(auth, 'get_user_credentials', lambda *a: object())
    monkeypatch.setattr(gmail_client, 'GmailClient', Gmail)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.setattr(od, '_lookback_already_claimed', lambda *a, **k: True)
    monkeypatch.setattr(od, 'daily_school_lookback_allowed', lambda *a, **k: False)
    monkeypatch.setattr(od, '_supplement_sunday_handled_sources', lambda uid, ue, date, regular: (regular, None))
    prompts = []
    def respond(client, **kwargs):
        prompt = kwargs['messages'][0]['content']
        prompts.append(prompt)
        result = {'events': [], 'action_items': []}
        if 'STORED CANDIDATES FOR THIS SAME LETTER' in prompt:
            ref = build_registry([email], 'normal-recovery@example.test', mailbox_user_id=uid).entries[0].source_ref
            result = {'source_groups': [{'source_ref': ref, 'action_items': [{
                'task': 'Return the signed form', 'source_evidence': {
                    'identity': 'Please return the signed form for Maya'}}]}]}
        return SimpleNamespace(content=[SimpleNamespace(type='text', text=json.dumps(result))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)
    out = od.run_oneshot_digest(
        temp_db, uid, client=object(), persist=False, as_of='2026-09-13',
        live_source_loader=lambda *a: [], school_retry_may1_emails=[])
    assert out['action_items'][0]['source_email_id'] == 'old-original'
    assert out['action_items'][0]['source_mailbox_user_id'] == uid
    assert out['_stored_recovery'] == 'reviewed'
    assert temp_db.get_action_item('form') == before


def test_missing_original_preserves_obligation_controls_and_disables_link(temp_db, monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    from digest_sender import DigestSender
    uid = temp_db.create_user('missing-original@example.test', 'missing-google')
    temp_db.add_action_item('saved-form', 'Bring the signed form', uid,
                            child_name='Maya', source_email_id='old-original',
                            source_subject='School form', source_mailbox_user_id=uid,
                            parent_actionable=1)
    before = temp_db.get_action_item('saved-form')
    prompts = []
    writer(monkeypatch, {'action_items': [{
        'task': 'Bring Maya’s signed form', 'child': 'Maya',
        'item_id': 'saved-form', 'source_kind': 'memory',
        'source_email_id': 'old-original'}]}, prompts)
    out, _ = review_stored_candidates(
        temp_db, uid, empty(), [], [before], [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user=temp_db.get_user(uid), injected=True)
    assert out['action_items'][0]['task'] == 'Bring Maya’s signed form'
    assert 'error' not in out
    assert out['_stored_recovery_coverage']['originals_unavailable'] == 1
    od.attach_source_from_emails(out, [original(
        gmail_id='old-original', source_mailbox_user_id='other-mailbox',
        subject='Different mailbox copy')], require_subject_proof=True)
    assert out['action_items'][0]['source_subject'] == 'School form'
    assert out['action_items'][0]['source_mailbox_user_id'] == uid
    row = od.persist_one_brain_letter(temp_db, uid, out, 'https://example.test')['action_items'][0]
    assert row['_action_id'] == 'saved-form'
    assert row['_stored_original_unavailable'] is True
    assert temp_db.get_action_item('saved-form') == before
    sender = DigestSender(None, 'https://example.test', database=temp_db, user_id=uid)
    html = sender._v2_one_brain_row(row, 'action', todo=True)
    assert 'Bring Maya' in html and 'Hide' in html
    assert '/email/' not in html
    assert sender._v2_source_url('old-original', 'School form', item=row) == ''
    text = sender._generate_text_one_brain({'action_items': [row], 'events': []})
    assert 'Bring Maya' in text
    assert '/email/' not in text


def test_missing_original_does_not_disable_verified_sibling_in_batch(monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    from oneshot_source_binding import build_registry
    email = original(body='Return the green form for Maya.')
    ref = build_registry([email], 'parent@example.test', mailbox_user_id='owner').entries[0].source_ref
    prompts = []
    writer(monkeypatch, {'source_groups': [{'source_ref': ref, 'action_items': [{
        'task': 'Return the green form', 'child': 'Maya',
        'source_evidence': {'identity': 'Return the green form for Maya'}}]}],
        'action_items': [{'task': 'Bring the blue form', 'child': 'Maya',
                          'source_kind': 'memory', 'item_id': 'missing-blue',
                          'source_email_id': 'missing-original'}]}, prompts)
    rows = [saved(task='Green form', child_name='Maya'),
            saved(id='missing-blue', task='Blue form', child_name='Maya',
                  source_email_id='missing-original')]
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), [email], rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'}, injected=True)
    by_title = {row['task']: row for row in out['action_items']}
    assert not by_title['Return the green form'].get('_stored_original_unavailable')
    assert by_title['Return the green form']['source_email_id'] == 'original-1'
    assert by_title['Bring the blue form']['_stored_original_unavailable'] is True
    assert by_title['Bring the blue form']['_stored_control_id'] == 'missing-blue'
    assert out['_stored_recovery_coverage'] == {
        'candidates_reviewed': 2, 'originals_available': 1, 'originals_unavailable': 1}


@pytest.mark.parametrize('change', ['owner', 'child', 'date', 'source'])
def test_source_free_control_proof_cannot_cross_identity(temp_db, monkeypatch, change):
    uid = temp_db.create_user('boundary@example.test', 'boundary-google')
    temp_db.add_action_item('saved-form', 'Bring the form', uid,
                            child_name='Maya', parent_actionable=1)
    original_row = temp_db.get_action_item('saved-form')
    parsed = {'action_items': [{'task': 'Bring the signed form', 'child': 'Maya',
                              '_state_item_id': 'saved-form', 'deadline': None}]}
    od.attach_source_from_store(parsed, [], [original_row], require_exact=True)
    row = parsed['action_items'][0]
    if change == 'owner':
        uid = temp_db.create_user('another@example.test', 'another-google')
    elif change == 'child':
        row['child'] = 'Sam'
    elif change == 'date':
        row['deadline'] = '2026-09-20'
    else:
        row['gmail_id'] = row['source_email_id'] = 'different-source'
    persisted = od.persist_one_brain_letter(temp_db, uid, parsed, 'https://example.test')
    assert persisted['action_items'][0]['_action_id'] != 'saved-form'
    assert temp_db.get_action_item('saved-form') == original_row


def test_batched_writer_evidence_reaches_one_final_assembly_unfolded(monkeypatch):
    """Per-batch folds must not discard control identities before assembly."""
    from stored_letter_recovery import review_stored_candidates
    from oneshot_source_binding import memory_sources_from_block
    from sunday_planning import collect_already_handled
    rows = [saved(id=f'item-{n}', task=('Bring form' if n < 2 else f'Obligation {n:02d}'),
                  child_name='Maya', source_email_id=f'original-{n}') for n in range(35)]
    emails = [original(gmail_id=f'original-{n}', body=f'Original contents {n:02d}') for n in range(35)]
    identity = "Maya's soccer registration"
    emails[0].update(body=identity + ' was successfully completed.',
                     received_at='2026-09-10T12:00:00-04:00')
    emails[34].update(body=identity + ' is pending.',
                      received_at='2026-09-12T12:00:00-04:00')
    calls = []
    def respond(client, **kwargs):
        memory = memory_sources_from_block(kwargs['messages'][0]['content'])
        indices = [n for n in range(35) if f'item-{n}' in memory]
        calls.append(indices)
        actions = [{'task': rows[n]['task'], 'child': 'Maya',
                    'source_kind': 'memory', 'item_id': f'item-{n}',
                    'source_email_id': f'original-{n}'} for n in indices]
        receipt_index = 0 if 0 in indices else 34
        status = 'confirmed' if receipt_index == 0 else 'pending'
        result = {'action_items': actions, 'already_handled': [{
            'identity_quote': identity, 'evidence_quote': emails[receipt_index]['body'],
            'status': status, 'confidence': 'high', 'source_subject': 'Invitation',
            'source_email_num': indices.index(receipt_index) + 1}]}
        return SimpleNamespace(content=[SimpleNamespace(type='text', text=json.dumps(result))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), emails, rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'}, injected=True)
    assert calls == [list(range(32)), [32, 33, 34]]
    assert len(out['action_items']) == 35  # no intermediate factual twin fold
    assert {r['_stored_control_id'] for r in out['action_items']} == {f'item-{n}' for n in range(35)}
    assert [r['status'] for r in out['already_handled']] == ['confirmed', 'pending']
    final = od.finalize_one_brain_letter(out, [{'name': 'Maya'}], today_iso='2026-09-13')
    assert len(final['action_items']) == 34
    assert [r['status'] for r in final['already_handled']] == ['pending']
    assert collect_already_handled(final) == []
    assert {r['_stored_control_id'] for r in final['action_items']} == {
        'item-0', *(f'item-{n}' for n in range(2, 35))}


@pytest.mark.parametrize('source_id,unavailable', [
    ('<original@example.test>', True), ('email12', True), ('unknown', True),
    ('sms-SM0123456789', False), ('', False),
])
def test_unsupported_source_ids_are_not_reported_as_source_free(monkeypatch, source_id, unavailable):
    from stored_letter_recovery import review_stored_candidates
    prompts = []
    writer(monkeypatch, {'action_items': [{'task': 'Bring the form', 'child': 'Maya',
        'source_kind': 'memory', 'item_id': 'action-1',
        'source_email_id': source_id}]}, prompts)
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), [], [saved(task='Bring form', child_name='Maya',
                                            source_email_id=source_id)], [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', injected=True)
    assert out['_stored_recovery_coverage']['originals_unavailable'] == int(unavailable)
    assert bool(out['action_items'][0].get('_stored_original_unavailable')) == unavailable


def test_three_batches_reconcile_receipt_groups_only_at_final_assembly(monkeypatch):
    from stored_letter_recovery import review_stored_candidates
    from oneshot_source_binding import memory_sources_from_block
    rows = [saved(id=f'item-{n}', task=f'Obligation {n:02d}', child_name='Maya',
                  source_email_id=f'original-{n}') for n in range(65)]
    emails = [original(gmail_id=f'original-{n}', body=f'Original contents {n:02d}') for n in range(65)]
    receipts = {
        0: ('Maya soccer', 'confirmed', 'Maya soccer registration was successfully completed.'),
        32: ('Maya soccer weekend', 'pending', 'Maya soccer weekend is pending.'),
        64: ('soccer weekend', 'revoked', 'soccer weekend was revoked.'),
    }
    for day, (index, (_, _, body)) in enumerate(receipts.items(), start=10):
        emails[index].update(body=body, received_at=f'2026-09-{day}T12:00:00-04:00')
    def respond(client, **kwargs):
        memory = memory_sources_from_block(kwargs['messages'][0]['content'])
        indices = [n for n in range(65) if f'item-{n}' in memory]
        identity, status, body = receipts[indices[0]]
        payload = {'action_items': [{
            'task': rows[n]['task'], 'child': 'Maya', 'source_kind': 'memory',
            'item_id': f'item-{n}', 'source_email_id': f'original-{n}'} for n in indices],
            'already_handled': [{'identity_quote': identity, 'evidence_quote': body,
                'status': status, 'confidence': 'high', 'source_subject': 'Invitation',
                'source_email_num': 1}]}
        return SimpleNamespace(content=[SimpleNamespace(type='text', text=json.dumps(payload))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), emails, rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'}, injected=True)
    # This is the normal/graded caller's single final assembly. Re-finalizing
    # earlier changes the grouping key from Maya soccer to Maya soccer weekend
    # and silently loses the distinct pending record to the later revocation.
    assert [(r['identity_quote'], r['status']) for r in out['already_handled']] == [
        ('Maya soccer', 'confirmed'), ('Maya soccer weekend', 'pending'),
        ('soccer weekend', 'revoked')]
    final = od.finalize_one_brain_letter(out, [{'name': 'Maya'}], today_iso='2026-09-13')
    assert [(r['identity_quote'], r['status']) for r in final['already_handled']] == [
        ('Maya soccer weekend', 'pending'), ('soccer weekend', 'revoked')]
    assert {r['_stored_control_id'] for r in final['action_items']} == {f'item-{n}' for n in range(65)}


def test_deferred_gathered_checkpoint_cannot_reuse_finalized_result(monkeypatch):
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': [
        {'task': 'Bring form', 'child': 'Maya'},
        {'task': 'Bring form', 'child': 'Maya'}]}, prompts)
    checkpoint = Checkpoint()
    args = ({'email': 'parent@example.test'}, [{'name': 'Maya'}], [original()],
            '2026-09-13', object(), 'test-model', 'owner')
    finalized = od._brief_gathered(*args, one_brain=True, checkpoint_context=checkpoint)
    deferred = od._brief_gathered(*args, one_brain=True, checkpoint_context=checkpoint,
                                  defer_finalization=True)
    assert len(finalized['action_items']) == 1
    assert len(deferred['action_items']) == 2


def test_generated_original_does_not_loop_the_empty_error(monkeypatch):
    """A saved to-do whose ONLY stored original is our own generated mail
    (e.g. digest@dailynest.io) must be reviewed like a source-free
    obligation, not get stuck forever on the retryable empty-letter error.
    Before the fix, `_brief_gathered` silently returned None once
    `_writer_source_emails` filtered its only email away, and that None
    was read as writer failure on every retry."""
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': [{
        'task': 'Bring the form', 'child': 'Maya'}]}, prompts)
    generated = original(sender='digest@dailynest.io',
                         body='Your DailyNest briefing for today.')
    out, _ = run([saved(task='Bring the form', child_name='Maya')], [generated])
    assert out.get('error') != od.EMPTY_LETTER_RESCUE_ERROR
    assert out['_stored_recovery'] == 'reviewed'
    assert out['action_items'][0]['task'] == 'Bring the form'
    assert prompts
    assert all('digest@dailynest.io' not in prompt for prompt in prompts)


def test_generated_original_in_batch_marks_only_that_candidate_unavailable(monkeypatch):
    """A batch with one usable original and one DailyNest-generated original
    must keep reviewing the usable one in a single `_brief_gathered` call
    -- only the candidate whose sole original was filtered is marked
    unavailable, matching the existing 'original unavailable' contract."""
    from stored_letter_recovery import review_stored_candidates
    from oneshot_source_binding import build_registry
    email = original(body='Return the green form for Maya.')
    generated = original(gmail_id='generated-1', sender='digest@dailynest.io',
                         body='Your DailyNest briefing for today.')
    ref = build_registry([email], 'parent@example.test', mailbox_user_id='owner').entries[0].source_ref
    prompts = []
    writer(monkeypatch, {'source_groups': [{'source_ref': ref, 'action_items': [{
        'task': 'Return the green form', 'child': 'Maya',
        'source_evidence': {'identity': 'Return the green form for Maya'}}]}],
        'action_items': [{'task': 'Bring the blue form', 'child': 'Maya',
                          'source_kind': 'memory', 'item_id': 'blue-form',
                          'source_email_id': 'generated-1'}]}, prompts)
    rows = [saved(task='Green form', child_name='Maya'),
            saved(id='blue-form', task='Blue form', child_name='Maya',
                  source_email_id='generated-1')]
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), [email, generated], rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'},
        injected=True)
    assert len(prompts) == 1
    assert 'digest@dailynest.io' not in prompts[0]
    by_title = {row['task']: row for row in out['action_items']}
    assert not by_title['Return the green form'].get('_stored_original_unavailable')
    assert by_title['Return the green form']['source_email_id'] == 'original-1'
    assert by_title['Bring the blue form']['_stored_original_unavailable'] is True
    assert by_title['Bring the blue form']['_stored_control_id'] == 'blue-form'


def test_many_open_candidates_cap_writer_calls_and_log_drop(monkeypatch, capsys):
    """300 source-free candidates must never spend more than the house
    ceiling of writer calls, and the overflow must be logged, not
    silently dropped."""
    from stored_letter_recovery import review_stored_candidates
    prompts = []
    writer(monkeypatch, {'events': [], 'action_items': []}, prompts)
    rows = [saved(id=f'item-{n}', task=f'Obligation {n:03d}', child_name='Maya',
                  source_email_id='', source_mailbox_user_id=None) for n in range(300)]
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), [], rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'},
        injected=True)
    assert out['_stored_recovery'] == 'reviewed'
    assert len(prompts) <= od.MAX_BRIEF_CHUNKS
    captured = capsys.readouterr()
    assert '[stored-recovery] capped' in captured.out
    assert 'dropped=44' in captured.out


def test_gmail_fetch_cap_limits_live_reads_per_review(monkeypatch):
    """Live Gmail reads for stored originals within one review are capped
    at a named ceiling; candidates past it are treated as original-
    unavailable rather than fetched with no limit."""
    import auth
    import gmail_client
    from stored_letter_recovery import review_stored_candidates, MAX_ORIGINAL_FETCHES
    fetch_ids = []
    class Gmail:
        service = SimpleNamespace(_http=SimpleNamespace(timeout=None))
        def __init__(self, credentials):
            pass
        def _get_email_details(self, mid, include_source_parts=False):
            fetch_ids.append(mid)
            return dict(original(), id=mid, gmail_id=mid,
                       body=f'Original body for {mid}',
                       attachment_extraction_status='complete')
    monkeypatch.setattr(auth, 'get_user_credentials', lambda *a: object())
    monkeypatch.setattr(gmail_client, 'GmailClient', Gmail)
    prompts = []
    # A non-empty writer result on every chunk keeps this test isolated to
    # the fetch cap: an empty letter combined with any unavailable original
    # trips the separate "cannot verify a blank briefing" safety net below.
    writer(monkeypatch, {'events': [], 'action_items': [
        {'task': 'Bring a form', 'child': 'Maya'}]}, prompts)
    total = MAX_ORIGINAL_FETCHES + 6
    rows = [saved(id=f'item-{n}', task=f'Obligation {n:03d}', child_name='Maya',
                  source_email_id=f'orig-{n}') for n in range(total)]
    out, _ = review_stored_candidates(
        Store(), 'owner', empty(), [], rows, [], [{'name': 'Maya'}],
        '2026-09-13', object(), 'test-model', user={'email': 'parent@example.test'},
        injected=False)
    assert out['_stored_recovery'] == 'reviewed'
    assert len(fetch_ids) == MAX_ORIGINAL_FETCHES
    assert len(set(fetch_ids)) == MAX_ORIGINAL_FETCHES
    assert out['_stored_recovery_coverage']['originals_unavailable'] == 6
