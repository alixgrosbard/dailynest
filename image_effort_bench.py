"""AI-cost plan Step E bench: does LOW reasoning effort read pictures as
well as the current default, for less money?

WHY THIS EXISTS

Image OCR (`sms_media.ocr_image_outcome`) is the one Grok call in this
codebase that reads a picture instead of writing prose, and xAI's own docs
say `reasoning_effort` defaults to HIGH and cannot be turned off on its
native endpoints. Whether that control is even accepted on the
Anthropic-shaped `/v1/messages` door this app actually calls is UNKNOWN —
third-party typings document only `thinking: {type: enabled,
budget_tokens: N}` there, and xAI's own docs never confirm a plain
`reasoning_effort` body field on that endpoint. `llm_client.reasoning_kwargs`
already fails closed to `{}` on any doubt (non-Grok model, xAI off, no
effort asked for), and `sms_media.ocr_image_outcome` already strips a
rejected control and keeps reading — this module is the PROOF, not another
flag flip: does asking for LOW actually change what comes back, and if it
does, is the transcription still good enough to build a real letter from.

WHAT THIS COSTS

`execute=1` calls `sms_media.ocr_image_outcome` once per (arm, case,
repeat) — with the default `arms=('default','low')` and `repeats=2` and
the 12-case pack, that's 48 image reads, each a few cents at grok-4.6 list
price (ESTIMATE: $2.00 / 1M input tokens, $6.00 / 1M output tokens,
reasoning tokens bill as output). `letter=1` adds two writer calls per arm
(one per `image_calendar` / `correction` case) to prove the transcription
still survives the real letter pipeline. Nothing is emailed to a customer
and nothing is written to a customer table; `spawn()` saves one JSON
report to the same disk folder `/admin/oneshot-shadows` already reads.

WHAT THIS IS NOT

Every image in the pack is INVENTED — a made-up parent ("Sam Rivera"), two
made-up kids ("Avery", "Rowan") at a made-up school ("Maple Street
Elementary"). No customer name, photo, or content appears anywhere here.
This also never proves anything about a real parent's real flyer; it
proves whether the SAME twelve invented pictures come back the same way
at two different reasoning efforts, which is the only question a fixed
test pack can honestly answer.
"""

import calendar as _calendar_mod
import io
import json
import os
import random
import re
import threading
import time

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception:  # noqa: BLE001
    Image = None
    ImageDraw = None
    ImageFilter = None
    ImageFont = None

import oneshot_digest

BENCH_EMAIL = 'sam.rivera.bench@example.com'

PROFILE = {'display_name': 'Sam Rivera', 'email': BENCH_EMAIL}

KIDS = [
    {'name': 'Avery', 'grade': 2, 'school': 'Maple Street Elementary',
     'activities': ['soccer']},
    {'name': 'Rowan', 'grade': -1, 'school': 'Maple Street Elementary'},
]

# The reasoning-effort arms this bench knows how to ask for. Values are
# exactly what `sms_media.ocr_image_outcome(reasoning_effort=...)` takes:
# 'default' bypasses the live env flag and asks the provider for nothing
# (today's behavior, whatever the flag says elsewhere); 'low'/'medium'
# ask xAI's native levels; 'budget' probes the ONE control third-party
# typings actually document on this Anthropic-shaped endpoint.
ARMS = {'default': 'default', 'low': 'low', 'medium': 'medium',
        'budget': 'budget:1024'}
DEFAULT_ARMS = ('default', 'low')

# ESTIMATEs, list price, grok-4.6 (AI-cost plan Step E brief). Reasoning
# tokens bill as output tokens, so a `reasoning_tokens` figure is already
# folded into `output_tokens` and never added twice.
_GROK_INPUT_RATE_PER_M = 2.00
_GROK_OUTPUT_RATE_PER_M = 6.00


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------

_FONT_DIR = '/usr/share/fonts/truetype/dejavu'
_BG = (255, 255, 255)
_INK = (26, 26, 31)


def _font(size, bold=False, serif=False):
    """DejaVu at the given size, falling back to Pillow's built-in bitmap
    font when the file isn't where this box normally has it. Never raises
    — a missing font family should shrink the bench's fidelity, not kill
    a background thread the founder never sees fail."""
    name = ('DejaVuSerif-Bold' if (serif and bold) else
            'DejaVuSerif' if serif else
            'DejaVuSans-Bold' if bold else 'DejaVuSans')
    path = os.path.join(_FONT_DIR, name + '.ttf')
    try:
        return ImageFont.truetype(path, size)
    except Exception:  # noqa: BLE001
        try:
            return ImageFont.load_default()
        except Exception:  # noqa: BLE001
            return None


def _png_bytes(im):
    buf = io.BytesIO()
    im.convert('RGB').save(buf, format='PNG')
    return buf.getvalue()


def _wrap(draw, text, font, max_width):
    """Greedy word-wrap using the real glyph widths, so a fact string that
    spans a wrap boundary still lands as consecutive words (and therefore
    a contiguous substring once lines are joined and normalized)."""
    words = text.split()
    lines = []
    cur = ''
    for w in words:
        trial = (cur + ' ' + w).strip()
        bbox = draw.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


# ---------------------------------------------------------------------------
# The pack — twelve invented images, one per category the plan names
# ---------------------------------------------------------------------------

def _case_narrow_flyer():
    w, h = 420, 760
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    headline_font = _font(38, bold=True)
    body_font = _font(20)
    d.text((24, 40), 'FALL', font=headline_font, fill=(190, 60, 50))
    d.text((24, 88), 'FESTIVAL', font=headline_font, fill=(190, 60, 50))
    drawn_lines = ['FALL FESTIVAL']
    body = [
        'Maple Street Elementary',
        'Saturday, October 4',
        '11:00 AM - 2:00 PM',
        'Games, food trucks, pumpkin patch',
        'RSVP by September 27',
    ]
    y = 170
    for line in body:
        d.text((24, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 34
    return {
        'name': 'narrow_flyer', 'category': 'narrow_flyer',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Saturday, October 4', '11:00 AM',
                           'RSVP by September 27'],
        'relations': [],
        'expect_none': False,
    }


def _case_image_calendar():
    year, month = 2025, 10
    w, h = 700, 620
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(26, bold=True)
    hdr_font = _font(15, bold=True)
    day_font = _font(15)
    event_font = _font(12)

    title = f'{_calendar_mod.month_name[month]} {year}'
    d.text((20, 16), title, font=title_font, fill=_INK)

    weekday_names = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
    col_w = (w - 40) / 7
    grid_top = 70
    row_h = 80
    for i, name in enumerate(weekday_names):
        d.text((20 + int(i * col_w) + 4, grid_top - 24), name,
               font=hdr_font, fill=_INK)

    cal = _calendar_mod.Calendar(firstweekday=6)  # weeks start Sunday
    weeks = cal.monthdayscalendar(year, month)

    events = {3: 'Picture Day', 10: 'Early Dismissal',
              17: 'Board Game Night', 24: 'Fall Festival'}

    drawn_lines = [title, ' '.join(weekday_names)]
    for wi, week in enumerate(weeks):
        row_top = grid_top + wi * row_h
        day_line_parts = []
        event_line_parts = []
        for ci, day in enumerate(week):
            if day == 0:
                continue
            x = 20 + int(ci * col_w)
            wd_name = weekday_names[ci]
            label = f'{wd_name} {day}' if day in events else str(day)
            d.text((x + 4, row_top + 2), label, font=day_font, fill=_INK)
            day_line_parts.append(label)
            if day in events:
                ev_text = events[day]
                d.text((x + 4, row_top + 24), ev_text, font=event_font,
                       fill=(30, 90, 160))
                event_line_parts.append(f'{wd_name} {day} - {ev_text}')
        drawn_lines.append(' '.join(day_line_parts))
        if event_line_parts:
            drawn_lines.append(' | '.join(event_line_parts))

    relations = [
        ('Fri 3', 'Picture Day', 40),
        ('Fri 10', 'Early Dismissal', 40),
        ('Fri 17', 'Board Game Night', 40),
        ('Fri 24', 'Fall Festival', 40),
    ]
    return {
        'name': 'image_calendar', 'category': 'image_calendar',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': [fact for _, fact, _ in relations],
        'relations': relations,
        'expect_none': False,
    }


def _case_dense_newsletter():
    w, h = 850, 1100
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    header_font = _font(22, bold=True)
    body_font = _font(15)
    header = 'Maple Street Elementary - Weekly Newsletter'
    d.text((30, 20), header, font=header_font, fill=_INK)

    col1 = [
        "Welcome back to another busy week at Maple Street! We hope "
        "everyone had a restful weekend and is ready for a great week "
        "of learning. Our teachers have been working hard planning "
        "engaging lessons across every grade, and the front office has "
        "a few reminders below that we ask every family to read closely, "
        "since a couple of dates are changing from what was originally "
        "sent home at the start of the month.",
        "The Fifth Grade Chorus Concert has been rescheduled to Thursday, "
        "October 9 at 6:30 PM in the gymnasium, moved from its original "
        "date because of a scheduling conflict with the custodial staff. "
        "Doors open fifteen minutes early and seating is first come, "
        "first served, so plan to arrive a little ahead of time if you "
        "would like a seat near the front.",
    ]
    col2 = [
        "Report cards for the first marking period will go home in "
        "backpacks on Friday, October 17, and teachers will be "
        "available the following week for conferences by appointment. "
        "Sign-up sheets will be posted outside each classroom starting "
        "next Monday, and appointments fill quickly, so please sign up "
        "as soon as the sheets are available if you would like a "
        "specific time slot.",
        "Finally, a reminder that the PTA's used book drive ends "
        "Wednesday, October 22, with donation bins in the front lobby "
        "through the end of the school day. All proceeds support new "
        "titles for the school library, and volunteers are still needed "
        "to help sort donations after school that same week.",
    ]
    col_w = (w - 90) // 2
    drawn_lines = [header]

    y = 70
    for para in col1:
        wrapped = _wrap(d, para, body_font, col_w)
        for line in wrapped:
            d.text((30, y), line, font=body_font, fill=_INK)
            y += 22
        y += 12
        drawn_lines.extend(wrapped)

    y2 = 70
    for para in col2:
        wrapped = _wrap(d, para, body_font, col_w)
        for line in wrapped:
            d.text((30 + col_w + 30, y2), line, font=body_font, fill=_INK)
            y2 += 22
        y2 += 12
        drawn_lines.extend(wrapped)

    return {
        'name': 'dense_newsletter', 'category': 'dense_newsletter',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Thursday, October 9', 'Friday, October 17',
                           'Wednesday, October 22'],
        'relations': [],
        'expect_none': False,
    }


def _case_invitation():
    w, h = 600, 450
    im = Image.new('RGB', (w, h), (255, 248, 240))
    d = ImageDraw.Draw(im)
    title_font = _font(28, bold=True, serif=True)
    body_font = _font(18, serif=True)
    d.text((40, 40), "You're Invited!", font=title_font, fill=(150, 40, 90))
    drawn_lines = ["You're Invited!"]
    body = [
        "Rowan's 7th Birthday Party",
        'Saturday, October 4 at 2:00 PM',
        '123 Maple Street, Springfield',
        'RSVP by September 27',
    ]
    y = 110
    for line in body:
        d.text((40, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 40
    return {
        'name': 'invitation', 'category': 'invitation',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ["Rowan's 7th Birthday Party",
                           'Saturday, October 4 at 2:00 PM',
                           'RSVP by September 27'],
        'relations': [],
        'expect_none': False,
    }


def _case_low_res():
    w, h = 480, 620
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(28, bold=True)
    body_font = _font(19)
    d.text((20, 20), 'WINTER CONCERT', font=title_font, fill=(20, 60, 130))
    drawn_lines = ['WINTER CONCERT']
    body = [
        'Maple Street Elementary',
        'Tuesday, December 9 at 6:00 PM',
        'Gymnasium doors open at 5:45 PM',
    ]
    y = 90
    for line in body:
        d.text((20, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 36

    # Deterministic degradation: shrink to ~300px wide, then back up. Both
    # resizes are ordinary bilinear resampling, so this is byte-identical
    # on every run — unlike PIL.Image.effect_noise, which reseeds itself
    # each call and was ruled out for exactly that reason.
    small = im.resize((300, int(300 * h / w)), Image.BILINEAR)
    low = small.resize((w, h), Image.BILINEAR)

    return {
        'name': 'low_res', 'category': 'low_res',
        'png': _png_bytes(low), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Tuesday, December 9 at 6:00 PM'],
        'relations': [],
        'expect_none': False,
    }


def _case_correction():
    w, h = 480, 300
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(24, bold=True)
    body_font = _font(18)
    d.text((20, 20), 'CORRECTION', font=title_font, fill=(190, 40, 40))
    drawn_lines = ['CORRECTION']
    body_text = ('The Fall Picnic is moved from Friday, September 19 '
                 'to Saturday, September 20, 11:00 AM.')
    wrapped = _wrap(d, body_text, body_font, w - 40)
    y = 70
    for line in wrapped:
        d.text((20, y), line, font=body_font, fill=_INK)
        y += 26
    drawn_lines.extend(wrapped)
    return {
        'name': 'correction', 'category': 'correction',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Friday, September 19', 'Saturday, September 20'],
        'relations': [('moved', 'Saturday, September 20', 60)],
        'expect_none': False,
    }


def _case_decorative():
    w, h = 500, 500
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    for i in range(0, w, 4):
        t = i / w
        r = int(255 * (1 - t) + 40 * t)
        g = int(200 * (1 - t) + 90 * t)
        b = int(120 * (1 - t) + 220 * t)
        d.line([(i, 0), (i, h)], fill=(r, g, b))
    d.ellipse((60, 60, 200, 200), outline=(255, 255, 255), width=6)
    d.polygon([(300, 400), (400, 400), (350, 300)],
              outline=(255, 255, 255), width=6)
    return {
        'name': 'decorative', 'category': 'decorative',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': [],
        'expected_facts': [],
        'relations': [],
        'expect_none': True,
    }


def _case_tiny_logo():
    w, h = 140, 48
    im = Image.new('RGB', (w, h), (240, 240, 245))
    d = ImageDraw.Draw(im)
    font = _font(26, bold=True)
    d.text((14, 8), 'MSE', font=font, fill=(30, 60, 140))
    return {
        'name': 'tiny_logo', 'category': 'tiny_logo',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': ['MSE'],
        'expected_facts': [],
        'relations': [],
        'expect_none': False,
        # xAI's own minimum is 512 total pixels; this is well under it, so
        # 'failed' (provider_rejected) is as legitimate an answer here as
        # 'no_text' or a short 'text' guess — the two arms just need to
        # AGREE, which is what the bench actually checks.
        'accept_statuses': ('no_text', 'text', 'failed'),
    }


def _case_schedule_table():
    w, h = 560, 340
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(21, bold=True)
    body_font = _font(16)
    d.text((20, 16), 'After-School Schedule', font=title_font, fill=_INK)
    drawn_lines = ['After-School Schedule']
    rows = [
        ('Mon', '4:00 PM', 'Soccer Practice', 'Avery'),
        ('Wed', '5:00 PM', 'Piano Lesson', 'Rowan'),
        ('Fri', '4:30 PM', 'Swim Team', 'Avery'),
    ]
    y = 70
    for day, time_, activity, kid in rows:
        line = f'{day}  {time_}  {activity} - {kid}'
        d.text((20, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 34
    return {
        'name': 'schedule_table', 'category': 'schedule_table',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Soccer Practice', 'Piano Lesson', 'Swim Team'],
        'relations': [
            ('Mon', 'Soccer Practice', 30),
            ('Wed', 'Piano Lesson', 30),
            ('Fri', 'Swim Team', 30),
        ],
        'expect_none': False,
    }


def _case_permission_slip():
    w, h = 500, 380
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(21, bold=True)
    body_font = _font(15)
    d.text((20, 16), 'Field Trip Permission Slip', font=title_font, fill=_INK)
    drawn_lines = ['Field Trip Permission Slip']
    body = [
        'Maple Street Elementary - Pumpkin Patch Trip',
        'Cost: $12 cash or check, payable to the school office',
        'Return signed by Thursday, October 2',
        "Child's name: ______________________",
        'Parent signature: ___________________',
    ]
    y = 60
    for line in body:
        d.text((20, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 30
    return {
        'name': 'permission_slip', 'category': 'permission_slip',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Return signed by Thursday, October 2', '$12'],
        'relations': [],
        'expect_none': False,
    }


def _case_photographed_flyer():
    w, h = 500, 640
    im = Image.new('RGB', (w, h), (250, 246, 238))
    d = ImageDraw.Draw(im)
    title_font = _font(26, bold=True)
    body_font = _font(17)
    d.text((24, 30), 'SCIENCE FAIR', font=title_font, fill=(40, 40, 40))
    drawn_lines = ['SCIENCE FAIR']
    body = [
        'Maple Street Elementary Gymnasium',
        'Wednesday, November 12, 6:00-7:30 PM',
        'Projects due to teachers by November 10',
    ]
    y = 90
    for line in body:
        d.text((24, y), line, font=body_font, fill=(40, 40, 40))
        drawn_lines.append(line)
        y += 32

    rotated = im.rotate(3, resample=Image.BICUBIC, expand=True,
                        fillcolor=(250, 246, 238))
    blurred = rotated.filter(ImageFilter.GaussianBlur(radius=0.6))

    # Deterministic speckle: a seeded RNG darkens/lightens a fixed,
    # reproducible set of pixels. PIL.Image.effect_noise reseeds itself
    # per call and is NOT byte-identical across runs, which would make
    # this "fixed" test pack silently non-deterministic.
    rng = random.Random(20260915)
    px = blurred.load()
    bw, bh = blurred.size
    for _ in range(1200):
        x = rng.randrange(bw)
        y2 = rng.randrange(bh)
        r, g, b = px[x, y2]
        delta = rng.randint(-30, 30)
        px[x, y2] = (max(0, min(255, r + delta)),
                    max(0, min(255, g + delta)),
                    max(0, min(255, b + delta)))

    return {
        'name': 'photographed_flyer', 'category': 'photographed_flyer',
        'png': _png_bytes(blurred), 'content_type': 'image/png',
        'width': bw, 'height': bh,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Wednesday, November 12, 6:00-7:30 PM',
                           'Projects due to teachers by November 10'],
        'relations': [],
        'expect_none': False,
    }


def _case_multi_kid_roster():
    w, h = 520, 260
    im = Image.new('RGB', (w, h), _BG)
    d = ImageDraw.Draw(im)
    title_font = _font(21, bold=True)
    body_font = _font(16)
    d.text((20, 16), 'Practice Times This Week', font=title_font, fill=_INK)
    drawn_lines = ['Practice Times This Week']
    rows = [
        ('Avery', 'Soccer practice Tuesdays at 4:00 PM'),
        ('Rowan', 'Swim practice Thursdays at 4:30 PM'),
    ]
    y = 70
    for name, detail in rows:
        line = f'{name}: {detail}'
        d.text((20, y), line, font=body_font, fill=_INK)
        drawn_lines.append(line)
        y += 40
    return {
        'name': 'multi_kid_roster', 'category': 'multi_kid_roster',
        'png': _png_bytes(im), 'content_type': 'image/png',
        'width': w, 'height': h,
        'drawn_lines': drawn_lines,
        'expected_facts': ['Soccer practice Tuesdays at 4:00 PM',
                           'Swim practice Thursdays at 4:30 PM'],
        'relations': [
            ('Avery', '4:00 PM', 40),
            ('Rowan', '4:30 PM', 40),
        ],
        'expect_none': False,
    }


def build_pack():
    """Twelve invented, deterministically-rendered images: one per
    category the AI-cost plan names (narrow flyer, image calendar, dense
    newsletter, invitation, low-res, correction, decorative, tiny logo,
    schedule table, permission slip, photographed flyer, multi-kid
    roster). Rebuilds the PNGs at call time so nothing binary lives in the
    repo; every render is pure (no network, no clock, no unseeded
    randomness), so two calls in the same process produce byte-identical
    bytes."""
    return [
        _case_narrow_flyer(),
        _case_image_calendar(),
        _case_dense_newsletter(),
        _case_invitation(),
        _case_low_res(),
        _case_correction(),
        _case_decorative(),
        _case_tiny_logo(),
        _case_schedule_table(),
        _case_permission_slip(),
        _case_photographed_flyer(),
        _case_multi_kid_roster(),
    ]


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

_KEEP_CHARS_RE = re.compile(r"[^a-z0-9:$/\s]")


def normalize(s):
    """Lowercase, unify curly quotes/dashes, collapse whitespace, and turn
    every character that is not a letter, digit, `:`, `$`, or `/` into a
    SPACE (never delete it outright) — deleting punctuation that sits
    directly between two tokens ("Sept19-Sept20") would weld them into one
    word and break every substring/gap check that follows."""
    s = s or ''
    s = (s.replace('\u2018', "'").replace('\u2019', "'")
          .replace('\u201c', '"').replace('\u201d', '"')
          .replace('\u2013', '-').replace('\u2014', '-'))
    s = s.lower()
    s = _KEEP_CHARS_RE.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def fact_found(transcript, fact):
    nf = normalize(fact)
    if not nf:
        return False
    return nf in normalize(transcript)


def _loose_normalize(s):
    """Same case/quote/dash/punctuation folding as `normalize()`, but
    whitespace RUNS are preserved character-for-character instead of
    being collapsed to one space. `relation_holds` needs this: a real
    visual gap on a rendered image (three spaces between a day number and
    its event, two hundred spaces standing in for "these are nowhere near
    each other") must survive as a real character-count gap, or a
    `max_gap` bound stops meaning anything the moment the transcript gets
    normalized."""
    s = s or ''
    s = (s.replace('\u2018', "'").replace('\u2019', "'")
          .replace('\u201c', '"').replace('\u201d', '"')
          .replace('\u2013', '-').replace('\u2014', '-'))
    s = s.lower()
    return _KEEP_CHARS_RE.sub(' ', s)


def _phrase_positions(loose_text, phrase_normalized, want_end):
    """Every start (or end, if `want_end`) index of `phrase_normalized`
    (already single-spaced by `normalize()`) inside `loose_text`, matching
    its words with ANY run of whitespace between them -- so a phrase that
    was rendered across a line-wrap or a multi-space table cell still
    matches, without pretending the transcript has no real gaps at all."""
    words = [w for w in phrase_normalized.split(' ') if w]
    if not words:
        return []
    pattern = r'\s+'.join(re.escape(w) for w in words)
    matches = list(re.finditer(pattern, loose_text))
    return [m.end() for m in matches] if want_end else [m.start()
                                                          for m in matches]


def relation_holds(transcript, anchor, fact, max_gap):
    """True when some occurrence of `fact` STARTS within `max_gap`
    characters after some occurrence of `anchor` ENDS, measured on a
    whitespace-preserving normalization of `transcript` (see
    `_loose_normalize`) so the bound is measured against real distance,
    not distance-after-whitespace-was-erased. Checks every occurrence of
    both anchor and fact, not just the first, since a calendar or table
    often repeats a short anchor like a day number."""
    loose = _loose_normalize(transcript)
    a = normalize(anchor)
    f = normalize(fact)
    if not a or not f:
        return False
    anchor_ends = _phrase_positions(loose, a, want_end=True)
    if not anchor_ends:
        return False
    fact_starts = _phrase_positions(loose, f, want_end=False)
    if not fact_starts:
        return False
    for end in anchor_ends:
        for start in fact_starts:
            if 0 <= (start - end) <= max_gap:
                return True
    return False


# ---------------------------------------------------------------------------
# Bench run
# ---------------------------------------------------------------------------

def _estimate_cost_usd(input_tokens, output_tokens):
    """ESTIMATE only, grok-4.6 list price. None when neither figure was
    ever reported, so a report can tell "we don't know the cost" apart
    from "the cost was zero"."""
    if input_tokens is None and output_tokens is None:
        return None
    it = input_tokens or 0
    ot = output_tokens or 0
    return round(it / 1_000_000 * _GROK_INPUT_RATE_PER_M
                + ot / 1_000_000 * _GROK_OUTPUT_RATE_PER_M, 6)


def _facts_found_missed(transcript, expected_facts):
    found = [f for f in expected_facts if fact_found(transcript, f)]
    missed = [f for f in expected_facts if f not in found]
    return found, missed


def _relations_failed(transcript, relations):
    failed = []
    for anchor, fact, max_gap in relations:
        if not relation_holds(transcript, anchor, fact, max_gap):
            failed.append({'anchor': anchor, 'fact': fact, 'max_gap': max_gap})
    return failed


def _none_correct(status, expect_none, accept_statuses=None):
    if accept_statuses is not None:
        return status in accept_statuses
    if expect_none:
        return status == 'no_text'
    return status in ('text', 'uncertain')


def _resolved_model_and_provider():
    try:
        import llm_client
        import sms_media
        provider = llm_client.writer_vendor()
        # The exact name the OCR path sends: config model, then the same
        # Claude->Grok remap `make_client` applies. Not `resolve_model(None)`,
        # whose fallback could drift from config.yaml.
        resolved_model = llm_client.resolve_model(sms_media._model())
    except Exception as e:                            # noqa: BLE001
        provider = f'unknown ({e})'
        resolved_model = None
    return provider, resolved_model


_LETTER_CATEGORIES = ('image_calendar', 'correction')


def _letter_dates_from_transcript(transcript, case_name, arm, model=None,
                                  today_iso='2025-09-15'):
    """One writer call over a synthetic email whose body IS the OCR
    transcript, mirroring how the real pipeline hands a texted photo's
    transcription to the writer. Returns {title_or_task.lower(): date}."""
    email = {
        'gmail_id': f'bench-{arm}-{case_name}',
        'sender': 'Maple Street Elementary <office@maplestreet.example.org>',
        'subject': f'Attached: {case_name}',
        'date': 'Mon, 15 Sep 2025 08:00:00 -0400',
        'body': '(image transcription)\n' + (transcript or ''),
    }
    prompt = oneshot_digest.build_oneshot_prompt(
        PROFILE, KIDS, [email], today_iso,
        remember_block='', extra_rules='', one_brain_override=True)
    call_model = oneshot_digest._oneshot_model(model)
    client = oneshot_digest._oneshot_client(call_model)
    kw = oneshot_digest._oneshot_create_kwargs(call_model, prompt)
    resp = oneshot_digest._messages_create(client, **kw)
    try:
        oneshot_digest._log_oneshot_call(resp, 'image_effort_bench',
                                         call_model, None)
    except Exception:                                  # noqa: BLE001
        pass
    text = oneshot_digest._response_text(resp)
    data = oneshot_digest._extract_json(text)
    merged = {}
    for ev in (data.get('events') or []):
        if isinstance(ev, dict) and ev.get('title'):
            merged[str(ev['title']).strip().lower()] = ev.get('date')
    for item in (data.get('action_items') or []):
        if isinstance(item, dict) and item.get('task'):
            merged[str(item['task']).strip().lower()] = item.get('deadline')
    return merged


def _effort_evidence(default_summary, candidate_summary):
    """Was the candidate arm's request actually answered differently by
    the provider? Order of evidence, strongest first: an outright
    rejection of the control; a reported reasoning-token count on both
    sides (the most direct signal); a >20% swing in how much visible
    thinking or output came back (a proxy, when the provider never names
    reasoning tokens at all); otherwise honestly unverifiable."""
    if (candidate_summary.get('rejected_controls') or 0) > 0:
        return {'applied': False, 'outcome': 'rejected',
                'note': 'rejected by endpoint (HTTP 400)'}

    d_rt = default_summary.get('reasoning_tokens')
    c_rt = candidate_summary.get('reasoning_tokens')
    if d_rt is not None and c_rt is not None:
        applied = c_rt < 0.8 * d_rt if d_rt else (c_rt != d_rt)
        return {'applied': applied,
                'outcome': 'applied' if applied else 'not_honored',
                'note': f'reasoning tokens default={d_rt} candidate={c_rt}'}

    d_tc = default_summary.get('thinking_chars_total') or 0
    c_tc = candidate_summary.get('thinking_chars_total') or 0
    d_ot = default_summary.get('output_tokens')
    c_ot = candidate_summary.get('output_tokens')

    def _pct_diff(a, b):
        if not a:
            return None
        return abs(a - b) / a

    tc_diff = _pct_diff(d_tc, c_tc)
    ot_diff = _pct_diff(d_ot, c_ot) if (d_ot is not None
                                        and c_ot is not None) else None
    if ((tc_diff is not None and tc_diff > 0.20)
            or (ot_diff is not None and ot_diff > 0.20)):
        return {'applied': True,
                'note': (f'thinking_chars default={d_tc} candidate={c_tc}; '
                        f'output_tokens default={d_ot} candidate={c_ot}')}

    return {'applied': None,
            'note': ('unverifiable: provider reports no reasoning field '
                    'and outputs are the same size')}


def run(execute=False, arms=DEFAULT_ARMS, repeats=2, letter=False):
    """Dry run by default. `execute=True` actually calls
    `sms_media.ocr_image_outcome` for every (arm, case, repeat); `letter=
    True` additionally runs the `image_calendar` and `correction`
    transcripts through the real writer. Never raises — every model call
    is wrapped so one bad case cannot take the whole report down."""
    try:
        arms = tuple(a for a in (arms or ()) if a in ARMS) or DEFAULT_ARMS
    except Exception:                                  # noqa: BLE001
        arms = DEFAULT_ARMS
    try:
        repeats = max(1, min(10, int(repeats or 1)))
    except (TypeError, ValueError):
        repeats = 2

    pack = build_pack()
    provider, resolved_model = _resolved_model_and_provider()

    if not execute:
        return {
            'bench': 'image_effort_bench',
            'executed': False,
            'provider': provider,
            'model': resolved_model,
            'arms': list(arms),
            'repeats': repeats,
            'pack_summary': [
                {'name': c['name'], 'category': c['category'],
                 'expected_fact_count': len(c['expected_facts']),
                 'relation_count': len(c['relations']),
                 'expect_none': c['expect_none']}
                for c in pack
            ],
            'planned_ocr_calls': len(pack) * len(arms) * repeats,
            'planned_writer_calls': (2 * len(arms)) if letter else 0,
            'note': ('dry run: no model call was made. Pass execute=1 to '
                    'actually call the image reader (and the writer, with '
                    'letter=1) and measure completeness, cost, and whether '
                    'the requested effort was actually applied.'),
        }

    import sms_media

    calls = []
    per_arm = {}
    case_statuses = {arm: {} for arm in arms}          # arm -> case -> [status,...]
    repeat0_transcripts = {arm: {} for arm in arms}     # arm -> case -> text

    for arm in arms:
        agg = {
            'calls': 0, 'attempts_total': 0, 'statuses': {},
            'facts_total': 0, 'facts_missed_total': 0,
            'relations_failed_total': 0, 'none_correct_count': 0,
            'input_tokens': None, 'output_tokens': None,
            'cache_read_input_tokens': None,
            'reasoning_tokens': None, 'reasoning_tokens_seen': False,
            'thinking_chars_total': 0, 'elapsed_s': 0.0,
            'rejected_controls': 0,
            '_missed_by_case': {},
        }
        per_arm[arm] = agg

        for repeat_index in range(repeats):
            for case in pack:
                started = time.monotonic()
                try:
                    outcome = sms_media.ocr_image_outcome(
                        case['png'], case['content_type'],
                        caller='image_effort_bench',
                        reasoning_effort=ARMS[arm])
                except Exception as e:                 # noqa: BLE001
                    elapsed = time.monotonic() - started
                    record = {
                        'arm': arm, 'case': case['name'],
                        'category': case['category'], 'repeat': repeat_index,
                        'status': 'error',
                        'error': f'{type(e).__name__}: {e}',
                    }
                    calls.append(record)
                    agg['calls'] += 1
                    continue
                elapsed = time.monotonic() - started

                text = outcome.text or ''
                found, missed = _facts_found_missed(
                    text, case['expected_facts'])
                rel_failed = _relations_failed(text, case['relations'])
                none_correct = _none_correct(
                    outcome.status, case['expect_none'],
                    case.get('accept_statuses'))

                record = {
                    'arm': arm, 'case': case['name'],
                    'category': case['category'], 'repeat': repeat_index,
                    'status': outcome.status, 'reason': outcome.reason,
                    'attempts': outcome.attempts,
                    'duration_ms': outcome.duration_ms,
                    'usage': outcome.usage,
                    'thinking_chars': outcome.thinking_chars,
                    'reasoning_effort': outcome.reasoning_effort,
                    'facts_found': found, 'facts_missed': missed,
                    'relations_failed': rel_failed,
                    'none_correct': none_correct,
                    'transcript_chars': len(text),
                }
                if missed or rel_failed:
                    record['transcript'] = text[:600]
                calls.append(record)

                agg['calls'] += 1
                agg['attempts_total'] += outcome.attempts
                agg['statuses'][outcome.status] = (
                    agg['statuses'].get(outcome.status, 0) + 1)
                agg['facts_total'] += len(case['expected_facts'])
                agg['facts_missed_total'] += len(missed)
                agg['relations_failed_total'] += len(rel_failed)
                if none_correct:
                    agg['none_correct_count'] += 1
                usage = outcome.usage or {}
                if usage.get('input_tokens') is not None:
                    agg['input_tokens'] = ((agg['input_tokens'] or 0)
                                           + usage['input_tokens'])
                if usage.get('output_tokens') is not None:
                    agg['output_tokens'] = ((agg['output_tokens'] or 0)
                                            + usage['output_tokens'])
                if usage.get('cache_read_input_tokens') is not None:
                    agg['cache_read_input_tokens'] = (
                        (agg['cache_read_input_tokens'] or 0)
                        + usage['cache_read_input_tokens'])
                if usage.get('reasoning_tokens') is not None:
                    agg['reasoning_tokens'] = (
                        (agg['reasoning_tokens'] or 0)
                        + usage['reasoning_tokens'])
                    agg['reasoning_tokens_seen'] = True
                agg['thinking_chars_total'] += outcome.thinking_chars or 0
                agg['elapsed_s'] += elapsed
                if str(outcome.reasoning_effort or '').startswith('rejected:'):
                    agg['rejected_controls'] += 1

                agg['_missed_by_case'].setdefault(
                    case['name'], []).append(set(missed))
                case_statuses[arm].setdefault(
                    case['name'], []).append(outcome.status)
                if repeat_index == 0:
                    repeat0_transcripts[arm][case['name']] = text

    summary = {}
    missed_every_repeat_by_arm = {}
    for arm, agg in per_arm.items():
        missed_in_every_repeat = []
        for case_name, missed_sets in agg['_missed_by_case'].items():
            common = set.intersection(*missed_sets) if missed_sets else set()
            for fact in sorted(common):
                missed_in_every_repeat.append(
                    {'case': case_name, 'fact': fact})
        missed_every_repeat_by_arm[arm] = missed_in_every_repeat

        reasoning_tokens = (agg['reasoning_tokens']
                            if agg['reasoning_tokens_seen'] else None)
        summary[arm] = {
            'calls': agg['calls'],
            'attempts_total': agg['attempts_total'],
            'statuses': agg['statuses'],
            'facts_total': agg['facts_total'],
            'facts_missed_total': agg['facts_missed_total'],
            'missed_in_every_repeat': missed_in_every_repeat,
            'relations_failed_total': agg['relations_failed_total'],
            'none_correct_count': agg['none_correct_count'],
            'input_tokens': agg['input_tokens'],
            'output_tokens': agg['output_tokens'],
            'cache_read_input_tokens': agg['cache_read_input_tokens'],
            'reasoning_tokens': reasoning_tokens,
            'thinking_chars_total': agg['thinking_chars_total'],
            'elapsed_s': round(agg['elapsed_s'], 3),
            'estimated_cost_usd': _estimate_cost_usd(
                agg['input_tokens'], agg['output_tokens']),
            'rejected_controls': agg['rejected_controls'],
        }

    default_arm = 'default' if 'default' in arms else None
    candidate_arm = next((a for a in arms if a != default_arm), None)

    effort_evidence = None
    both_miss = []
    verdict = 'no comparison possible'
    reasons = []
    letter_report = None

    if default_arm and candidate_arm:
        default_summary = summary[default_arm]
        candidate_summary = summary[candidate_arm]
        effort_evidence = _effort_evidence(default_summary, candidate_summary)

        default_missed = {(m['case'], m['fact'])
                          for m in missed_every_repeat_by_arm[default_arm]}
        candidate_missed = {(m['case'], m['fact'])
                            for m in missed_every_repeat_by_arm[candidate_arm]}
        candidate_only = []
        for cf in sorted(candidate_missed):
            if cf in default_missed:
                both_miss.append({'case': cf[0], 'fact': cf[1]})
            else:
                candidate_only.append({'case': cf[0], 'fact': cf[1]})

        passes = True
        if effort_evidence.get('applied') is not True:
            passes = False
            if effort_evidence.get('applied') is None:
                reasons.append('effort not verifiably applied')
            elif effort_evidence.get('outcome') == 'rejected':
                reasons.append('endpoint rejected the control ('
                               + effort_evidence.get('note', '') + ')')
            else:
                reasons.append('endpoint accepted the control but did not '
                               'honor it (' + effort_evidence.get('note', '')
                               + ')')
        if candidate_only:
            passes = False
            reasons.append('candidate missed facts the default always '
                           f'found: {candidate_only}')
        if (candidate_summary['relations_failed_total']
                > default_summary['relations_failed_total']):
            passes = False
            reasons.append('candidate failed more relations than default '
                           f"({candidate_summary['relations_failed_total']} "
                           f"vs {default_summary['relations_failed_total']})")
        if (candidate_summary['none_correct_count']
                < default_summary['none_correct_count']):
            passes = False
            reasons.append('candidate got fewer "found nothing / found '
                           'something" calls right than default '
                           f"({candidate_summary['none_correct_count']} vs "
                           f"{default_summary['none_correct_count']})")

        tiny_logo_default = case_statuses.get(default_arm, {}).get(
            'tiny_logo', [])
        tiny_logo_candidate = case_statuses.get(candidate_arm, {}).get(
            'tiny_logo', [])
        tiny_logo_agree = (set(tiny_logo_default) == set(tiny_logo_candidate))
        if not tiny_logo_agree:
            passes = False
            reasons.append('tiny_logo status disagreed between arms '
                           f'(default={tiny_logo_default} '
                           f'candidate={tiny_logo_candidate})')

        cand_cost = candidate_summary.get('estimated_cost_usd')
        def_cost = default_summary.get('estimated_cost_usd')
        if cand_cost is None or def_cost is None or not (cand_cost < def_cost):
            passes = False
            reasons.append('candidate estimated cost was not lower than '
                           f'default (candidate={cand_cost} default={def_cost})')

        if letter:
            letter_cases = [c for c in pack
                            if c['category'] in _LETTER_CATEGORIES]
            letter_results = {}
            letter_errors = {}
            for a in (default_arm, candidate_arm):
                for case in letter_cases:
                    transcript = repeat0_transcripts.get(a, {}).get(
                        case['name'], '')
                    try:
                        letter_results[(a, case['name'])] = (
                            _letter_dates_from_transcript(
                                transcript, case['name'], a))
                    except Exception as e:              # noqa: BLE001
                        letter_errors[(a, case['name'])] = (
                            f'{type(e).__name__}: {e}')

            mismatches = []
            for case in letter_cases:
                d = letter_results.get((default_arm, case['name']), {})
                c = letter_results.get((candidate_arm, case['name']), {})
                for title in sorted(set(d) | set(c)):
                    if title in d and title in c:
                        if d[title] != c[title]:
                            mismatches.append({
                                'case': case['name'], 'title': title,
                                'default_date': d[title],
                                'candidate_date': c[title],
                            })
                    else:
                        mismatches.append({
                            'case': case['name'], 'title': title,
                            'only_in': default_arm if title in d
                            else candidate_arm,
                        })
            letter_report = {
                'letter_date_mismatches': mismatches,
                'errors': {f'{a}:{c}': e
                          for (a, c), e in letter_errors.items()},
            }
            if mismatches:
                passes = False
                reasons.append(f'letter-pipeline date mismatches: '
                               f'{mismatches}')

        if passes:
            verdict = 'passes'
        elif effort_evidence.get('outcome') == 'rejected':
            verdict = 'keep current reasoning: endpoint rejected the control'
        elif effort_evidence.get('applied') is False:
            verdict = ('keep current reasoning: endpoint accepted the '
                       'control but did not honor it')
        elif effort_evidence.get('applied') is None:
            verdict = ('keep current reasoning: effort not verifiably '
                      'applied')
        else:
            verdict = 'keep current reasoning'
    else:
        reasons.append("need both a 'default' arm and exactly one other "
                       "arm to compute a verdict")

    report = {
        'bench': 'image_effort_bench',
        'executed': True,
        'provider': provider,
        'model': resolved_model,
        'arms': list(arms),
        'repeats': repeats,
        'calls': calls,
        'summary': summary,
        'default_arm': default_arm,
        'candidate_arm': candidate_arm,
        'effort_evidence': effort_evidence,
        'both_miss': both_miss,
        'verdict': verdict,
        'reasons': reasons,
    }
    if letter_report is not None:
        report['letter'] = letter_report
    return report


def spawn(**kwargs):
    """Background daemon thread: run(execute=True, ...), then save one
    JSON artifact to the report store (R2, or the shadow folder locally). Fire-and-forget — the
    caller (an admin route) returns immediately."""

    def _run():
        print(f'[image-effort-bench] starting arms={kwargs.get("arms")} '
              f'repeats={kwargs.get("repeats")} letter={kwargs.get("letter")}')
        try:
            report = run(execute=True, **kwargs)
            verdict = report.get('verdict', 'unknown')
            payload = json.dumps(report, indent=1, default=str)
            escaped = payload.replace('&', '&amp;').replace('<', '&lt;')
            oneshot_digest.save_shadow_artifact(
                oneshot_digest.FOUNDER_SHADOW_TO,
                f'[image effort bench] {verdict}',
                f'<pre>{escaped}</pre>',
            )
            print(f'[image-effort-bench] done verdict={verdict}')
        except Exception as e:                          # noqa: BLE001
            print(f'[image-effort-bench] thread failed: '
                  f'{type(e).__name__}: {e}')
            try:
                oneshot_digest.save_shadow_artifact(
                    oneshot_digest.FOUNDER_SHADOW_TO,
                    '[image effort bench failed]',
                    f'<pre>{type(e).__name__}: {e}</pre>',
                )
            except Exception:                           # noqa: BLE001
                pass

    t = threading.Thread(target=_run, name='image-effort-bench', daemon=True)
    t.start()
    print(f'[image-effort-bench] spawned arms={kwargs.get("arms")} '
          f'repeats={kwargs.get("repeats")} letter={kwargs.get("letter")}')
    return t
