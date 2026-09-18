"""Conservative source-only patching for unreleased parked letters."""
import hashlib
import html
import re
from urllib.parse import urlsplit
from source_email_links import authorized_mailbox, native_gmail_id, owned_source_row, signed_item_email_url

_ROW = re.compile(r'(?P<open><(?:table|div)\b[^>]*data-dn-briefing-id=["\'](?P<id>(?:event|action):[^"\']+)["\'][^>]*>)(?P<body>.*?)(?=<(?:table|div)\b[^>]*data-dn-briefing-id=|\Z)', re.I|re.S)
_INERT = re.compile(r'<span\b(?=[^>]*aria-disabled=["\']true["\'])(?=[^>]*title=["\']Original email unavailable["\'])[^>]*>\s*See email\s*</span>', re.I|re.S)

def _s(v): return str(v or '').strip()
def _d(v): return _s(v)[:16]
def _id(kind,row): return _s(row.get('event_id') if kind=='event' else row.get('_action_id') or row.get('item_id'))
def _rows(parsed):
    for r in parsed.get('events') or []:
        if isinstance(r,dict): yield 'event',r
    for r in parsed.get('action_items') or []:
        if isinstance(r,dict): yield 'action',r

def _facts(kind,saved,current):
    fields=(('title','title'),('description','description'),('child','child_name'),('date','start_time'),('end_time','end_time'),('all_day','all_day'),('calendar_event_id','calendar_event_id'),('school_calendar_key','school_calendar_key'),('school_calendar_audience','school_calendar_audience'),('user_id','user_id')) if kind=='event' else (('task','task'),('title','title'),('description','description'),('child','child_name'),('deadline','deadline'),('urgency','urgency'),('done','done'),('user_id','user_id'))
    for a,b in fields:
        if a not in saved or b not in current: return False
        x,y=(_d(saved[a]),_d(current[b])) if a=='date' else (saved[a],current[b])
        if isinstance(x,(dict,list)) or isinstance(y,(dict,list)): x,y=repr(x),repr(y)
        else: x,y=' '.join(_s(x).split()),' '.join(_s(y).split())
        if x!=y:return False
    return True

def _safe_url(v, base, *, trusted_external=False):
    try:
        p=urlsplit(_s(v)); expected=(urlsplit(base).hostname or '').lower(); host=(p.hostname or '').lower()
        return (p.scheme=='https' and bool(host) and not p.username
                and not p.password and p.port in (None,443)
                and (trusted_external or host == expected)
                and len(_s(v))<=12000)
    except ValueError:return False

def patch(html_text, *, owner_id, db, parsed, base_url='https://dailynest.io', calendar_builder=None, email_proof_verifier=None):
    original=str(html_text or ''); by={(k,_id(k,r)):r for k,r in _rows(parsed or {}) if _id(k,r)}; seen=set(); stats={'patched':0,'unchanged':0,'reasons':{}}
    def one(m):
        kind,item=m.group('id').split(':',1); identity=m.group('id'); body=m.group('body'); inert=_INERT.search(body)
        if identity in seen:
            stats['unchanged']+=1; stats['reasons']['duplicate_identity']=stats['reasons'].get('duplicate_identity',0)+1; return m.group(0)
        seen.add(identity)
        if not inert:return m.group(0)
        saved=by.get((kind,item)); current=owned_source_row(db,owner_id,kind,item); url=''; reason=''
        if not saved or not current or current.get('user_id')!=owner_id: reason='missing_or_foreign_row'
        elif not _facts(kind,saved,current): reason='non_source_facts_changed'
        else:
            # A native ID plus mailbox ownership is only an access capability,
            # not proof that this message supports this item. JSON parked rows
            # cannot retain the process-local proof object, so email refresh
            # stays disabled unless an independent verifier is supplied.
            source=_s(current.get('source_email_id')); mailbox=_s(current.get('source_mailbox_user_id'))
            proven = False
            if email_proof_verifier and native_gmail_id(source) and mailbox:
                try:
                    proven = bool(email_proof_verifier(
                        owner_id, kind, item, current, saved, source, mailbox))
                except Exception:
                    proven = False
            if (proven and authorized_mailbox(db,owner_id,mailbox)):
                url=signed_item_email_url(base_url,owner_id,kind,item,source)
            if not url and calendar_builder:
                try:url=calendar_builder(owner_id,kind,item,current,saved) or ''
                except Exception:url=''
            if not _safe_url(url,base_url, trusted_external=bool(calendar_builder and not source)):
                url=''; reason='verified_source_unavailable'
        if not url:
            stats['unchanged']+=1; stats['reasons'][reason or 'unchanged']=stats['reasons'].get(reason or 'unchanged',0)+1; return m.group(0)
        stats['patched']+=1
        label = 'See source' if (calendar_builder and not source) else 'See email'
        replacement = '<a href="' + html.escape(url, quote=True) + '" class="dn-quiet-link">' + label + '</a>'
        return m.group('open')+body[:inert.start()]+replacement+body[inert.end():]
    out=_ROW.sub(one,original); stats['sha256']=hashlib.sha256(out.encode()).hexdigest(); return out,stats
