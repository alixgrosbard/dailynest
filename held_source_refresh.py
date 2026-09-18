"""Conservative source-only patching for unreleased parked letters."""
import hashlib
import html
import re
from urllib.parse import urlsplit
from source_email_links import authorized_mailbox, native_gmail_id, owned_source_row, signed_item_email_url

_TAG = re.compile(r'<(?P<close>/)?(?P<tag>table|div)\b(?P<attrs>[^>]*)>', re.I|re.S)
_ID = re.compile(r'\bdata-dn-briefing-id\s*=\s*["\']((?:event|action):[^"\']+)["\']', re.I)
_INERT = re.compile(r'<span\b(?=[^>]*aria-disabled=["\']true["\'])(?=[^>]*title=["\']Original email unavailable["\'])[^>]*>\s*See email\s*</span>', re.I|re.S)

def _s(v): return str(v or '').strip()
def _d(v): return _s(v)[:16]
def _id(kind,row): return _s(row.get('event_id') if kind=='event' else row.get('_action_id') or row.get('item_id'))
def _rows(parsed):
    for r in parsed.get('events') or []:
        if isinstance(r,dict): yield 'event',r
    for r in parsed.get('action_items') or []:
        if isinstance(r,dict): yield 'action',r

def _regions(text):
    tags=list(_TAG.finditer(text)); out=[]
    for i,m in enumerate(tags):
        if m.group('close'): continue
        ident=_ID.search(m.group('attrs'))
        if not ident: continue
        depth=1; end=None
        for n in tags[i+1:]:
            if n.group('tag').lower()!=m.group('tag').lower(): continue
            if n.group('close'): depth-=1
            else: depth+=1
            if depth==0: end=n; break
        if end is None: continue
        out.append((m.start(),end.end(),m.end(),end.start(),ident.group(1)))
    return out

def _facts(kind,saved,current):
    fields=(('title','title'),('description','description'),('child','child_name'),('date','start_time'),('end_time','end_time'),('all_day','all_day'),('calendar_event_id','calendar_event_id'),('school_calendar_key','school_calendar_key'),('school_calendar_audience','school_calendar_audience'),('user_id','user_id')) if kind=='event' else (('task','task'),('title','title'),('description','description'),('child','child_name'),('deadline','deadline'),('urgency','urgency'),('done','done'),('user_id','user_id'))
    for a,b in fields:
        if a not in saved or b not in current:return False
        x,y=(_d(saved[a]),_d(current[b])) if a=='date' else (saved[a],current[b])
        if isinstance(x,(dict,list)) or isinstance(y,(dict,list)):x,y=repr(x),repr(y)
        else:x,y=' '.join(_s(x).split()),' '.join(_s(y).split())
        if x!=y:return False
    return True

def _safe_url(v,base,*,trusted_external=False):
    try:
        p=urlsplit(_s(v)); expected=(urlsplit(base).hostname or '').lower(); host=(p.hostname or '').lower()
        return p.scheme=='https' and bool(host) and not p.username and not p.password and p.port in (None,443) and (trusted_external or host==expected) and len(_s(v))<=12000
    except ValueError:return False

def patch(html_text, *, owner_id, db, parsed, base_url='https://dailynest.io', calendar_builder=None, email_proof_verifier=None):
    original=str(html_text or ''); rows=list(_regions(original)); by={}; duplicate_saved=set(); stats={'patched':0,'unchanged':0,'reasons':{}}
    for kind,row in _rows(parsed or {}):
        key=(kind,_id(kind,row))
        if not key[1]: continue
        if key in by: duplicate_saved.add(key)
        by[key]=row
    identities=[x[4] for x in rows]; duplicate_html={x for x in identities if identities.count(x)>1}
    replacements=[]
    for start,end,body_start,body_end,identity in rows:
        kind,item=identity.split(':',1); key=(kind,item); body=original[body_start:body_end]; inert=_INERT.search(body)
        if identity in duplicate_html or key in duplicate_saved:
            stats['unchanged']+=1; stats['reasons']['duplicate_identity']=stats['reasons'].get('duplicate_identity',0)+1; continue
        if not inert: continue
        saved=by.get(key); current=owned_source_row(db,owner_id,kind,item); url=''; reason=''
        if not saved or not current or current.get('user_id')!=owner_id: reason='missing_or_foreign_row'
        elif not _facts(kind,saved,current): reason='non_source_facts_changed'
        else:
            source=_s(current.get('source_email_id')); mailbox=_s(current.get('source_mailbox_user_id')); proven=False
            if email_proof_verifier and native_gmail_id(source) and mailbox:
                try: proven=bool(email_proof_verifier(owner_id,kind,item,current,saved,source,mailbox))
                except Exception: proven=False
            if proven and authorized_mailbox(db,owner_id,mailbox): url=signed_item_email_url(base_url,owner_id,kind,item,source)
            if not url and calendar_builder:
                try:url=calendar_builder(owner_id,kind,item,current,saved) or ''
                except Exception:url=''
            if not _safe_url(url,base_url,trusted_external=bool(calendar_builder and not source)):
                url=''; reason='verified_source_unavailable'
        if not url:
            stats['unchanged']+=1; stats['reasons'][reason or 'unchanged']=stats['reasons'].get(reason or 'unchanged',0)+1; continue
        label='See source' if (calendar_builder and not source) else 'See email'
        replacements.append((body_start+inert.start(),body_start+inert.end(),'<a href="'+html.escape(url,quote=True)+'" class="dn-quiet-link">'+label+'</a>'))
        stats['patched']+=1
    out=original
    for a,b,repl in reversed(replacements): out=out[:a]+repl+out[b:]
    stats['sha256']=hashlib.sha256(out.encode()).hexdigest(); return out,stats
