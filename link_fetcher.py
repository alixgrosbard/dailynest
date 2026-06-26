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

_CAMP_RE = re.compile(
    r'\b(camps?|day\s*camp|sleepaway|parent\s+guide|packing\s+list|packing|'
    r'theme\s+day|visiting\s+day|color\s+war|campers?|counselors?|'
    r'cabin|bunk|drop-?off|pick-?up|session\s+dates?|bunk\s+assignment|'
    r'cabin\s+assignment|camper\s+guide)\b', re.I)


_SENDER_DISPLAY_CAMP_RE = re.compile(
    r'\b(day\s*camp|sleep-?away|camp(?!aign|us)\w*)\b', re.I)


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
    if not _looks_like_camp(sender, subject, body_text):
        return ('', [])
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
    req = urllib.request.Request(
        url, headers={'User-Agent': 'DailyNest-CampReader/1.0'})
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
