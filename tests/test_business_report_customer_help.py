"""Small persistent founder help queue without changing customer sends."""
from datetime import datetime, timezone

NOW = datetime(2026, 10, 31, 13, tzinfo=timezone.utc)


def tracker_rows():
    def row(name, **changes):
        value = {'user_id':f'private-id-{name}', 'customer_name':name,
                 'email':f'{name.lower()}@example.com',
                 'service': {'eligible_for_outreach':True, 'billing_entitled_in_app':True,
                             'active':True}, 'connection':{'state':'tokens_present_access_unknown'},
                 'help':{'priority':'review','due_at':'2026-10-30','reason':'Past estimate'},
                 'next_plan':{'hold_reason':None}, 'deadline':{'date':'2026-10-30','source':'signup_estimate'}}
        value.update(changes)
        return value
    return [row('Urgent', connection={'state':'reauth_required'},
                help={'priority':'urgent','due_at':'2026-10-20','reason':'Connection help'}),
            row('Final', next_plan={'hold_reason':'personal_help_needed'}),
            row('Receipt', next_plan={'hold_reason':'send_needs_review'}),
            row('PaidInactive', service={'eligible_for_outreach':False,'billing_entitled_in_app':True,'active':False},
                help={'priority':'urgent','due_at':'2026-10-21','reason':'Connection help'},
                connection={'state':'reauth_required'}),
            row('JustEstimate'),
            row('Inactive', service={'eligible_for_outreach':False,'billing_entitled_in_app':False,'active':False})]


def test_founder_help_keeps_actionable_accounts_and_no_inactive_dump(monkeypatch):
    import business_report as br
    import gmail_renewal_customer_tracker as tracker
    monkeypatch.setattr(tracker, 'build_customer_tracker', lambda db, **kw: {'rows': tracker_rows()})
    queue = br._renewal_customer_help(object(), NOW)
    assert queue['status'] == 'available'
    assert {r['customer_name'] for r in queue['items']} == {'Urgent','Final','Receipt','PaidInactive'}
    lines = ' '.join(br._renewal_customer_help_lines(queue))
    assert 'Urgent' in lines and 'PaidInactive' in lines
    assert 'JustEstimate' not in lines and 'private-id-' not in lines
    assert 'estimated date does not prove Gmail stopped' in lines
    assert 'inactive' in lines.lower() and 'coverage' in lines.lower()


def test_founder_help_is_unchanged_on_weekend_and_never_uses_due_today(monkeypatch):
    import business_report as br
    import gmail_renewal_customer_tracker as tracker
    seen = []
    def build(db, **kwargs):
        seen.append(kwargs)
        return {'rows': tracker_rows()}
    monkeypatch.setattr(tracker, 'build_customer_tracker', build)
    saturday = br._renewal_customer_help(object(), NOW)
    sunday = br._renewal_customer_help(object(), NOW.replace(day=1, month=11))
    assert saturday['items'] == sunday['items']
    assert all('target_day' not in call for call in seen)


def test_founder_help_failure_is_explicit_not_all_clear(monkeypatch):
    import business_report as br
    import gmail_renewal_customer_tracker as tracker
    def broken(db, **kwargs):
        raise RuntimeError('SECRET')
    monkeypatch.setattr(tracker, 'build_customer_tracker', broken)
    queue = br._renewal_customer_help(object(), NOW)
    assert queue == {'status':'unavailable','items':[]}
    text = ' '.join(br._renewal_customer_help_lines(queue))
    assert "couldn't check" in text and 'SECRET' not in text


def test_report_help_is_capped_and_escaped_and_existing_sections_stay():
    import business_report as br
    queue = {'status':'available','items':tracker_rows()[:4] * 4}
    lines = br._renewal_customer_help_lines(queue)
    assert len(lines) <= 9
    assert 'more' in ' '.join(lines)
    risk = {'status':'available','items':[], 'customer_help':queue}
    combined = br._renewal_risk_lines(risk)
    assert combined[0].startswith('Gmail access watch:')
    assert 'Personal Gmail help:' in ' '.join(combined)
    _, html, text = br._render({'report_date':'2026-10-30'}, {}, {},
        renewal_plan={'status':'available','target_day':'2026-11-01','items':[]},
        renewal_yesterday={'status':'available','target_day':'2026-10-30','items':[]},
        renewal_risk={'status':'available','items':[], 'customer_help':{'status':'available','items':[
            dict(tracker_rows()[0], customer_name='<script>private</script>')]}})
    assert '&lt;script&gt;private&lt;/script&gt;' in html
    assert '<script>private</script>' not in html
    assert 'Tomorrow (2026-11-01)' in text and 'Gmail access watch:' in text
    assert 'Personal Gmail help:' in text


def test_standard_report_evidence_collects_help_once_in_shared_risk_payload(monkeypatch):
    import business_report as br
    calls = []
    monkeypatch.setattr(br, '_renewal_risk_roster', lambda db, now: {'status':'available','items':[]})
    def help_queue(db, now):
        calls.append(now)
        return {'status':'available','items':[]}
    monkeypatch.setattr(br, '_renewal_customer_help', help_queue)
    evidence = br.gather_report_evidence(object(), now=NOW, data={'report_date':'2026-10-30'},
        quality={}, decisions={}, trends={}, work={}, fix_check={}, letter_changes={},
        editor={}, standard={}, coverage={}, renewal_plan={}, renewal_yesterday={})
    assert calls == [NOW]
    assert evidence['renewal_risk']['customer_help'] == {'status':'available','items':[]}


def test_help_survives_old_risk_roster_read_failure():
    import business_report as br
    row = {'customer_name':'Still needs help','email':'help@example.com',
           'action':'Gmail requires reconnection; offer personal help now.'}
    lines = br._renewal_risk_lines({'status':'unavailable', 'items':[],
                'customer_help':{'status':'available','items':[row]}})
    assert "couldn't check all continuing accounts" in lines[0]
    assert 'Still needs help' in ' '.join(lines)


def test_cached_morning_note_uses_fresh_help_without_a_separate_email(monkeypatch):
    import app_state
    import business_report as br
    import morning_note as mn
    evidence = {'data': {'report_date':'2026-10-30'}, 'renewal_plan': {'status':'available',
        'target_day':'2026-11-01','items':[]}, 'renewal_yesterday': {'status':'available',
        'target_day':'2026-10-30','items':[]}, 'renewal_risk': {'status':'available','items':[],
        'customer_help': {'status':'available','items':[{'customer_name':'Fresh Help',
            'email':'help@example.com','action':'Gmail requires reconnection; offer personal help now.'}]}}}
    monkeypatch.setattr(br,'gather_report_evidence',lambda *a,**kw:evidence)
    monkeypatch.setattr(app_state,'get_json',lambda *a,**kw:{'report_date':'2026-10-30',
        'subject':'Saved note','opening':'Saved prose.','problems':[],
        'renewal_lines':['Old help list']})
    subject, html, text = mn.build_morning_note(object(), now=NOW)
    assert subject == 'Saved note'
    assert html.count('Personal Gmail help:') == 1
    assert text.count('Personal Gmail help:') == 1
    assert 'Fresh Help' in html and 'Old help list' not in html
