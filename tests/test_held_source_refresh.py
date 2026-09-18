import held_source_refresh as h
O='owner'; M='mailbox'; E='event-1'
class DB:
 def __init__(self,row): self.row=row
 def get_pending_event(self,i): return self.row if i==E else None
 def get_action_item(self,i): return None
 def get_user(self,i): return {'id':i,'is_active':1,'household_id':'hh'} if i in (O,M) else None
 def fetch_household(self,_): return {'primary_user_id':O}
def cur(src=''):
 return {'event_id':E,'user_id':O,'title':'Game','description':'Field','child_name':'Casey','start_time':'2026-09-18 17:00','end_time':None,'all_day':0,'calendar_event_id':None,'school_calendar_key':None,'school_calendar_audience':None,'source_email_id':src,'source_mailbox_user_id':M if src else None}
def saved(title='Game'):
 return {'events':[{'event_id':E,'user_id':O,'title':title,'description':'Field','child':'Casey','date':'2026-09-18','time':'5:00 PM','end_time':None,'all_day':0,'calendar_event_id':None,'school_calendar_key':None,'school_calendar_audience':None,'_source_quote_proof':'verified'}]}
def html(): return '<table data-dn-briefing-id="event:event-1"><span aria-disabled="true" title="Original email unavailable">See email</span></table>'
def test_email_patch_and_existing_facts(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret'); out,st=h.patch(html(),owner_id=O,db=DB(cur('a'*32)),parsed=saved(), email_proof_verifier=lambda *_: True); assert st['patched']==1; assert '/email/item/event/event-1?' in out

def test_mismatch_and_wrong_owner_stay_inert(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret'); out,st=h.patch(html(),owner_id=O,db=DB(dict(cur('a'*32),user_id='other')),parsed=saved()); assert out==html(); assert st['patched']==0
 out,st=h.patch(html(),owner_id=O,db=DB(cur('a'*32)),parsed=saved('Changed')); assert out==html(); assert st['reasons']['non_source_facts_changed']==1

def test_calendar_needs_verified_callback():
 out,st=h.patch(html(),owner_id=O,db=DB(cur()),parsed=saved(),calendar_builder=lambda *_:'https://school.example/calendar'); assert st['patched']==1; assert 'school.example/calendar' in out

def test_existing_noninert_link_is_untouched(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret'); src='<table data-dn-briefing-id="event:event-1"><a href="https://dailynest.io/email/item/event/event-1">See email</a></table>'
 out,st=h.patch(src,owner_id=O,db=DB(cur('a'*32)),parsed=saved()); assert out==src and st['patched']==0
def test_legacy_id_without_reviewed_proof_stays_inert(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret')
 parsed={'events':[dict(saved()['events'][0], _source_quote_proof='')]}
 out,st=h.patch(html(),owner_id=O,db=DB(cur('a'*32)),parsed=parsed)
 assert out==html() and st['patched']==0
def test_duplicate_identity_only_first_structural_row_can_patch(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret')
 src=(html() + html().replace('event:event-1','event:event-1'))
 out,st=h.patch(src,owner_id=O,db=DB(cur('a'*32)),parsed=saved(),email_proof_verifier=lambda *_: True)
 assert st['patched']==0 and st['reasons']['duplicate_identity']==2
def test_nested_structural_regions_do_not_cross_patch(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret')
 src=('<table data-dn-briefing-id="event:event-1"><tr><td>'
      '<div data-dn-briefing-id="event:event-1"><span aria-disabled="true" '
      'title="Original email unavailable">See email</span></div></td></tr></table>'
      '<span aria-disabled="true" title="Original email unavailable">See email</span>')
 out,st=h.patch(src,owner_id=O,db=DB(cur('a'*32)),parsed=saved(),email_proof_verifier=lambda *_:True)
 assert st['patched']==0
 assert out==src

def test_actual_parked_shape_uses_visible_facts_only(monkeypatch):
 monkeypatch.setenv('SECRET_KEY','secret')
 parked={'events':[{'event_id':E,'title':'Game','description':'Field','child':'Casey','date':'2026-09-18','time':'5:00 PM','source_kind':'email'}]}
 out,st=h.patch(html(),owner_id=O,db=DB(cur('a'*32)),parsed=parked,email_proof_verifier=lambda *_:True)
 assert st['patched']==1 and '/email/item/event/event-1?' in out
