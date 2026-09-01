"""Camp link reader — fetch the schedule/guide content that camp emails
link to (rather than attach), so the parser can extract dates + packing.

Slice 1 builds this in pure, dependency-injected pieces (no real network
in tests):
  - classify_link(url): route a candidate URL → fetch-as-file / fetch-as-
    text / skip, rewriting known viewer hosts to their direct/exportable
    form. Grounded in the real hosts seen in CampEmails/ (Constant Contact,
    Google Docs, Campspot, CampInTouch portals) + the Drive/Dropbox/OneDrive
    cases from external review.
  - (next) is_safe_url(), fetch(), blob→text routing, ranking, instrumentation.

Everything fails open: a bad/unsupported link never drops the email.
"""
import re
import io
import os
import socket
import time
import ipaddress
import html as _htmllib
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode, urljoin

MAX_BYTES = 15 * 1024 * 1024     # cap on bytes actually read from a fetch
MAX_PDF_PAGES = 50               # guard against decompression-heavy PDFs
MAX_EXTRACT_CHARS = 60_000       # generous for a full-summer camp guide
FETCH_TIMEOUT = 10
MAX_REDIRECTS = 3


# Hosts that render content only via client-side JS — a plain fetch gets a
# shell, not the document. Logged as viewer_unsupported so we can measure
# how often camps actually use them before investing in per-viewer scraping.
_VIEWER_HOSTS = ('issuu.com', 'flipsnack.com', 'canva.com', 'joomag.com',
                 'paperturn-view.com', 'yumpu.com')

# Auth-gated parent portals — fetching returns a login page, not content.
_PORTAL_HOST_MARKERS = ('campintouch.com', 'campminder.com', 'campwise.com',
                        'ultracamp.com', 'myactivecommunity', 'daysmart')

# Extensions we treat as decoration/tracking, never content (the link case).
# Real schedule images arrive as attachments and are handled there.
_ASSET_EXT = ('.gif', '.svg', '.ico', '.css', '.js', '.woff', '.woff2', '.eot')

# Direct-download document/image extensions we can extract.
_FILE_EXT = ('.pdf', '.ics', '.docx', '.xlsx', '.doc', '.xls',
             '.png', '.jpg', '.jpeg', '.webp')

_GDOC_DOC_RE = re.compile(r'/document/d/([a-zA-Z0-9_-]+)')
_GSHEET_RE = re.compile(r'/spreadsheets/d/([a-zA-Z0-9_-]+)')
_GDRIVE_FILE_RE = re.compile(r'/file/d/([a-zA-Z0-9_-]+)')


def _path_ext(path: str) -> str:
    last = path.rsplit('/', 1)[-1].lower()
    if '.' in last:
        return '.' + last.rsplit('.', 1)[-1]
    return ''


def classify_link(url: str):
    """Return (kind, fetch_url, reason).

    kind:   'file' (fetch bytes → detect type → extractor)
            'text' (fetch + treat body as text: Google Docs export / web page)
            'skip' (do not fetch)
    fetch_url: the URL to fetch (rewritten where needed), or None when skipped.
    reason:  stable label for outcome instrumentation.
    """
    if not url:
        return ('skip', None, 'empty')
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme not in ('http', 'https'):
        return ('skip', None, 'non_web')

    host = parsed.netloc.lower()
    path = parsed.path or ''
    ext = _path_ext(path)

    # Decoration / tracking assets.
    if ext in _ASSET_EXT:
        return ('skip', None, 'asset')

    # Auth-gated portals (login pages / known portal hosts).
    if '/login' in path.lower() or any(m in host for m in _PORTAL_HOST_MARKERS):
        return ('skip', None, 'portal_unsupported')

    # JS-only viewers.
    if any(v in host for v in _VIEWER_HOSTS):
        return ('skip', None, 'viewer_unsupported')

    # Google Docs / Sheets / Slides → export to clean text/csv/pdf.
    if 'docs.google.com' in host:
        m = _GDOC_DOC_RE.search(path)
        if m:
            return ('text',
                    f'https://docs.google.com/document/d/{m.group(1)}/export?format=txt',
                    'gdoc')
        m = _GSHEET_RE.search(path)
        if m:
            return ('text',
                    f'https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv',
                    'gsheet')
        # presentations / unknown docs google paths → try pdf export as a file
        m = re.search(r'/presentation/d/([a-zA-Z0-9_-]+)', path)
        if m:
            return ('file',
                    f'https://docs.google.com/presentation/d/{m.group(1)}/export/pdf',
                    'gslides')

    # Google Drive file viewer → direct download.
    if 'drive.google.com' in host:
        m = _GDRIVE_FILE_RE.search(path)
        if m:
            return ('file',
                    f'https://drive.google.com/uc?export=download&id={m.group(1)}',
                    'gdrive')

    # Dropbox share → direct download (dl=1).
    if 'dropbox.com' in host:
        q = dict(parse_qsl(parsed.query))
        q['dl'] = '1'
        rewritten = urlunparse(parsed._replace(query=urlencode(q)))
        return ('file', rewritten, 'dropbox')

    # OneDrive / SharePoint share → download form (best effort).
    if '1drv.ms' in host or 'onedrive.live.com' in host or 'sharepoint.com' in host:
        q = dict(parse_qsl(parsed.query))
        q['download'] = '1'
        rewritten = urlunparse(parsed._replace(query=urlencode(q)))
        return ('file', rewritten, 'onedrive')

    # Direct document/image file by extension (query string ignored).
    if ext in _FILE_EXT:
        return ('file', url, 'direct_file')

    # Anything else guide-ish: fetch as a web page and extract visible text.
    # (Redirects e.g. Constant Contact rs6.net are followed by the fetcher,
    # which detects the FINAL content-type and routes by that, not by this
    # hint.)
    return ('text', url, 'web_page')


# ===================== SSRF guard =====================================

def _ip_is_public(ip_str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def is_safe_url(url, resolver=socket.gethostbyname) -> bool:
    """HTTPS-only, and the host must resolve to a PUBLIC IP. Blocks SSRF to
    localhost / private ranges / cloud-metadata (169.254.169.254). The
    fetcher re-runs this at every redirect hop. `resolver` is injected so
    tests need no real DNS."""
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme.lower() != 'https':
        return False
    host = p.hostname
    if not host:
        return False
    try:
        ip = resolver(host)
    except Exception:
        return False
    return _ip_is_public(ip)


def read_capped(fileobj, cap=MAX_BYTES):
    """Read at most `cap` bytes from a stream (reads cap+1 to detect
    overflow), so a lying/absent Content-Length can't make us download a
    huge file. Returns (bytes, over_cap_bool)."""
    data = fileobj.read(cap + 1)
    if not data:
        return (b'', False)
    if len(data) > cap:
        return (data, True)
    return (data, False)


# ===================== blob -> text ===================================

def _extract_pdf_capped(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw))
        chunks = []
        for page in reader.pages[:MAX_PDF_PAGES]:
            try:
                t = (page.extract_text() or '').strip()
            except Exception:
                t = ''
            if t:
                chunks.append(t)
        return '\n\n'.join(chunks)[:MAX_EXTRACT_CHARS]
    except Exception:
        return ''


def _extract_docx(raw: bytes) -> str:
    try:
        from docx import Document
        doc = Document(io.BytesIO(raw))
        parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if cells:
                    parts.append(' | '.join(cells))
        return '\n'.join(parts)[:MAX_EXTRACT_CHARS]
    except Exception:
        return ''


def _extract_xlsx(raw: bytes) -> str:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
        out = []
        for ws in wb.worksheets:
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 100:
                    break
                cells = [str(c) for c in row if c is not None]
                if cells:
                    out.append(' | '.join(cells))
        return '\n'.join(out)[:MAX_EXTRACT_CHARS]
    except Exception:
        return ''


def _extract_image(raw: bytes) -> str:
    try:
        import pytesseract
        from PIL import Image
        return (pytesseract.image_to_string(Image.open(io.BytesIO(raw))) or '')[:MAX_EXTRACT_CHARS]
    except Exception:
        return ''


def _html_to_text(html: str) -> str:
    s = re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>', ' ', html)
    s = re.sub(r'(?s)<[^>]+>', ' ', s)
    s = _htmllib.unescape(s)
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r'\n\s*\n+', '\n', s)
    return s.strip()[:MAX_EXTRACT_CHARS]


def extract_from_blob(raw: bytes, content_type: str = '', url: str = '') -> str:
    """Route fetched bytes to the right extractor by content-type (with a
    URL-extension and %PDF magic-byte fallback). Reuses the same libraries
    as the Gmail attachment path. Fails open (returns '') on anything bad —
    never raises, never drops the email."""
    if not raw:
        return ''
    ct = (content_type or '').lower()
    ext = _path_ext(urlparse(url).path) if url else ''
    try:
        if 'pdf' in ct or ext == '.pdf' or raw[:5] == b'%PDF-':
            return _extract_pdf_capped(raw)
        if 'calendar' in ct or ext == '.ics' or raw[:15].upper().startswith(b'BEGIN:VCALENDAR'):
            from ics_parser import parse_ics_to_prose
            return parse_ics_to_prose(raw.decode('utf-8', 'ignore'))[:MAX_EXTRACT_CHARS]
        if 'wordprocessingml' in ct or ext == '.docx':
            return _extract_docx(raw)
        if 'csv' in ct or ext == '.csv':
            return raw.decode('utf-8', 'ignore')[:MAX_EXTRACT_CHARS]
        if 'spreadsheetml' in ct or ext == '.xlsx':
            return _extract_xlsx(raw)
        if ct.startswith('image/') or ext in ('.png', '.jpg', '.jpeg', '.webp'):
            return _extract_image(raw)
        if 'html' in ct:
            return _html_to_text(raw.decode('utf-8', 'ignore'))
        if ct.startswith('text/') or ext == '.txt':
            return raw.decode('utf-8', 'ignore')[:MAX_EXTRACT_CHARS]
        # Unknown content-type: best-effort decode as text.
        return raw.decode('utf-8', 'ignore')[:MAX_EXTRACT_CHARS]
    except Exception:
        return ''


# ===================== safe fetch =====================================

def _header(headers, name):
    name = name.lower()
    for k, v in (headers or {}).items():
        if str(k).lower() == name:
            return v
    return None


def fetch_content(url, *, http_get, resolver=socket.gethostbyname,
                  max_redirects=MAX_REDIRECTS):
    """Fetch `url` safely. SSRF-validates the host at EVERY hop, follows up
    to max_redirects manually (no auto-redirect), and caps bytes actually
    read (a lying Content-Length can't make us download a huge file).
    `http_get(url) -> (status, headers, fileobj)` is injected (a single GET,
    no redirect following) so tests need no network.
    Returns (content_type|None, bytes|None, outcome)."""
    current = url
    for _hop in range(max_redirects + 1):
        if not is_safe_url(current, resolver=resolver):
            return (None, None, 'ssrf_rejected')
        try:
            status, headers, body = http_get(current)
        except Exception:
            return (None, None, 'fetch_error')
        if status in (301, 302, 303, 307, 308):
            loc = _header(headers, 'Location')
            if not loc:
                return (None, None, 'redirect_no_location')
            current = urljoin(current, loc)
            continue
        if status != 200:
            return (None, None, f'http_{status}')
        ct = _header(headers, 'Content-Type') or ''
        try:
            data, over = read_capped(body, MAX_BYTES)
        except Exception:
            return (None, None, 'read_error')
        if over:
            return (None, None, 'oversize')
        return (ct, data, 'fetched')
    return (None, None, 'redirect_limit')


# ===================== link ranking ===================================

_GUIDE_HINTS = ('guide', 'schedule', 'calendar', 'packing', 'pack', 'handbook',
                'parent', 'theme', 'itinerary', 'what to bring', 'what to pack',
                'view', 'download', 'info', 'details', 'forms', 'registration',
                'letter', 'policy', 'newsletter', 'here', 'click', 'read')
_OFFTOPIC = ('unsubscribe', 'manage preferences', 'update profile', 'privacy',
             'data notice', 'facebook', 'twitter', 'instagram', 'linkedin',
             'youtube', 'tiktok', 'pinterest', 'shop', 'store', 'donate',
             'careers', 'refer a friend', 'next summer', 'next year',
             'corporate', 'gift card', 'view in browser', 'forward to a friend')
_ANCHOR_RE = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_ALT_RE = re.compile(r'alt=["\']([^"\']*)["\']', re.I)


def select_candidate_links(html, sender='', subject='', max_links=8):
    """Rank the links worth checking for dates. PRINCIPLE: check every
    content link for dates of any kind — do NOT drop a link because its
    label isn't 'schedule-y' (a 'Parent Handbook' link held the camp's
    Opening/Visiting/Closing dates while the body had none). So this
    includes every fetchable link, ranking the most-guide-like first but
    not excluding the rest; it only drops genuine non-content (unsubscribe,
    social, shop, tracking pixels, mailto/tel). Reads anchor text AND
    <img alt> (camp CTAs are often image buttons). Dedupes by the resolved
    fetch target (the same Google Doc linked N times counts once). The cap
    is a safety/cost bound, set high enough to cover real camp emails after
    dedup."""
    scored = []
    seen = set()
    idx = 0
    for href, inner in _ANCHOR_RE.findall(html or ''):
        idx += 1
        alt = ' '.join(_ALT_RE.findall(inner))
        txt = re.sub(r'<[^>]+>', ' ', inner)
        ctx = (txt + ' ' + alt).lower()
        if any(bad in ctx for bad in _OFFTOPIC):
            continue
        kind, fetch_url, reason = classify_link(href)
        if kind == 'skip' and reason in ('asset', 'non_web', 'empty'):
            continue
        key = fetch_url or href
        if key in seen:
            continue
        seen.add(key)
        score = 0
        if any(h in ctx for h in _GUIDE_HINTS):
            score += 3
        if reason in ('gdoc', 'gsheet', 'gdrive', 'dropbox', 'onedrive',
                      'direct_file', 'gslides'):
            score += 2
        scored.append((score, idx, href))
    # highest score first; stable by original order on ties
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [h for _s, _i, h in scored[:max_links]]


# ===================== orchestrator (camp-gated) ======================

# 2026-09-01: `packing`, `drop-off` and `pick-up` were REMOVED from this
# list. They are shipping words, not camp words -- they are why a Wayfair
# "FedEx return pickup" and a Pottery Barn delivery notice both read as
# camp mail and cost eight web fetches each inside a live letter build.
# `packing list` stays: that phrase really is a camp artifact.
_CAMP_RE = re.compile(
    r'\b(camps?|day\s*camp|sleepaway|parent\s+guide|packing\s+list|'
    r'theme\s+day|visiting\s+day|color\s+war|campers?|counselors?|'
    r'cabin|bunk|session\s+dates?|bunk\s+assignment|'
    r'cabin\s+assignment|camper\s+guide)\b', re.I)


_SENDER_DISPLAY_CAMP_RE = re.compile(
    r'\b(day\s*camp|sleep-?away|camp(?!aign|us)\w*)\b', re.I)


# School words strong enough to stand on their own in a SENDER or SUBJECT.
# Deliberately institutional: a retailer does not put "PTA" or "principal"
# in its from-line. "school" alone is fine here because it is being read
# off the sender or the subject, never the body -- "back to school sale"
# in a Gap blast never reaches this test.
# NOTE: `back-to-school` is deliberately ABSENT. It is a retail phrase
# before it is a school one -- with it in this list, Kohl's, Hibbett and
# a lesson-plan shop all sailed straight through the tightened gate on
# 2026-09-01 and pulled 5,510 / 8,491 / 11,728 characters apiece.
# `ISD`/`USD`/`CISD` are IN, because a US district's own newsletter
# ("McKinney ISD Weekly Communication") was being refused -- the exact
# mail this reader exists for.
_SCHOOL_RE = re.compile(
    r'\b(school|schools|isd|usd|cisd|cusd|psd|pta|pto|principal|'
    r'headmaster|head\s+of\s+school|'
    r'classroom|kindergarten|pre-?k|preschool|elementary|middle\s+school|'
    r'high\s+school|academy|montessori|district|superintendent|'
    r'first\s+day|parent\s+teacher|report\s+card|'
    r'dismissal|early\s+release|homeroom)\b', re.I)


# A subject may be trusted, but not when it is plainly selling something.
# "Back-to-School Sale" contains the word school and is a Kohl's blast.
# Applied ONLY on the subject path -- a real school's own address is
# still trusted even if it is running a fundraiser.
_COMMERCE_SUBJECT_RE = re.compile(
    r'(\bsale\b|\bsavings\b|\bdeals?\b|\bshop\b|\bcoupon\b|\bpromo\b|'
    r'\bclearance\b|\bfor\s+free\b|\bfree\s+shipping\b|\border\b|'
    r'\d{1,3}%\s*off|\bbuy\b|\bcart\b|\bends\s+(tonight|today|soon)\b)',
    re.I)


# Substrings that mark a SENDER DOMAIN as a school's own mail server.
# Substring, not whole word, because a district domain is one run-on
# token: mckinneyisd.net, friscoisd.org, lisd.net. The cost of a false
# positive here is one followed link, so the bar is deliberately low.
_SCHOOL_DOMAIN_HINTS = (
    'school', 'academy', 'district', 'elementary', 'montessori',
    'isd', 'usd', 'k12', 'edu',
)


# Our own mail. We send these; re-reading the pages linked in our own past
# briefings is pure waste, and it is invisible to every marketing test
# because digest@dailynest.io is obviously not a retailer.
_OWN_SENDER_DOMAINS = ('dailynest.io',)


# The signal sources trusted enough to spend web fetches on. Body text is
# NOT among them, on purpose -- see _trusted_signal_only().
_TRUSTED_SIGNALS = ('platform', 'domain', 'display', 'school', 'subject')


def _camp_signal_source(sender, subject, body_text):
    """WHERE the school/camp signal came from, strongest first:
    'platform', 'domain', 'display', 'school', 'subject', 'text', or None.

    Split out 2026-09-01 so the link reader can tell a real camp from a
    retailer that merely used the word, then widened the same day to cover
    SCHOOL (there was no school branch at all -- the reader was camp-only)
    and to separate a SUBJECT match from a body-text one. That separation
    is the whole game: a camp's name in the subject is a claim the sender
    made about the email; the same word in the body is usually a footer.
    """
    try:
        sender_l = (sender or '').lower()
        # Our own briefings are never a reason to go read the web.
        m = re.search(r'@([a-z0-9.\-]+)', sender_l)
        domain = m.group(1).rstrip('.>') if m else ''
        if domain and any(domain == d or domain.endswith('.' + d)
                          for d in _OWN_SENDER_DOMAINS):
            return None
    except Exception:  # noqa: BLE001 -- a junk sender is not a camp signal
        sender_l, domain = '', ''
    try:
        from attribution_rules import _CAMP_PLATFORM_ROOTS
        if domain:
            root = '.'.join(domain.split('.')[-2:])
            if root in _CAMP_PLATFORM_ROOTS:
                return 'platform'
            if re.search(r'camp(?!aign|us)\w*\.', domain):
                return 'domain'
            # A school's own mail server. .edu is definitional; a k12 or
            # schools-flavoured domain is the common US public-district
            # shape. Not .org -- far too broad, and a real school .org
            # still passes on its display name or subject.
            if (domain.endswith('.edu')
                    or any(h in domain for h in _SCHOOL_DOMAIN_HINTS)):
                return 'school'
        display = sender_l.split('<', 1)[0]
        if display and _SENDER_DISPLAY_CAMP_RE.search(display):
            return 'display'
        if display and _SCHOOL_RE.search(display):
            return 'school'
    except Exception:
        pass
    try:
        subj = subject if isinstance(subject, str) else ''
        if _CAMP_RE.search(subj) or _SCHOOL_RE.search(subj):
            # ...unless the subject is selling. Measured 2026-09-01:
            # Kohl's, Hibbett and a lesson-plan shop all cleared the
            # gate on "Back-to-School <sale word>".
            if not _COMMERCE_SUBJECT_RE.search(subj):
                return 'subject'
        body = body_text if isinstance(body_text, str) else ''
        return 'text' if _CAMP_RE.search(body) else None
    except Exception:  # noqa: BLE001 -- junk in, no signal out
        return None


def _trusted_signal_only() -> bool:
    """CAMP_LINK_TRUSTED_ONLY kill switch, unset = ON.

    ON, a link is followed only when the SENDER or the SUBJECT says this
    is school or camp mail. A word buried in the body is no longer a
    reason to go and read somebody's website.

    Why an allowlist and not a bigger blocklist: the first cut at this
    (2026-09-01 morning) refused body-text-only signals *from bulk-mail
    senders*, which is a list of every retailer on the internet and can
    never be finished. Inside one live build that afternoon it still let
    through a friend forwarding a Pottery Barn delivery notice (a real
    person's address), a Wayfair mail from plain service@wayfair.com (no
    marketing subdomain), and a dozen of DailyNest's own past briefings.
    Turning the question around -- "who is allowed to cost us eight web
    fetches?" -- answers all three at once and needs no maintenance.

    What it costs: a camp or school email whose subject and sender both
    say nothing, where the only clue is a word in the body. Those exist,
    and they are the trade. A camp's name is in the subject line
    essentially always.

    Set to 0 to restore the body-text-triggers-a-fetch behaviour.
    """
    raw = (os.environ.get('CAMP_LINK_TRUSTED_ONLY') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _skip_marketing_link_fetch() -> bool:
    """CAMP_LINK_SKIP_MARKETING kill switch, unset = ON.

    A retailer whose blast happens to contain the word 'camp' (DICK'S
    sells camping gear) used to pass the camp gate on body text alone and
    then cost up to 8 web fetches. Measured 2026-08-30 on ONE morning:
    168KB pulled from Ulta Beauty, 153KB from a candle company, 96KB from
    Travelzoo, and 8 failed requests against DICK'S Clearance -- all of it
    inside the build, on the one worker that writes every letter, and none
    of it about anybody's child.

    That waste was affordable when a letter took 7 minutes. On 2026-09-01
    the first day of school doubled the mail per family and letters
    started crossing the watchdog's timeout, so it stopped being free.

    Set to 0 to restore the old fetch-everything behaviour.
    """
    raw = (os.environ.get('CAMP_LINK_SKIP_MARKETING') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# Bulk-mail subdomain prefixes retailers actually use. Deliberately a
# LOCAL list rather than widening attribution_rules.is_marketing_sender:
# that one also gates smart_scanner Tier 2.1, where a false positive DROPS
# an email, and school newsletters ship on Mailchimp. Here the only
# consequence of a false positive is that we do not follow a link, so the
# bar can be lower. Measured senders that the shared detector misses:
# e.dcsg.com, e.ulta.com, em.shutterfly.com, eml.walgreens.com,
# email.travelzoo.com, beauty.sephora.com.
_BULK_MAIL_PREFIXES = (
    'e', 'em', 'eml', 'email', 'mail', 'mailer', 'news', 'newsletter',
    'marketing', 'promo', 'promos', 'offers', 'deals', 'shop', 'store',
    'reply', 'noreply', 'no-reply', 'info', 'hello', 'campaigns', 'mg',
    'transactional', 'notifications', 'updates',
)


_BULK_MAIL_LOCALPARTS = (
    'shop', 'deals', 'offers', 'promo', 'promos', 'sales', 'marketing',
    'newsletter', 'news', 'u-mail', 'umail', 'do-not-reply', 'donotreply',
)


def _bulk_mail_sender(sender) -> bool:
    """True for mail sent off bulk-marketing infrastructure.

    Schools and non-profits are exempt (.edu / .org), the same carve-out
    attribution_rules.is_marketing_sender makes, because a real school
    newsletter on Mailchimp must still have its links read.
    """
    s = (sender or '').lower()
    m = re.search(r'@([a-z0-9.\-]+)', s)
    if not m:
        return False
    domain = m.group(1).rstrip('.>')
    if domain.endswith('.edu') or domain.endswith('.org'):
        return False
    parts = domain.split('.')
    if len(parts) > 2 and parts[0] in _BULK_MAIL_PREFIXES:
        return True
    # Brand-specific broadcast subdomains (beauty.sephora.com) defeat any
    # prefix list, but their local part gives them away: shop@, deals@,
    # u-mail@. Chasing subdomains is whack-a-mole; the mailbox a retailer
    # broadcasts from is not one a parent writes back to.
    local = s.split('@', 1)[0].split('<')[-1].strip().strip('"\' ')
    if len(parts) > 2 and local in _BULK_MAIL_LOCALPARTS:
        return True
    try:
        from attribution_rules import is_marketing_sender
        return bool(is_marketing_sender(sender))
    except Exception:
        return False


def _looks_like_camp(sender, subject, body_text):
    """Camp-gate: a known camp/activity booking-platform sender, a camp token
    in the sender's DOMAIN or DISPLAY NAME, OR camp language in the
    subject/body. Word-boundary matched so 'campaign' / 'campus' don't trip it.

    The display-name match is the Spring Lake fix (2026-06-26): mail from
    'Spring Lake Day Camp <friends@sldc.com>' has NO 'camp' token in the
    sldc.com domain, but the display name says 'Day Camp' — so we must read the
    whole sender string, not just the domain."""
    try:
        from attribution_rules import _CAMP_PLATFORM_ROOTS
        sender_l = (sender or '').lower()
        m = re.search(r'@([a-z0-9.\-]+)', sender_l)
        if m:
            domain = m.group(1).rstrip('.>')
            root = '.'.join(domain.split('.')[-2:])
            if root in _CAMP_PLATFORM_ROOTS:
                return True
            # Sender DOMAIN contains 'camp' (ramapocamp.com, campvega.com).
            # No leading \b: 'camp' as a domain SUFFIX (ramapoCAMP) must match,
            # and a \b would block it (preceded by a word char). Negative
            # lookahead still excludes 'campaign'/'campus'.
            if re.search(r'camp(?!aign|us)\w*\.', domain):
                return True
        # Camp token in the sender DISPLAY NAME (the part before '<'), e.g.
        # 'Spring Lake Day Camp <friends@sldc.com>'. Scope to the display name
        # so a camp word in a random local-part doesn't over-fire.
        display = sender_l.split('<', 1)[0]
        if display and _SENDER_DISPLAY_CAMP_RE.search(display):
            return True
    except Exception:
        pass
    blob = f"{subject or ''}\n{body_text or ''}"
    return bool(_CAMP_RE.search(blob))


def fetch_linked_camp_content(html, sender='', subject='', *,
                              http_get, resolver=socket.gethostbyname,
                              max_links=8):
    """Camp-gated link reader. If the email is camp-related, fetch its
    guide-ish links (PDF / Google Docs+Sheets / Drive / Dropbox / web page),
    extract text, and return (appended_text, outcomes). Fails open — any
    error skips that link and never raises. `outcomes` is a list of
    {url, reason, chars} for instrumentation."""
    body_text = _html_to_text(html or '')
    signal = _camp_signal_source(sender, subject, body_text)
    if not signal:
        return ('', [])
    # Only the SENDER or the SUBJECT may buy web fetches. A word in the
    # body is a footer far more often than it is a camp.
    if signal not in _TRUSTED_SIGNALS:
        try:
            if _trusted_signal_only():
                print(f"[CampLinkReader] skipped {(sender or '')[:50]!r} "
                      f"subj={(subject or '')[:40]!r} -- school/camp wording "
                      f"appeared in body text only")
                return ('', [{'url': '', 'reason': 'untrusted_signal',
                              'chars': 0}])
        except Exception as e:  # noqa: BLE001 -- fail toward fetching
            print(f"[CampLinkReader] trusted-signal check failed open: {e}")
        # Legacy narrower rule, still honoured when the switch above is
        # off: refuse a body-only signal from a bulk-mail sender.
        if _skip_marketing_link_fetch():
            try:
                if _bulk_mail_sender(sender):
                    print(f"[CampLinkReader] skipped marketing sender "
                          f"{(sender or '')[:50]!r} "
                          f"subj={(subject or '')[:40]!r} "
                          f"-- 'camp' appeared in body text only")
                    return ('', [{'url': '', 'reason': 'marketing_sender',
                                  'chars': 0}])
            except Exception as e:  # noqa: BLE001 -- fail toward fetching
                print(f"[CampLinkReader] marketing check failed open: {e}")
    outcomes = []
    pieces = []
    seen_sig = set()
    for href in select_candidate_links(html, sender, subject, max_links=max_links):
        try:
            kind, fetch_url, reason = classify_link(href)
            if kind == 'skip':
                outcomes.append({'url': href, 'reason': reason, 'chars': 0})
                continue
            ct, data, fetch_outcome = fetch_content(
                fetch_url, http_get=http_get, resolver=resolver)
            if fetch_outcome != 'fetched' or not data:
                outcomes.append({'url': fetch_url, 'reason': fetch_outcome, 'chars': 0})
                continue
            text = (extract_from_blob(data, ct, fetch_url) or '').strip()
            sig = text[:200]
            if not text:
                outcomes.append({'url': fetch_url, 'reason': 'empty_extract', 'chars': 0})
                continue
            if sig in seen_sig:
                outcomes.append({'url': fetch_url, 'reason': 'duplicate', 'chars': 0})
                continue
            seen_sig.add(sig)
            pieces.append(f"\n\n--- LINKED CAMP CONTENT ({reason}) ---\n\n{text}")
            outcomes.append({'url': fetch_url, 'reason': reason, 'chars': len(text)})
        except Exception as e:
            outcomes.append({'url': href, 'reason': 'error', 'chars': 0})
    return ('\n'.join(pieces), outcomes)


# ============ enrolled-camp NEWSLETTER link-follow (gated) ============
#
# The camp-link reader above (fetch_linked_camp_content) fires for ANY email
# that merely *looks* like camp — which minted a bogus event off a TOURED
# (not-enrolled) camp's website calendar on 2026-07-12 (the Timber Lake case).
# This path is the reconciled policy: follow a linked page to seed EXTRACTION
# only when the sending camp is ENROLLED for the family, the email itself is a
# content-poor SHELL (no dated events in its own text), and the fetched page is
# SAME-ORG. Anything else -> no fetch. Reuses the same fetch/classify/select
# machinery; only the GATE is new. Marks its appended block with a distinct
# reason so the parser can stamp `_extracted_via='newsletter_link'`.

# Anchor text / URL tokens that mark a "read the newsletter/schedule" shell CTA.
_SHELL_LINK_TOKENS = ('newsletter', 'update', 'schedule', 'week')

# Marker sub-reason the parser keys on to tag newsletter-followed events.
NEWSLETTER_LINK_REASON = 'newsletter_link'


def _registrable_domain(host_or_sender: str) -> str:
    """Registrable domain (last two labels) from a bare host OR an email
    sender header. 'news@mail.ramapocamp.com' / 'https://ramapocamp.com/x'
    -> 'ramapocamp.com'. '' when none. Matches the '.'.join(split('.')[-2:])
    idiom used across attribution_rules / _looks_like_camp."""
    s = (host_or_sender or '').lower().strip()
    m = re.search(r'@([a-z0-9.\-]+)', s)
    if m:
        host = m.group(1)
    else:
        try:
            p = urlparse(s if '://' in s else 'https://' + s)
            host = p.hostname or ''
        except Exception:
            host = ''
    host = host.rstrip('.>')
    if not host:
        return ''
    return '.'.join(host.split('.')[-2:])


def _norm_camp_text(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', (s or '').casefold())


def _enrolled_orgs_include_schools() -> bool:
    """ENROLLED_LINK_SCHOOLS kill switch, unset = ON.

    Founder, 2026-09-01: "this should be camps and schools."

    The enrolled-newsletter follow shipped camp-only and stayed that way.
    A family's OWN school -- the one they typed at signup -- was refused
    at this gate and again at the camp-language gate below, so a school
    newsletter that is nothing but a "read it here" link has never had
    that link read for anybody. Set to 0 to restore camp-only.
    """
    raw = (os.environ.get('ENROLLED_LINK_SCHOOLS') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _org_matches_sender(org: str, sender_l: str, n_sender: str) -> bool:
    """Does this org name (a camp or a school) name the sender?

    Substring both ways on the normalized strings, then a distinctive
    token. Generic words ('camp', 'school', 'academy', 'day') cannot
    carry a match on their own -- 'Riverside School' has to match on
    'riverside'.
    """
    org = str(org or '').strip()
    if not org:
        return False
    n_org = _norm_camp_text(org)
    if n_org and (n_org in n_sender or n_sender in n_org):
        return True
    for tok in re.split(r'[^a-z0-9]+', org.lower()):
        if len(tok) >= 4 and tok not in _CAMP_GENERIC_NAME_TOKENS \
                and tok in sender_l:
            return True
    return False


def _sender_is_enrolled(sender: str, children=None,
                        detected_camp_domains=None) -> bool:
    """Policy gate (a): this family actually BELONGS to the sending org.

    True when the sender's registrable domain matches an active
    detected_camps domain, or when a child's `children.camp` OR
    `children.school` names the sender. Never fires for a camp the family
    only toured, or a school they merely heard from.

    The school half was added 2026-09-01 and is the whole point of the
    gate: we know each family's school because they typed it at signup,
    so "is this mail from an org this child belongs to" is a FACT we
    hold, not a guess from wording.
    """
    sender_l = (sender or '').lower()
    root = _registrable_domain(sender_l)
    # Detected-camp domain (inbox-derived: this IS the family's camp).
    if root and detected_camp_domains:
        det = {_registrable_domain(d) or (d or '').lower() for d in detected_camp_domains}
        if root in det:
            return True
    n_sender = _norm_camp_text(sender_l)
    include_schools = _enrolled_orgs_include_schools()
    for ch in (children or []):
        if _org_matches_sender((ch or {}).get('camp'), sender_l, n_sender):
            return True
        if include_schools and _org_matches_sender(
                (ch or {}).get('school'), sender_l, n_sender):
            return True
    return False


# Boilerplate camp-name words that must NOT carry an enrollment match on their
# own (mirror of claude_parser._CAMP_GENERIC_TOKENS; duplicated here to keep
# link_fetcher import-light).
_CAMP_GENERIC_NAME_TOKENS = frozenset({
    'camp', 'camps', 'day', 'country', 'summer', 'kids', 'club', 'school',
    'center', 'centre', 'academy', 'sports', 'program', 'programs', 'care',
    'daycare', 'overnight', 'sleepaway',
})


def _has_dated_events(text: str) -> bool:
    """True when the email's OWN text already yields at least one concrete date
    — i.e. it is NOT a content-poor shell. Uses the shared date_reader so this
    matches what the parser can actually extract. Fail-open to 'has dates'
    (skip the follow) on any error, so we never fetch on an unclear signal."""
    if not text or not text.strip():
        return False
    try:
        import date_reader
        return bool(date_reader.find_dates(text))
    except Exception:
        return True


def _email_is_shell(body_text: str, html: str) -> bool:
    """Policy gate (b): the email is a content-poor SHELL — its own extractable
    text yields NO dated events AND it carries a prominent link whose URL or
    anchor text says newsletter/update/schedule/week."""
    if _has_dated_events(body_text):
        return False
    for href, inner in _ANCHOR_RE.findall(html or ''):
        alt = ' '.join(_ALT_RE.findall(inner))
        txt = re.sub(r'<[^>]+>', ' ', inner)
        ctx = (txt + ' ' + alt + ' ' + href).lower()
        if any(tok in ctx for tok in _SHELL_LINK_TOKENS):
            return True
    return False


def follow_enrolled_newsletter_link(html, sender='', subject='', relay_get=None, *,
                                    children=None, detected_camp_domains=None,
                                    http_get, resolver=socket.gethostbyname,
                                    max_links=8, max_redirects=2):
    """Follow a linked newsletter/schedule page to seed EXTRACTION, but ONLY
    under the full reconciled policy:
      (a) the sending camp is ENROLLED for this family;
      (b) the email is a content-poor SHELL (no dated events in its own text +
          a prominent newsletter/update/schedule/week link);
      (c) the fetched page is SAME-ORG (final URL registrable domain == the
          sender's registrable domain), following at most `max_redirects` hops
          to unwrap trackers (rs6.net / cc.rs6.net).

    Returns (appended_text, outcomes). appended_text is '' when any gate fails.
    Fails open — any error skips the follow and never raises. The appended block
    is marked `--- LINKED CAMP CONTENT (newsletter_link) ---` so it flows through
    the parser's existing (pairing-guarded) camp-guide recovery AND the parser
    can stamp `_extracted_via='newsletter_link'` on what it mints."""
    body_text = _html_to_text(html or '')
    # (a) enrolled — hard gate; a toured/non-enrolled camp never fetches.
    if not _sender_is_enrolled(sender, children, detected_camp_domains):
        return ('', [{'url': '', 'reason': 'not_enrolled', 'chars': 0}])
    # Language gate stays as belt-and-suspenders with enrolled. A school
    # the family belongs to passes on school wording in the SENDER or
    # SUBJECT -- never on body text, which is how retail blasts got in
    # (2026-09-01).
    if not (_looks_like_camp(sender, subject, body_text)
            or (_enrolled_orgs_include_schools()
                and (_SCHOOL_RE.search(sender or '')
                     or _SCHOOL_RE.search(subject or '')))):
        return ('', [{'url': '', 'reason': 'not_camp_or_school', 'chars': 0}])
    # (b) shell — rich emails already extract; don't fetch.
    if not _email_is_shell(body_text, html or ''):
        return ('', [{'url': '', 'reason': 'not_shell', 'chars': 0}])

    sender_root = _registrable_domain(sender)
    known_roots = {sender_root} if sender_root else set()
    for d in (detected_camp_domains or []):
        r = _registrable_domain(d)
        if r:
            known_roots.add(r)

    outcomes = []
    pieces = []
    seen_sig = set()
    for href in select_candidate_links(html, sender, subject, max_links=max_links):
        try:
            kind, fetch_url, reason = classify_link(href)
            if kind == 'skip':
                outcomes.append({'url': href, 'reason': reason, 'chars': 0})
                continue
            ct, data, fetch_outcome, final_url = _fetch_with_final_url(
                fetch_url, http_get=http_get, resolver=resolver,
                max_redirects=max_redirects)
            if fetch_outcome != 'fetched' or not data:
                outcomes.append({'url': fetch_url, 'reason': fetch_outcome, 'chars': 0})
                continue
            # (c) same-org — the final (post-redirect) page must be the camp's.
            final_root = _registrable_domain(final_url)
            if final_root not in known_roots:
                outcomes.append({'url': final_url, 'reason': 'cross_org', 'chars': 0})
                continue
            text = (extract_from_blob(data, ct, final_url) or '').strip()
            if not text:
                outcomes.append({'url': final_url, 'reason': 'empty_extract', 'chars': 0})
                continue
            sig = text[:200]
            if sig in seen_sig:
                outcomes.append({'url': final_url, 'reason': 'duplicate', 'chars': 0})
                continue
            seen_sig.add(sig)
            pieces.append(
                f"\n\n--- LINKED CAMP CONTENT ({NEWSLETTER_LINK_REASON}) ---\n\n{text}")
            outcomes.append({'url': final_url, 'reason': NEWSLETTER_LINK_REASON,
                             'chars': len(text)})
        except Exception:
            outcomes.append({'url': href, 'reason': 'error', 'chars': 0})
    # SITE-DERIVE FALLBACK (2026-07-13): Constant Contact's rs6.net click
    # tracker answers 202-with-no-Location to datacenter fetchers regardless
    # of headers, so the tracker hop is a dead end from Render (blair's
    # Ramapo Week 3: every tn.jsp link -> http_202). When the email's own
    # links produced nothing substantial, go straight to the camp's OWN
    # website (its domain is how enrollment was proven), find the link whose
    # anchor text/URL matches the email subject, and read THAT page. Same-org
    # by construction; one extra fetch; fail-open.
    _got_substantive = any(
        o.get('reason') == NEWSLETTER_LINK_REASON and o.get('chars', 0) >= 150
        for o in outcomes)
    if not _got_substantive:
        try:
            _derived, _d_outcomes = _derive_newsletter_from_site(
                sender, subject, known_roots,
                http_get=http_get, resolver=resolver,
                relay_get=relay_get)
            outcomes.extend(_d_outcomes)
            if _derived:
                pieces.append(_derived)
        except Exception:
            outcomes.append({'url': '', 'reason': 'derive_error', 'chars': 0})
    return ('\n'.join(pieces), outcomes)


def _newsletter_fetch_relay_enabled() -> bool:
    """Fetch relay for WAF-walled camp sites (founder-approved 2026-07-13).
    Defaults to ON whenever NEWSLETTER_LINK_FOLLOW is on, because the founder
    explicitly approved the relay in conversation; NEWSLETTER_FETCH_RELAY=0/off
    is the dedicated kill switch. The relay (r.jina.ai) fetches PUBLIC camp
    pages from clean addresses and returns their text; it sees only the camp
    URL, never customer data."""
    try:
        v = (os.environ.get('NEWSLETTER_FETCH_RELAY') or '').strip().lower()
        if v in ('0', 'false', 'no', 'off'):
            return False
        return _newsletter_link_follow_enabled()
    except Exception:
        return False


_RELAY_PREFIX = 'https://r.jina.ai/'


def _relay_http_get(url):
    """Relay-specific transport: ask r.jina.ai for markdown explicitly. The
    browser-ish Accept header the main fetcher sends (added for the rs6.net
    hop) makes the relay return an HTML shell instead of the page's markdown
    (observed 2026-07-13: 327-char stub for a full newsletter)."""
    import urllib.request
    _headers = {
        'User-Agent': 'DailyNest-CampReader/1.0',
        'Accept': 'text/plain, text/markdown',
        'X-Return-Format': 'markdown',
        # Wait for the FULL render: without this the relay answers instantly
        # with whatever rendered so far - warm cache = full page, cold hit =
        # a ~340-char head (the root of tonight's flaky rebuilds).
        'X-Timeout': '45',
    }
    _jina_key = (os.environ.get('JINA_API_KEY') or '').strip()
    if _jina_key:
        _headers['Authorization'] = f'Bearer {_jina_key}'
    # requests, not urllib (2026-07-13): the relay STREAMS its render of
    # image-heavy pages over 20-40s; urllib's single socket timeout cut the
    # body mid-stream (327/534-char partials). requests reads the full body
    # with separate connect/read timeouts and handles chunked encoding.
    import io
    import requests as _rq
    r = _rq.get(url, headers=_headers, timeout=(10, 90))
    return (r.status_code, dict(r.headers), io.BytesIO(r.content))


def _relay_fetch_text(url, *, http_get=None, max_bytes=None):
    """Fetch `url` through the public read-relay and return its TEXT (the
    relay renders pages to markdown-ish text, links preserved as [t](u)).
    Returns '' on any failure. The target URL is validated same-org by the
    CALLER before relaying; this transport only ever talks to the relay."""
    getter = http_get or _relay_http_get
    try:
        for _attempt in (1, 2):
            status, headers, body = getter(_RELAY_PREFIX + url)
            if status != 200 or body is None:
                return ''
            data, _over = read_capped(body, max_bytes or MAX_BYTES)
            text = (data or b'').decode('utf-8', errors='ignore')
            # Thin response = the relay's partial render; one retry usually
            # hits its now-complete cache.
            if len(text) >= 800 or _attempt == 2:
                return text
            time.sleep(4)
        return text
    except Exception:
        return ''


def _derive_via_relay(root, subj_tokens, *, relay_get=None):
    """WAF fallback: relay the camp homepage, pick the link whose markdown
    anchor/URL best matches the subject tokens, relay THAT page, return its
    text. Both targets are same-org by construction (root-constrained)."""
    outcomes = []
    # Key-presence indicator: tells the rescan trace whether the relay is
    # authenticated (the shared unauthenticated quota returns useless stubs).
    outcomes.append({'url': '', 'reason': 'relay_key_'
                     + ('yes' if (os.environ.get('JINA_API_KEY') or '').strip()
                        else 'no'), 'chars': 0})
    # Feed first, via relay: exact post titles + full content inline.
    feed_xml = _relay_fetch_text(f'https://{root}/feed/', http_get=relay_get)
    if feed_xml and '<item' in feed_xml:
        best_item, best_sc = None, 0
        for im in re.finditer(r'<item>(.*?)</item>', feed_xml, re.S | re.I):
            item = im.group(1)
            tm = re.search(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>',
                           item, re.S | re.I)
            title = (tm.group(1) if tm else '').lower()
            sc = sum(1 for t in subj_tokens if t in title)
            if sc > best_sc:
                best_item, best_sc = item, sc
        if best_item is not None and best_sc >= max(2, len(subj_tokens) - 1):
            cm = (re.search(r'<content:encoded>(?:<!\[CDATA\[)?(.*?)'
                            r'(?:\]\]>)?</content:encoded>', best_item, re.S | re.I)
                  or re.search(r'<description>(?:<!\[CDATA\[)?(.*?)'
                               r'(?:\]\]>)?</description>', best_item, re.S | re.I))
            if cm:
                text = re.sub(r'<[^>]+>', ' ', cm.group(1))
                text = re.sub(r'\s+', ' ', text).strip()
                if len(text) >= 150:
                    appended = (f"\n\n--- LINKED CAMP CONTENT "
                                f"({NEWSLETTER_LINK_REASON}) ---\n\n{text}")
                    return (appended,
                            [{'url': f'https://{root}/feed/',
                              'reason': 'relay_feed_' + NEWSLETTER_LINK_REASON,
                              'chars': len(text)}])
        outcomes.append({'url': f'https://{root}/feed/',
                         'reason': 'relay_feed_no_match', 'chars': 0})
    # Slug probe: WordPress convention puts the post at /{year}-{slug}/ or
    # /{slug}/. The LOCATION is guessed; the CONTENT is verified (>=150 chars
    # AND the subject's tokens present in the page text) before use.
    from datetime import date as _dt_date
    _slug = '-'.join(subj_tokens)
    for _cand in (f'https://{root}/{_dt_date.today().year}-{_slug}/',
                  f'https://{root}/{_slug}/'):
        _pt = _relay_fetch_text(_cand, http_get=relay_get)
        _pt_raw_dbg = _pt  # first 180 chars surface in the failure outcome
        # Strip URL-bearing lines BEFORE verifying: the relay's rate-limit
        # stub echoes the requested URL, whose slug contains the subject
        # tokens (2026-07-13: a 534-char stub passed as 'verified content').
        _pt_lines = [ln for ln in (_pt or '').split('\n')
                     if 'http' not in ln.lower()]
        _pt = re.sub(r'\s+', ' ', ' '.join(_pt_lines)).strip()
        if (len(_pt) >= 800
                and sum(1 for t in subj_tokens if t in _pt.lower())
                    >= max(2, len(subj_tokens) - 1)):
            appended = (f"\n\n--- LINKED CAMP CONTENT "
                        f"({NEWSLETTER_LINK_REASON}) ---\n\n{_pt}")
            return (appended,
                    [{'url': _cand,
                      'reason': 'relay_slug_' + NEWSLETTER_LINK_REASON,
                      'chars': len(_pt)}])
    outcomes.append({'url': f'https://{root}/(slug-probe)',
                     'reason': 'relay_slug_no_match:'
                     + re.sub(r'[^ -~]', '', (_pt_raw_dbg or ''))[:180],
                     'chars': len(_pt or '')})
    home_text = _relay_fetch_text(f'https://{root}/', http_get=relay_get)
    if not home_text:
        outcomes.append({'url': f'https://{root}/', 'reason': 'relay_home_fail',
                         'chars': 0})
        return ('', outcomes)
    best, best_sc = None, 0
    for m in re.finditer(r'\[([^\]]{0,120})\]\((https?://[^)\s]+)\)', home_text):
        anchor_t, href = m.group(1), m.group(2)
        if _registrable_domain(href) != root:
            continue
        hay = (anchor_t + ' ' + href).lower()
        sc = sum(1 for t in subj_tokens if t in hay)
        if sc > best_sc:
            best, best_sc = href, sc
    if not best or best_sc < max(2, len(subj_tokens) - 1):
        outcomes.append({'url': f'https://{root}/', 'reason': 'relay_no_match',
                         'chars': 0})
        return ('', outcomes)
    page_text = _relay_fetch_text(best, http_get=relay_get)
    page_text = re.sub(r'\s+', ' ', page_text or '').strip()
    if len(page_text) < 150:
        return ('', [{'url': best, 'reason': 'relay_page_thin',
                      'chars': len(page_text)}])
    appended = (f"\n\n--- LINKED CAMP CONTENT ({NEWSLETTER_LINK_REASON}) ---"
                f"\n\n{page_text}")
    return (appended, [{'url': best,
                        'reason': 'relay_' + NEWSLETTER_LINK_REASON,
                        'chars': len(page_text)}])


def _derive_newsletter_from_site(sender, subject, known_roots, *,
                                 http_get, resolver=socket.gethostbyname,
                                 relay_get=None):
    """Fetch the enrolled camp's homepage and follow the one link whose anchor
    text or URL best matches the email subject's tokens (e.g. subject 'Week 3
    Newsletter' -> href '/2026-week-3-newsletter/'). Returns (appended_text,
    outcomes). Only same-org pages are ever fetched, so the location is derived
    but the CONTENT is verified: we read exactly what the camp published."""
    root = _registrable_domain((sender or '').lower())
    if not root or root not in known_roots:
        return ('', [{'url': '', 'reason': 'derive_no_root', 'chars': 0}])
    # Keep single-digit tokens: 'Week 3 Newsletter' must slug to
    # week-3-newsletter, not week-newsletter (2026-07-13: the dropped '3'
    # probed a nonexistent page and rendered the camp WAF's challenge screen).
    subj_tokens = [t for t in re.split(r'[^a-z0-9]+', (subject or '').lower())
                   if (len(t) >= 2 or t.isdigit())
                   and t not in ('the', 'your', 'our', 'for', 'a', 'an')]
    if not subj_tokens:
        return ('', [{'url': '', 'reason': 'derive_no_tokens', 'chars': 0}])
    # FEED FIRST (2026-07-13): the camp's WordPress RSS feed is machine-
    # intended, so WAFs that 202 datacenter page-fetches (ramapocamp.com
    # blocks Render's egress outright) usually let /feed/ through — and the
    # feed carries each newsletter's full content inline, no page fetch
    # needed. Match the item whose <title> best matches the email subject.
    feed_url = f'https://{root}/feed/'
    ct_f, data_f, oc_f, final_f = _fetch_with_final_url(
        feed_url, http_get=http_get, resolver=resolver, max_redirects=2)
    if oc_f == 'fetched' and data_f and _registrable_domain(final_f) in known_roots:
        try:
            xml = data_f.decode('utf-8', errors='ignore')
            best_item, best_sc = None, 0
            for im in re.finditer(r'<item>(.*?)</item>', xml, re.S | re.I):
                item = im.group(1)
                tm = re.search(r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>',
                               item, re.S | re.I)
                title = (tm.group(1) if tm else '').lower()
                sc = sum(1 for t in subj_tokens if t in title)
                if sc > best_sc:
                    best_item, best_sc = item, sc
            if best_item is not None and best_sc >= max(2, len(subj_tokens) - 1):
                cm = (re.search(r'<content:encoded>(?:<!\[CDATA\[)?(.*?)'
                                r'(?:\]\]>)?</content:encoded>', best_item, re.S | re.I)
                      or re.search(r'<description>(?:<!\[CDATA\[)?(.*?)'
                                   r'(?:\]\]>)?</description>', best_item, re.S | re.I))
                if cm:
                    text = re.sub(r'<[^>]+>', ' ', cm.group(1))
                    text = re.sub(r'\s+', ' ', text).strip()
                    if len(text) >= 150:
                        appended = (f"\n\n--- LINKED CAMP CONTENT "
                                    f"({NEWSLETTER_LINK_REASON}) ---\n\n{text}")
                        return (appended,
                                [{'url': final_f,
                                  'reason': 'feed_' + NEWSLETTER_LINK_REASON,
                                  'chars': len(text)}])
        except Exception:
            pass
    home = f'https://{root}/'
    ct, data, oc, final = _fetch_with_final_url(
        home, http_get=http_get, resolver=resolver, max_redirects=2)
    if oc != 'fetched' or not data:
        _fail = [{'url': home, 'reason': f'derive_home_{oc}', 'chars': 0},
                 {'url': feed_url, 'reason': f'derive_feed_{oc_f}', 'chars': 0}]
        if _newsletter_fetch_relay_enabled():
            _r_app, _r_out = _derive_via_relay(root, subj_tokens,
                                               relay_get=relay_get)
            return (_r_app, _fail + _r_out)
        return ('', _fail)
    try:
        home_html = data.decode('utf-8', errors='ignore')
    except Exception:
        return ('', [{'url': home, 'reason': 'derive_decode', 'chars': 0}])
    best, best_score = None, 0
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                         home_html, re.I | re.S):
        href, anchor = m.group(1), re.sub(r'<[^>]+>', ' ', m.group(2))
        hay = (href + ' ' + anchor).lower()
        score = sum(1 for t in subj_tokens if t in hay)
        if score > best_score:
            best, best_score = href, score
    if not best or best_score < max(2, len(subj_tokens) - 1):
        return ('', [{'url': home, 'reason': 'derive_no_match', 'chars': 0}])
    target = urljoin(home, best)
    if _registrable_domain(target) not in known_roots:
        return ('', [{'url': target, 'reason': 'derive_cross_org', 'chars': 0}])
    ct2, data2, oc2, final2 = _fetch_with_final_url(
        target, http_get=http_get, resolver=resolver, max_redirects=2)
    if oc2 != 'fetched' or not data2:
        return ('', [{'url': target, 'reason': f'derive_{oc2}', 'chars': 0}])
    if _registrable_domain(final2) not in known_roots:
        return ('', [{'url': final2, 'reason': 'derive_cross_org', 'chars': 0}])
    text = (extract_from_blob(data2, ct2, final2) or '').strip()
    if not text:
        return ('', [{'url': final2, 'reason': 'derive_empty', 'chars': 0}])
    appended = (f"\n\n--- LINKED CAMP CONTENT ({NEWSLETTER_LINK_REASON}) ---"
                f"\n\n{text}")
    return (appended, [{'url': final2, 'reason': 'derived_' + NEWSLETTER_LINK_REASON,
                        'chars': len(text)}])


def _fetch_with_final_url(url, *, http_get, resolver=socket.gethostbyname,
                          max_redirects=2):
    """Like fetch_content but also returns the FINAL (post-redirect) URL so the
    caller can enforce the same-org gate on where we actually landed. SSRF-
    validates every hop, caps bytes, caps redirects (default 2 to unwrap a
    tracker like rs6.net -> camp site). Returns (ct|None, bytes|None, outcome,
    final_url)."""
    current = url
    for _hop in range(max_redirects + 1):
        if not is_safe_url(current, resolver=resolver):
            return (None, None, 'ssrf_rejected', current)
        try:
            status, headers, body = http_get(current)
        except Exception:
            return (None, None, 'fetch_error', current)
        if status in (301, 302, 303, 307, 308):
            loc = _header(headers, 'Location')
            if not loc:
                return (None, None, 'redirect_no_location', current)
            current = urljoin(current, loc)
            continue
        if status != 200:
            return (None, None, f'http_{status}', current)
        ct = _header(headers, 'Content-Type') or ''
        try:
            data, over = read_capped(body, MAX_BYTES)
        except Exception:
            return (None, None, 'read_error', current)
        if over:
            return (None, None, 'oversize', current)
        return (ct, data, 'fetched', current)
    return (None, None, 'redirect_limit', current)


def _newsletter_link_follow_enabled() -> bool:
    """OFF by default. Enrolled-camp newsletter link-follow (2026-07-13, the
    Ramapo Week-3 shell that Blair's inbox got every Sunday with zero dates in
    the body). Enable with NEWSLETTER_LINK_FOLLOW=1/true/yes/on. Read at call
    time so a Render flip takes effect on the next scan (no redeploy)."""
    v = os.environ.get('NEWSLETTER_LINK_FOLLOW', '')
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def augment_body_with_newsletter_link(body, sender='', subject='', *,
                                      raw_html=None, children=None,
                                      detected_camp_domains=None,
                                      http_get=None, resolver=socket.gethostbyname,
                                      enabled=None, outcomes_sink=None):
    """Flag-gated wrapper: if enabled AND the enrolled/shell/same-org policy
    passes, follow the linked newsletter page and append its text to `body` so
    the existing parser extracts the theme days. Fail-open: returns the ORIGINAL
    body on anything unexpected — never raises, never drops the email. The flag
    (NEWSLETTER_LINK_FOLLOW) is read at call time. `raw_html` is the pre-
    html2text HTML for link/anchor selection; falls back to `body`."""
    if enabled is None:
        enabled = _newsletter_link_follow_enabled()
    if not enabled or not body:
        return body
    try:
        getter = http_get or _urllib_http_get
        html = raw_html or body
        appended, outcomes = follow_enrolled_newsletter_link(
            html, sender, subject, children=children,
            detected_camp_domains=detected_camp_domains,
            http_get=getter, resolver=resolver, max_redirects=2)
        if outcomes:
            print(f"[NewsletterLinkFollow] sender={(sender or '')[:40]!r} "
                  f"outcomes={[(o['reason'], o['chars']) for o in outcomes]}")
        if outcomes_sink is not None:
            try:
                outcomes_sink.extend(
                    (o.get('reason'), o.get('chars')) for o in (outcomes or []))
            except Exception:
                pass
        return body + appended if appended else body
    except Exception as e:
        print(f"[NewsletterLinkFollow] fail-open ({type(e).__name__}): {e}")
        return body


# ===================== production transport + wiring ==================

def _camp_link_fetch_enabled() -> bool:
    """ON by default (2026-06-04). The camp link-reader fetches a linked Parent
    Guide / schedule (e.g. Ramapo's "View Guide Here") so the parser sees the
    theme days — the feature was built + wired but left gated off, which is why
    camp guides extracted no theme days. Kill switch: set
    CAMP_LINK_FETCH_ENABLED=0/false/no/off to disable. Read at call time so a
    Render flip takes effect on the next scan (no redeploy)."""
    v = os.environ.get('CAMP_LINK_FETCH_ENABLED', '')
    if not v.strip():
        return True
    return v.strip().lower() in ('1', 'true', 'yes', 'on')


def _urllib_http_get(url):
    """Default transport: a single GET, NO automatic redirect following
    (fetch_content handles + re-validates each hop), with a timeout. Returns
    (status, headers_dict, fileobj). A 3xx comes back as (code, headers, err)
    so the caller can read the Location header and follow it itself."""
    import urllib.request
    import urllib.error

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    # Browser-like headers (2026-07-13): Constant Contact's rs6.net click
    # tracker answers 202-with-no-Location to unknown agents instead of the
    # 302 it gives browsers, which broke the enrolled-newsletter unwrap
    # (blair's Ramapo Week 3). We identify as a mainstream browser for the
    # redirect hop; the fetched content still passes the same-org gate.
    req = urllib.request.Request(
        url, headers={
            'User-Agent': ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                           'AppleWebKit/537.36 (KHTML, like Gecko) '
                           'Chrome/126.0 Safari/537.36'),
            'Accept': ('text/html,application/xhtml+xml,application/xml;'
                       'q=0.9,*/*;q=0.8'),
        })
    try:
        resp = opener.open(req, timeout=FETCH_TIMEOUT)
        return (getattr(resp, 'status', 200), dict(resp.headers), resp)
    except urllib.error.HTTPError as e:
        # 3xx (no-redirect) + 4xx/5xx land here; e exposes .code/.headers and reads.
        return (e.code, dict(e.headers or {}), e)


def augment_body_with_camp_links(body, sender='', subject='', *,
                                 http_get=None, resolver=socket.gethostbyname,
                                 enabled=None):
    """If camp-link-fetch is enabled AND the email is camp-related, fetch its
    linked guide content and append it to the email body so the existing
    parser can extract the dates. Fail-open: returns the ORIGINAL body on
    anything unexpected — never raises, never drops the email. The flag
    (CAMP_LINK_FETCH_ENABLED) is read at call time."""
    if enabled is None:
        enabled = _camp_link_fetch_enabled()
    if not enabled or not body:
        return body
    try:
        getter = http_get or _urllib_http_get
        appended, outcomes = fetch_linked_camp_content(
            body, sender, subject, http_get=getter, resolver=resolver)
        if outcomes:
            print(f"[CampLinkReader] sender={(sender or '')[:40]!r} "
                  f"outcomes={[(o['reason'], o['chars']) for o in outcomes]}")
        return body + appended if appended else body
    except Exception as e:
        print(f"[CampLinkReader] fail-open ({type(e).__name__}): {e}")
        return body
