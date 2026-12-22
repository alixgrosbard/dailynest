"""A more realistic set of picture-read test flyers (cost cut, Dec 2026).

These are SYNTHETIC pictures of made-up schools and people, built to look
like what parents really text in: a phone photo of a paper flyer, a note in
pen on lined paper, a two column newsletter, a printed table, a party
invitation, a dark mode chat screenshot, words over a photograph, and a
camp form filled in by hand. They are not real families' flyers. Nothing
printed on them belongs to a real family, child, school or phone number.
Two of the ten are mock pictures that are already committed in the repo
(`tests/fixtures/sms_mocks/flyer_early_dismissal.png` and
`static/class-chat/shot-flyer.png`); the other eight are drawn here with
Pillow, deterministically (a fixed seed per flyer), with no fonts or binary
files added to the repo.

Each spec has the same shape as `flyer_checks.FLYERS` (`name`, `lines`,
`facts`) plus `traits` and either `render` (a drawn flyer) or `file` (a
committed picture). `lines` is exactly what the picture prints, in reading
order, so `flyer_checks.check_read` can score a model's transcription of the
picture against `facts`.

Every piece of text on a drawn flyer goes through `_typed` or `_hand`, which
record the whole string before drawing it, so `drawn_strings(spec)` proves
the picture prints exactly the spec's lines and nothing more.
"""

from __future__ import annotations

import io
import math
import os
import random
import re

import flyer_checks as fc
from flyer_checks import _d, _t, _w, _x

try:
    from PIL import (Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter,
                     ImageFont)
except ImportError:  # pragma: no cover
    Image = None

_ROOT = os.path.dirname(os.path.abspath(__file__))


def _m(label, value):
    return {'kind': 'money', 'label': label, 'value': value}


FLYERS = [
    {'name': 'mock_early_dismissal_notice',
     'file': 'tests/fixtures/sms_mocks/flyer_early_dismissal.png',
     'traits': ('mock_file', 'multiple_dates', 'am_pm'),
     'lines': ['MAPLE GROVE ELEMENTARY', 'Parent-Teacher Conference Week',
               'Early Dismissal: Thursday, August 13',
               'Students will be dismissed at 12:15 PM each day, Tuesday '
               'through Friday.',
               'Bus routes run 3 hours early. Aftercare is closed all week.',
               'Action needed: Sign up for your conference slot by Monday, '
               'August 10. Return the yellow form with your child.'],
     'facts': [_x('school: Maple Grove', 'maple grove'),
               _x('conference week', 'conference'),
               _d('early dismissal Aug 13 (next to "dismissal")', 8, 13,
                  near='dismissal'),
               _w('dismissal day Thursday (next to "dismissal")', 'thu',
                  near='dismissal'),
               _t('dismissed 12:15 PM (next to "dismissed")', 12, 15,
                  near='dismissed'),
               _w('from Tuesday (next to "dismissed")', 'tue',
                  near='dismissed'),
               # Friday needs no anchor: any swap that moves it also moves an
               # anchored weekday, and _tied_to reads only the first weekday
               # after a keyword.
               _w('through Friday', 'fri'),
               _x('bus routes early', 'bus'),
               _x('aftercare closed', 'aftercare'),
               _d('sign up by Aug 10 (next to "slot")', 8, 10, near='slot'),
               _w('sign up by Monday (next to "slot")', 'mon', near='slot'),
               _x('yellow form', 'yellow form')]},
    {'name': 'mock_soccer_schedule_photo',
     'file': 'static/class-chat/shot-flyer.png',
     'traits': ('mock_file', 'photo', 'table', 'multiple_dates'),
     'lines': ['FALL 2026', 'Fall Soccer League Schedule',
               'U10 \u00b7 Saturday mornings',
               'Sat Sep 5 Riverside Park, Field 3',
               'Sat Sep 12 Prospect Park, Parade Ground 4',
               'Sat Sep 19 Van Cortlandt Park, Field 7',
               'Sat Sep 26 Central Park, North Meadow 2',
               'Sat Oct 3 Inwood Hill Park, Field A'],
     'facts': [_x('soccer league schedule', 'soccer league'),
               _x('U10', 'u10'), _w('Saturdays', 'sat'),
               _w('Saturday Sep 5 (with Sep 5)', 'sat', on=(9, 5)),
               _w('Saturday Sep 12 (with Sep 12)', 'sat', on=(9, 12)),
               _w('Saturday Sep 19 (with Sep 19)', 'sat', on=(9, 19)),
               _w('Saturday Sep 26 (with Sep 26)', 'sat', on=(9, 26)),
               _w('Saturday Oct 3 (with Oct 3)', 'sat', on=(10, 3)),
               _d('Sep 5', 9, 5), _d('Sep 12', 9, 12), _d('Sep 19', 9, 19),
               _d('Sep 26', 9, 26), _d('Oct 3', 10, 3),
               _x('Riverside Park', 'riverside park'),
               _x('Prospect Park', 'prospect park'),
               _x('Van Cortlandt Park', 'van cortlandt'),
               _x('Central Park', 'central park'),
               _x('Inwood Hill Park', 'inwood hill')]},
    {'name': 'phone_photo_pta_flyer', 'render': 'phone_photo_pta',
     'traits': ('photo', 'multiple_dates', 'am_pm'),
     'lines': ['CEDAR HOLLOW PTA', 'Family Science Night',
               'Thursday, January 14, 2027', '6:00 PM - 7:30 PM',
               'School gym, use the side doors',
               'Pizza $3 a slice, cash only', 'RSVP by Friday, January 8'],
     'facts': [_x('host: Cedar Hollow', 'cedar hollow'),
               _x('event: science night', 'science night'),
               _d('event date Jan 14', 1, 14),
               _w('weekday Thursday (with Jan 14)', 'thu', on=(1, 14)),
               _t('starts 6:00 PM', 18, 0, before=(19, 30)),
               _t('ends 7:30 PM', 19, 30, after=(18, 0)),
               _x('place: gym', 'gym'), _x('side doors', 'side doors'),
               _m('pizza $3', 3.0), _x('cash only', 'cash only'),
               _d('RSVP by Jan 8 (next to "rsvp")', 1, 8, near='rsvp'),
               _w('RSVP day Friday (next to "rsvp")', 'fri', near='rsvp')]},
    {'name': 'handwritten_teacher_note', 'render': 'teacher_note',
     'traits': ('handwriting', 'multiple_dates', 'am_pm'),
     'lines': ['Dear Room 12 families,',
               'Our apple orchard trip is Friday, Oct 23.',
               'Bus leaves at 8:40 AM, back by 2:15 PM.',
               'Please send $12 in an envelope by Tuesday, Oct 20.',
               'Wear boots!', 'Ms. Okafor'],
     'facts': [_x('room 12', 'room 12'),
               _x('apple orchard trip', 'orchard'),
               _d('trip Oct 23 (next to "trip")', 10, 23, near='trip'),
               _w('trip day Friday (next to "trip")', 'fri', near='trip'),
               _t('bus leaves 8:40 AM (next to "bus")', 8, 40, near='bus'),
               _t('back by 2:15 PM (next to "back")', 14, 15, near='back'),
               _m('send $12', 12.0),
               _d('money due Oct 20 (next to "envelope")', 10, 20,
                  near='envelope'),
               _w('due day Tuesday (next to "envelope")', 'tue',
                  near='envelope'),
               _x('wear boots', 'boots'),
               _x('signed Ms. Okafor', 'okafor')]},
    {'name': 'two_column_newsletter', 'render': 'newsletter',
     'traits': ('messy_layout', 'multiple_dates', 'am_pm'),
     'lines': ['THE BIRCHWOOD BULLETIN', 'Week of November 2',
               'Book drive ends Friday, Nov 6.',
               'Drop books in the lobby bin.',
               'Picture retakes: Tuesday, Nov 10, 9:15 AM.',
               'No school Wednesday, Nov 11.', 'DATES TO REMEMBER',
               'Nov 13 - Report cards go home',
               'Nov 19 - Math night, 6:30 PM, cafeteria',
               'Nov 25 - Early dismissal at 12:00 PM'],
     'facts': [_x('title: Birchwood Bulletin', 'birchwood'),
               _d('week of Nov 2', 11, 2),
               _d('book drive ends Nov 6 (next to "book drive")', 11, 6,
                  near='book drive'),
               _w('book drive Friday (next to "book drive")', 'fri',
                  near='book drive'),
               _x('lobby bin', 'lobby'),
               _d('retakes Nov 10 (next to "retakes")', 11, 10,
                  near='retakes'),
               _w('retakes Tuesday (next to "retakes")', 'tue',
                  near='retakes'),
               _t('retakes 9:15 AM (next to "retakes")', 9, 15,
                  near='retakes'),
               _d('no school Nov 11 (next to "no school")', 11, 11,
                  near='no school'),
               _w('no school Wednesday (next to "no school")', 'wed',
                  near='no school'),
               _d('report cards Nov 13 (next to "report cards")', 11, 13,
                  near='report cards'),
               _d('math night Nov 19 (next to "math night")', 11, 19,
                  near='math night'),
               _t('math night 6:30 PM (next to "math night")', 18, 30,
                  near='math night'),
               _x('cafeteria', 'cafeteria'),
               _d('early dismissal Nov 25 (next to "early dismissal")', 11,
                  25, near='early dismissal'),
               _t('early dismissal 12:00 PM (next to "early dismissal")', 12,
                  0, near='early dismissal')]},
    {'name': 'sports_schedule_table', 'render': 'schedule_table',
     'traits': ('table', 'messy_layout', 'multiple_dates', 'am_pm'),
     'lines': ['LAKESIDE LITTLE LEAGUE', 'Spring 2027 - Tigers (Ages 7-8)',
               'DATE', 'TIME', 'OPPONENT', 'FIELD',
               'Sat Apr 10', '9:00 AM', 'Otters', 'Field 2',
               'Sat Apr 17', '11:30 AM', 'Hawks', 'Field 1',
               'Wed Apr 21', '5:45 PM', 'Comets', 'Field 3',
               'Sat Apr 24', '1:00 PM', 'Bears', 'Field 2',
               'Snack schedule is on the back'],
     'facts': [_x('league: Lakeside', 'lakeside'), _x('team: Tigers', 'tigers'),
               _d('Apr 10', 4, 10), _d('Apr 17', 4, 17), _d('Apr 21', 4, 21),
               _d('Apr 24', 4, 24),
               _w('Saturday Apr 10 (with Apr 10)', 'sat', on=(4, 10)),
               _w('Saturday Apr 17 (with Apr 17)', 'sat', on=(4, 17)),
               _w('Wednesday Apr 21 (with Apr 21)', 'wed', on=(4, 21)),
               _w('Saturday Apr 24 (with Apr 24)', 'sat', on=(4, 24)),
               _t('9:00 AM', 9, 0), _t('11:30 AM', 11, 30),
               _t('5:45 PM', 17, 45), _t('1:00 PM', 13, 0),
               _x('Otters', 'otters'), _x('Hawks', 'hawks'),
               _x('Comets', 'comets'), _x('Bears', 'bears'),
               _x('snack schedule', 'snack')]},
    {'name': 'birthday_invite', 'render': 'invite',
     'traits': ('messy_layout', 'multiple_dates', 'am_pm'),
     'lines': ["You're invited!", 'Milo is turning 6',
               'Saturday, March 6, 2027', '2:00 PM to 4:00 PM',
               'Bounce Barn, 41 Quarry Road', 'RSVP to Dana by Feb 27',
               'Text 555-0142', 'Socks required'],
     'facts': [_x('birthday child Milo', 'milo'),
               _x('turning 6', 'turning 6', 'turns 6', '6th birthday'),
               _d('party date Mar 6', 3, 6),
               _w('weekday Saturday (with Mar 6)', 'sat', on=(3, 6)),
               _t('starts 2:00 PM', 14, 0, before=(16, 0)),
               _t('ends 4:00 PM', 16, 0, after=(14, 0)),
               _x('place: Bounce Barn', 'bounce barn'),
               _x('address: Quarry Road', 'quarry road'),
               _d('RSVP by Feb 27 (next to "rsvp")', 2, 27, near='rsvp'),
               _x('RSVP to Dana', 'dana'), _x('phone 555-0142', '555-0142'),
               _x('socks required', 'socks')]},
    {'name': 'chat_screenshot_reminder', 'render': 'chat',
     'traits': ('screenshot', 'multiple_dates', 'am_pm'),
     'lines': ['Class 2B Parents',
               'Reminder: early dismissal Wednesday Nov 25 at 11:45 AM',
               'No aftercare that day', 'Thanks! Will pick up at 11:45 AM',
               'Also the coat drive ends Dec 4'],
     'facts': [_x('chat: Class 2B', 'class 2b'),
               _d('early dismissal Nov 25 (next to "dismissal")', 11, 25,
                  near='dismissal'),
               _w('dismissal Wednesday (next to "dismissal")', 'wed',
                  near='dismissal'),
               _t('dismissal 11:45 AM (next to "dismissal")', 11, 45,
                  near='dismissal'),
               _x('no aftercare', 'aftercare'), _x('coat drive', 'coat drive'),
               _d('coat drive ends Dec 4 (next to "coat drive")', 12, 4,
                  near='coat drive')]},
    {'name': 'picture_day_photo_overlay', 'render': 'photo_overlay',
     'traits': ('photo', 'low_contrast', 'messy_layout', 'multiple_dates',
                'am_pm'),
     'lines': ['PICTURE DAY', 'Tuesday, October 6',
               'Kindergarten 8:30 AM', 'First and second grade 9:45 AM',
               'Third to fifth grade 1:15 PM',
               'Retakes Thursday, November 12', 'Order online by October 2',
               'NEW DATE'],
     'facts': [_x('event: picture day', 'picture day'),
               _d('picture day Oct 6', 10, 6),
               _w('picture day Tuesday (with Oct 6)', 'tue', on=(10, 6)),
               _t('kindergarten 8:30 AM (next to "kindergarten")', 8, 30,
                  near='kindergarten'),
               _t('first and second grade 9:45 AM (next to "second grade")',
                  9, 45, near='second grade'),
               _t('third to fifth grade 1:15 PM (next to "fifth grade")', 13,
                  15, near='fifth grade'),
               _d('retakes Nov 12 (next to "retakes")', 11, 12,
                  near='retakes'),
               _w('retakes Thursday (next to "retakes")', 'thu',
                  near='retakes'),
               _d('order by Oct 2 (next to "order")', 10, 2, near='order'),
               _x('sticker: new date', 'new date')]},
    {'name': 'camp_form_handwritten_fill', 'render': 'camp_form',
     'traits': ('handwriting', 'messy_layout', 'multiple_dates', 'am_pm',
                'photo'),
     'lines': ['PINE RIDGE DAY CAMP', 'Summer 2027 Confirmation',
               'Camper: Juniper A.', 'Session: July 12 - July 23',
               'Drop-off: 8:30 AM', 'Pick-up: 3:45 PM',
               'Balance due: $150 by June 1',
               'Bring: swimsuit, towel, water bottle',
               'Questions? Call 555-0199'],
     'facts': [_x('camp: Pine Ridge', 'pine ridge'),
               _x('camper Juniper', 'juniper'),
               _d('session starts Jul 12 (next to "session")', 7, 12,
                  near='session'),
               _d('session ends Jul 23', 7, 23),
               _t('drop-off 8:30 AM (next to "drop")', 8, 30, near='drop'),
               _t('pick-up 3:45 PM (next to "pick")', 15, 45, near='pick'),
               _m('balance $150', 150.0),
               _d('balance due Jun 1 (next to "balance")', 6, 1,
                  near='balance'),
               _x('bring swimsuit', 'swimsuit'), _x('bring towel', 'towel'),
               _x('bring water bottle', 'water bottle'),
               _x('phone 555-0199', '555-0199')]},
]


# ---------------------------------------------------------------------------
# Fonts and text. Every string goes through _typed or _hand.
# ---------------------------------------------------------------------------

_DEJAVU = '/usr/share/fonts/truetype/dejavu/'
_LIBERATION = '/usr/share/fonts/truetype/liberation/'
_FONT_PATHS = {
    'regular': [_DEJAVU + 'DejaVuSans.ttf',
                _LIBERATION + 'LiberationSans-Regular.ttf'],
    'bold': [_DEJAVU + 'DejaVuSans-Bold.ttf',
             _LIBERATION + 'LiberationSans-Bold.ttf'],
    'serif': [_DEJAVU + 'DejaVuSerif.ttf',
              _LIBERATION + 'LiberationSerif-Regular.ttf'],
}


def _font(size, style='regular'):
    for path in _FONT_PATHS.get(style, _FONT_PATHS['regular']):
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


class _Ctx:
    """What a renderer draws on: the picture, its pen, the seeded Random and
    the list of every string drawn so far."""

    def __init__(self, img, rnd, drawn):
        self.img = img
        self.draw = ImageDraw.Draw(img)
        self.rnd = rnd
        self.drawn = drawn


def _line_height(font):
    try:
        asc, desc = font.getmetrics()
        return asc + desc
    except AttributeError:
        return int(font.getbbox('Ag')[3] * 1.2)


def _fit(ctx, text, left, width, max_width):
    """The guard behind the one-visual-line rule: a string wider than the box
    it was given, or one that would run off the picture, is a bug."""
    assert width <= max_width, (
        f'{text!r} is {width:.0f}px wide but its box allows {max_width}px')
    assert left >= 0 and left + width <= ctx.img.width, (
        f'{text!r} runs off the picture ({left:.0f} to {left + width:.0f} of '
        f'{ctx.img.width}px)')


def _left_edge(x, width, align):
    return x - width / 2 if align == 'center' else x - width if align == 'right' else x


def _typed(ctx, xy, text, font, fill, max_width, align='left', shadow=None):
    """Draw one string on one visual line and return the y just below it.
    xy[0] is the left edge, the centre or the right edge, depending on
    align. max_width is the width of the box the string must fit in;
    shadow is (dx, dy, colour)."""
    x, y = xy
    width = font.getlength(text)
    left = _left_edge(x, width, align)
    _fit(ctx, text, left, width, max_width)
    ctx.drawn.append(text)
    if shadow:
        ctx.draw.text((left + shadow[0], y + shadow[1]), text, font=font,
                      fill=shadow[2])
    ctx.draw.text((left, y), text, font=font, fill=fill)
    return y + _line_height(font)


def _jitter_ink(rnd, fill):
    return tuple(max(0, min(255, c + rnd.randint(-12, 12))) for c in fill[:3])


def _hand_char(ctx, ch, font, size, pos, adv, ink, slant, scale, angle):
    rnd = ctx.rnd
    pad = int(size * 0.45)
    tw, th = int(adv) + 2 * pad, int(size * 1.3) + 2 * pad
    tile = Image.new('RGBA', (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(tile).text((pad, pad), ch, font=font,
                              fill=_jitter_ink(rnd, ink) + (255,))
    tile = tile.transform(tile.size, Image.Transform.AFFINE,
                          (1, slant, -slant * th / 2, 0, 1, 0),
                          Image.Resampling.BICUBIC)
    tile = tile.resize((max(1, round(tw * scale)), max(1, round(th * scale))),
                       Image.Resampling.BICUBIC)
    tile = tile.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    cx = pos[0] - pad + tw / 2
    cy = pos[1] - pad + th / 2
    ctx.img.paste(tile, (round(cx - tile.width / 2), round(cy - tile.height / 2)),
                  tile)


def _hand(ctx, xy, text, size, fill, max_width, align='left', serif=False):
    """Draw one string on one visual line in handwriting-like pen and return
    the y just below it. Each character is sheared, rotated, scaled and
    nudged off the baseline, the letter spacing is uneven, and the whole line
    drifts up or down a few pixels. Spacing, align and max_width work as in
    _typed."""
    rnd = ctx.rnd
    font = _font(size, 'serif' if serif else 'regular')
    x0, y = xy
    slant = rnd.uniform(0.18, 0.28)
    drift = rnd.uniform(-5, 5)
    marks = []
    for ch in text:
        scale = rnd.uniform(0.90, 1.12)
        adv = font.getlength(ch) * (0.6 + 0.4 * scale) * rnd.uniform(0.96, 1.07)
        marks.append((ch, adv, scale))
    total = sum(adv for _, adv, _ in marks)
    left = _left_edge(x0, total, align)
    _fit(ctx, text, left, total, max_width)
    ctx.drawn.append(text)
    x = left
    wobble = 0.0
    for ch, adv, scale in marks:
        wobble = max(-3.0, min(3.0, wobble + rnd.uniform(-1.6, 1.6)))
        if ch != ' ':
            dy = wobble + drift * (x - left) / max(total, 1)
            _hand_char(ctx, ch, font, size, (x, y + dy), adv, fill,
                       slant + rnd.uniform(-0.03, 0.03), scale,
                       rnd.uniform(-6, 6))
        x += adv
    return y + _line_height(font)


# ---------------------------------------------------------------------------
# Picture effects
# ---------------------------------------------------------------------------

def _png(img):
    buf = io.BytesIO()
    img.convert('RGB').save(buf, 'PNG')
    return buf.getvalue()


def _sensor_noise(img, rnd, amount):
    if not amount:
        return img
    raw = Image.frombytes('L', img.size, rnd.randbytes(img.width * img.height))
    shifted = raw.point(lambda v: 128 + (v - 128) * amount // 128)
    return ImageChops.add(img, Image.merge('RGB', (shifted,) * 3), 1.0, -128)


def _desk(size, rnd):
    desk = Image.new('RGB', size, (118, 86, 58))
    d = ImageDraw.Draw(desk)
    y = 0
    while y < size[1]:
        band = rnd.randint(5, 30)
        shade = rnd.randint(-14, 14)
        d.rectangle((0, y, size[0], y + band),
                    fill=(118 + shade, 86 + shade, 58 + shade // 2))
        y += band
    for _ in range(40):
        yy = rnd.randrange(size[1])
        d.line((0, yy, size[0], yy + rnd.randint(-3, 3)), fill=(80, 56, 36),
               width=1)
    return desk.filter(ImageFilter.GaussianBlur(1.2))


def _as_phone_photo(page, rnd, angle=None, skew=0.025, margin=70,
                    quality=60, blur=0.6, noise=14, darkest=0.62):
    """A flat page laid on a wood-like desk and shot with a phone: drop
    shadow, a few degrees of tilt, mild perspective, lighting that falls off
    toward one corner, a touch of blur and sensor noise, saved as JPEG."""
    page = page.convert('RGBA')
    pw, ph = page.size
    pad = int(max(pw, ph) * 0.04)
    padded = Image.new('RGBA', (pw + 2 * pad, ph + 2 * pad), (0, 0, 0, 0))
    padded.paste(page, (pad, pad))
    w, h = padded.size

    def j():
        return rnd.uniform(-skew, skew)

    quad = (j() * w, j() * h, j() * w, h + j() * h,
            w + j() * w, h + j() * h, w + j() * w, j() * h)
    warped = padded.transform((w, h), Image.Transform.QUAD, quad,
                              Image.Resampling.BICUBIC)
    if angle is None:
        angle = rnd.uniform(2, 5) * rnd.choice((-1, 1))
    warped = warped.rotate(angle, resample=Image.Resampling.BICUBIC,
                           expand=True)

    size = (warped.width + 2 * margin, warped.height + 2 * margin)
    desk = _desk(size, rnd)
    shadow = Image.new('L', size, 0)
    shadow.paste(warped.getchannel('A').point(lambda v: v * 6 // 10),
                 (margin + 14, margin + 22))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    desk.paste((0, 0, 0), (0, 0) + size, shadow)
    desk.paste(warped.convert('RGB'), (margin, margin), warped.getchannel('A'))

    bright = Image.radial_gradient('L').point(lambda v: 255 - v)
    bright = bright.resize((int(size[0] * 2.2), int(size[1] * 2.2)),
                           Image.Resampling.BICUBIC)
    ox = int(size[0] * (0.30 if rnd.random() < 0.5 else 0.55))
    oy = int(size[1] * 0.25)
    bright = bright.crop((ox, oy, ox + size[0], oy + size[1]))
    dark = ImageEnhance.Brightness(desk).enhance(darkest)
    desk = Image.composite(desk, dark, bright)
    if blur:
        desk = desk.filter(ImageFilter.GaussianBlur(blur))
    desk = _sensor_noise(desk, rnd, noise)
    buf = io.BytesIO()
    desk.save(buf, 'JPEG', quality=quality)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# The eight drawn flyers. Each renderer draws spec['lines'] by index.
# ---------------------------------------------------------------------------

def _render_phone_photo_pta(spec, ctx_factory):
    ctx = ctx_factory((1100, 1000), (253, 251, 244))
    L = spec['lines']
    ctx.draw.rectangle((0, 0, 1100, 150), fill=(46, 110, 168))
    for cx, cy, r in ((985, 75, 42), (905, 40, 16), (1040, 128, 12)):
        ctx.draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 211, 77))
    _typed(ctx, (60, 44), L[0], _font(56, 'bold'), (255, 255, 255), 780)
    _typed(ctx, (60, 200), L[1], _font(80, 'bold'), (30, 40, 70), 980)
    y = _typed(ctx, (60, 340), L[2], _font(46, 'bold'), (176, 52, 40), 980)
    y = _typed(ctx, (60, y + 22), L[3], _font(46, 'bold'), (176, 52, 40), 980)
    y = _typed(ctx, (60, y + 60), L[4], _font(36), (35, 35, 35), 780)
    y = _typed(ctx, (60, y + 26), L[5], _font(36), (35, 35, 35), 780)
    _typed(ctx, (60, y + 56), L[6], _font(40, 'bold'), (20, 110, 70), 780)
    flask = [(930, 520), (930, 640), (860, 800), (870, 840), (1030, 840),
             (1040, 800), (970, 640), (970, 520)]
    ctx.draw.polygon(flask, outline=(46, 110, 168), fill=(214, 236, 250))
    ctx.draw.rectangle((922, 504, 978, 522), fill=(46, 110, 168))
    ctx.draw.polygon([(885, 770), (1015, 770), (1030, 830), (872, 830)],
                     fill=(120, 200, 140))
    for bx, by, br in ((920, 735, 14), (968, 705, 10), (990, 745, 12)):
        ctx.draw.ellipse((bx - br, by - br, bx + br, by + br),
                         outline=(40, 120, 70), width=3)
    return ctx


def _render_teacher_note(spec, ctx_factory):
    width, height = 1500, 1000
    ctx = ctx_factory((width, height), (252, 248, 232))
    L = spec['lines']
    spacing, first = 92, 170
    y = first
    while y < height:
        ctx.draw.line((0, y, width, y), fill=(168, 198, 226), width=3)
        y += spacing
    ctx.draw.line((150, 0, 150, height), fill=(214, 92, 92), width=4)
    ctx.draw.line((156, 0, 156, height), fill=(214, 92, 92), width=2)
    for hy in (140, 500, 860):
        ctx.draw.ellipse((40, hy - 22, 84, hy + 22), fill=(120, 112, 100))
    pen = (28, 40, 120)
    size = 46
    top = first - int(size * 1.0)
    rows = [0, 1, 2, 3, 4, 6]
    for i, (text, row) in enumerate(zip(L, rows)):
        if i < len(L) - 1:
            _hand(ctx, (190, top + row * spacing), text, size, pen, 1260)
        else:
            _hand(ctx, (900, top + row * spacing), text, size, pen, 480)
    return ctx


def _star(center, outer, inner, points=5):
    cx, cy = center
    pts = []
    for i in range(points * 2):
        r = outer if i % 2 == 0 else inner
        a = math.pi * i / points - math.pi / 2
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _render_newsletter(spec, ctx_factory):
    ctx = ctx_factory((1500, 960), (250, 248, 242))
    L = spec['lines']
    ctx.draw.rectangle((0, 0, 1500, 170), fill=(34, 112, 106))
    ctx.draw.polygon(_star((1410, 85), 52, 22), fill=(255, 205, 70))
    ctx.draw.ellipse((1290, 118, 1338, 166), fill=(240, 120, 90))
    _typed(ctx, (50, 50), L[0], _font(62, 'bold'), (255, 255, 255), 1100)
    _typed(ctx, (50, 196), L[1], _font(34), (90, 90, 90), 740)
    body = _font(33)
    ink = (30, 30, 30)
    y = _typed(ctx, (50, 270), L[2], body, ink, 740)
    y = _typed(ctx, (50, y + 8), L[3], body, ink, 740) + 44
    y = _typed(ctx, (50, y), L[4], body, ink, 740) + 44
    y = _typed(ctx, (50, y), L[5], body, ink, 740) + 44
    ctx.draw.ellipse((110, y + 10, 220, y + 120), outline=(240, 120, 90),
                     width=8)
    ctx.draw.polygon(_star((330, y + 66), 54, 24), fill=(255, 205, 70))
    ctx.draw.rectangle((820, 240, 1460, 660), fill=(255, 238, 205),
                       outline=(176, 110, 30), width=5)
    y = _typed(ctx, (850, 272), L[6], _font(32, 'bold'), (140, 70, 10), 580)
    ctx.draw.line((850, y + 16, 1430, y + 16), fill=(176, 110, 30), width=3)
    y += 56
    row_font = _font(29)
    for text in L[7:10]:
        y = _typed(ctx, (850, y), text, row_font, (40, 30, 20), 580) + 52
    return ctx


def _render_schedule_table(spec, ctx_factory):
    ctx = ctx_factory((1200, 960), (252, 252, 250))
    L = spec['lines']
    ctx.draw.ellipse((60, 40, 150, 130), fill=(250, 250, 250),
                     outline=(190, 40, 40), width=5)
    ctx.draw.arc((30, 52, 100, 120), -70, 70, fill=(190, 40, 40), width=4)
    ctx.draw.arc((110, 52, 180, 120), 110, 250, fill=(190, 40, 40), width=4)
    _typed(ctx, (180, 40), L[0], _font(56, 'bold'), (20, 50, 100), 960)
    _typed(ctx, (180, 118), L[1], _font(36), (70, 70, 70), 960)
    cols = [60, 380, 640, 940, 1140]
    top, row_h = 230, 100
    font = _font(36)
    head = _font(34, 'bold')
    for r in range(5):
        y0 = top + r * row_h
        if r == 0:
            fill = (24, 52, 98)
        else:
            fill = (232, 238, 248) if r % 2 else (255, 255, 255)
        ctx.draw.rectangle((cols[0], y0, cols[-1], y0 + row_h), fill=fill)
    for r in range(6):
        y = top + r * row_h
        ctx.draw.line((cols[0], y, cols[-1], y), fill=(60, 70, 90), width=3)
    for x in cols:
        ctx.draw.line((x, top, x, top + 5 * row_h), fill=(60, 70, 90), width=3)
    for r in range(5):
        for c in range(4):
            text = L[2 + r * 4 + c]
            inner = cols[c + 1] - cols[c] - 48
            y0 = top + r * row_h + 28
            if r == 0:
                _typed(ctx, (cols[c] + 24, y0), text, head, (255, 255, 255),
                       inner)
            else:
                _typed(ctx, (cols[c] + 24, y0), text, font, (25, 25, 25),
                       inner)
    _typed(ctx, (60, top + 5 * row_h + 50), L[22], _font(34), (60, 60, 60),
           1000)
    return ctx


def _render_invite(spec, ctx_factory):
    ctx = ctx_factory((1100, 1400), (255, 226, 120))
    L = spec['lines']
    rnd = ctx.rnd
    colors = [(238, 84, 98), (66, 150, 240), (60, 190, 120), (170, 100, 220),
              (255, 140, 60)]
    for _ in range(90):
        x, y, r = rnd.randrange(1100), rnd.randrange(1400), rnd.randint(5, 11)
        ctx.draw.ellipse((x - r, y - r, x + r, y + r), fill=rnd.choice(colors))
    for i, (bx, by) in enumerate(((120, 130), (290, 80), (470, 150), (680, 70),
                                  (860, 140), (990, 90), (70, 1190),
                                  (1010, 1230))):
        col = colors[i % len(colors)]
        ctx.draw.line((bx, by + 90, bx + rnd.randint(-30, 30), by + 220),
                      fill=(120, 90, 60), width=3)
        ctx.draw.ellipse((bx - 62, by - 82, bx + 62, by + 90), fill=col)
        ctx.draw.polygon([(bx - 10, by + 88), (bx + 10, by + 88),
                          (bx, by + 106)], fill=col)
        ctx.draw.ellipse((bx - 36, by - 60, bx - 18, by - 30),
                         fill=tuple(min(255, c + 70) for c in col))
    ctx.draw.rounded_rectangle((110, 290, 990, 1240), radius=60,
                               fill=(255, 255, 255), outline=(238, 84, 98),
                               width=8)
    cx, inner = 550, 780
    _hand(ctx, (cx, 340), L[0], 92, (226, 70, 90), inner, align='center')
    _typed(ctx, (cx, 500), L[1], _font(66, 'bold'), (40, 100, 200), inner,
           align='center')
    _typed(ctx, (cx, 620), L[2], _font(46, 'bold'), (50, 50, 60), inner,
           align='center')
    _typed(ctx, (cx, 700), L[3], _font(46), (50, 50, 60), inner,
           align='center')
    y = _typed(ctx, (cx, 810), L[4], _font(42, 'bold'), (60, 150, 100), inner,
               align='center')
    _typed(ctx, (cx, y + 70), L[5], _font(40), (150, 70, 200), inner,
           align='center')
    _typed(ctx, (cx, y + 140), L[6], _font(40), (150, 70, 200), inner,
           align='center')
    _typed(ctx, (cx, y + 240), L[7], _font(44, 'bold'), (226, 110, 40), inner,
           align='center')
    return ctx


def _render_chat(spec, ctx_factory):
    width = 1160
    ctx = ctx_factory((width, 1500), (16, 16, 18))
    L = spec['lines']
    _typed(ctx, (width // 2, 78), L[0], _font(34), (160, 160, 168), 600,
           align='center')
    ctx.draw.line((0, 150, width, 150), fill=(44, 44, 48), width=2)
    font = _font(32)
    pad, max_bubble = 28, 1000
    layout = [(L[1], 'in', 230), (L[2], 'in', 400), (L[3], 'out', 570),
              (L[4], 'in', 740)]
    for text, side, y in layout:
        inner = math.ceil(font.getlength(text))
        bw = inner + 2 * pad
        bh = _line_height(font) + 2 * pad
        assert bw <= max_bubble, f'{text!r} needs a {bw}px bubble'
        if side == 'in':
            x0 = 110
            fill, ink = (58, 58, 62), (245, 245, 245)
            ctx.draw.ellipse((30, y + bh - 60, 90, y + bh), fill=(96, 110, 130))
        else:
            x0 = width - 50 - bw
            fill, ink = (10, 132, 255), (255, 255, 255)
        ctx.draw.rounded_rectangle((x0, y, x0 + bw, y + bh), radius=36,
                                   fill=fill)
        _typed(ctx, (x0 + pad, y + pad), text, font, ink, inner)
    ctx.draw.rounded_rectangle((40, 1360, width - 40, 1440), radius=40,
                               outline=(70, 70, 76), width=3)
    ctx.draw.ellipse((width - 112, 1372, width - 52, 1428),
                     fill=(10, 132, 255))
    return ctx


def _soft_shapes(bg, shapes, radius):
    layer = Image.new('RGB', bg.size, (0, 0, 0))
    mask = Image.new('L', bg.size, 0)
    ld, md = ImageDraw.Draw(layer), ImageDraw.Draw(mask)
    for kind, geom, color, alpha in shapes:
        getattr(ld, kind)(geom, fill=color)
        getattr(md, kind)(geom, fill=alpha)
    bg.paste(layer.filter(ImageFilter.GaussianBlur(radius)), (0, 0),
             mask.filter(ImageFilter.GaussianBlur(radius)))


def _render_photo_overlay(spec, ctx_factory):
    ctx = ctx_factory((1200, 1400), (0, 0, 0))
    L = spec['lines']
    rnd = ctx.rnd
    w, h = 1200, 1400
    bg = Image.composite(Image.new('RGB', (w, h), (14, 28, 76)),
                         Image.new('RGB', (w, h), (22, 112, 120)),
                         Image.linear_gradient('L').resize((w, h)))
    _soft_shapes(bg, [('ellipse', (700, 900, 1100, 1300), (255, 190, 90),
                       255)], 34)
    _soft_shapes(bg, [('polygon', [(0, 1120), (300, 990), (640, 1130),
                                   (940, 1010), (1200, 1100), (1200, 1400),
                                   (0, 1400)], (12, 66, 76), 255)], 16)
    _soft_shapes(bg, [('polygon', [(0, 1250), (420, 1180), (800, 1280),
                                   (1200, 1210), (1200, 1400), (0, 1400)],
                       (8, 30, 52), 255)], 12)
    bokeh = []
    for _ in range(11):
        x, y, r = rnd.randrange(w), rnd.randrange(h), rnd.randint(28, 78)
        bokeh.append(('ellipse', (x - r, y - r, x + r, y + r),
                      (190, 235, 235), rnd.randint(40, 80)))
    _soft_shapes(bg, bokeh, 7)
    ctx.img.paste(bg.filter(ImageFilter.GaussianBlur(1.2)))
    ctx.draw = ImageDraw.Draw(ctx.img)

    white, cream = (255, 255, 255), (255, 244, 170)
    shadow = (3, 3, (0, 10, 20))
    cx, inner = w // 2, 1080
    y = _typed(ctx, (cx, 270), L[0], _font(112, 'bold'), white, inner,
               align='center', shadow=(5, 5, (0, 10, 20)))
    y = _typed(ctx, (cx, y + 28), L[1], _font(60, 'bold'), cream, inner,
               align='center', shadow=shadow)
    y += 40
    for text in L[2:5]:
        y = _typed(ctx, (cx, y), text, _font(50), white, inner,
                   align='center', shadow=shadow) + 24
    y = _typed(ctx, (cx, y + 36), L[5], _font(50, 'bold'), cream, inner,
               align='center', shadow=shadow)
    _typed(ctx, (cx, y + 36), L[6], _font(48), white, inner, align='center',
           shadow=shadow)

    tile = Image.new('RGBA', (440, 150), (0, 0, 0, 0))
    tctx = _Ctx(tile, rnd, ctx.drawn)
    tctx.draw.rounded_rectangle((6, 6, 434, 144), radius=22,
                                fill=(255, 214, 48, 255),
                                outline=(190, 140, 0, 255), width=5)
    _typed(tctx, (220, 40), L[7], _font(64, 'bold'), (70, 30, 0, 255), 400,
           align='center')
    tile = tile.rotate(12, resample=Image.Resampling.BICUBIC, expand=True)
    ctx.img.paste(tile, (w - tile.width - 20, 24), tile)
    return ctx


def _render_camp_form(spec, ctx_factory):
    ctx = ctx_factory((1200, 1250), (253, 252, 247))
    L = spec['lines']
    ctx.draw.rectangle((0, 0, 1200, 170), fill=(40, 110, 70))
    ctx.draw.polygon([(1040, 130), (1110, 40), (1180, 130)],
                     fill=(210, 235, 215))
    ctx.draw.polygon([(990, 130), (1040, 70), (1090, 130)],
                     fill=(150, 205, 165))
    _typed(ctx, (60, 50), L[0], _font(62, 'bold'), (255, 255, 255), 900)
    _typed(ctx, (60, 214), L[1], _font(42, 'bold'), (40, 60, 50), 900)
    pen = (22, 50, 150)
    y = 330
    for i, text in enumerate(L[2:8]):
        ctx.draw.rectangle((60, y + 14, 100, y + 54), outline=(90, 90, 90),
                           width=3)
        if i % 2 == 0:
            ctx.draw.line((68, y + 36, 78, y + 48, 96, y + 16), fill=pen,
                          width=5)
        _hand(ctx, (130, y), text, 46, pen, 1000)
        ctx.draw.line((125, y + 72, 1140, y + 72), fill=(150, 150, 150),
                      width=2)
        y += 120
    _typed(ctx, (60, y + 50), L[8], _font(36), (60, 60, 60), 900)
    return ctx


# ---------------------------------------------------------------------------
# Drawing a spec
# ---------------------------------------------------------------------------

# render key: (renderer, seed, how the page is finished, finishing options)
_RENDERERS = {
    'phone_photo_pta': (_render_phone_photo_pta, 301, 'photo', {}),
    'teacher_note': (_render_teacher_note, 302, 'scan', {'angle': -2.0}),
    'newsletter': (_render_newsletter, 303, 'png', {}),
    'schedule_table': (_render_schedule_table, 304, 'scan', {'angle': 1.2}),
    'invite': (_render_invite, 305, 'png', {}),
    'chat': (_render_chat, 306, 'png', {}),
    'photo_overlay': (_render_photo_overlay, 307, 'png', {}),
    'camp_form': (_render_camp_form, 308, 'photo',
                  {'angle': 2.6, 'skew': 0.012, 'margin': 50, 'noise': 8,
                   'darkest': 0.74}),
}


def _render(spec):
    if Image is None:
        raise RuntimeError('Pillow is required to draw flyers')
    fn, seed, finish, opts = _RENDERERS[spec['render']]
    rnd = random.Random(seed)
    drawn = []

    def make(size, background):
        return _Ctx(Image.new('RGB', size, background), rnd, drawn)

    ctx = fn(spec, make)
    if finish == 'photo':
        return _as_phone_photo(ctx.img, rnd, **opts), 'image/jpeg', drawn
    if finish == 'scan':
        img = ctx.img.rotate(opts['angle'], resample=Image.Resampling.BICUBIC,
                             expand=True, fillcolor=(196, 192, 184))
        return _png(img), 'image/png', drawn
    return _png(ctx.img), 'image/png', drawn


def _draw_file(spec):
    img = Image.open(os.path.join(_ROOT, spec['file'])).convert('RGB')
    short = min(img.size)
    if short < 900:
        factor = -(-900 // short)
        img = img.resize((img.width * factor, img.height * factor),
                         Image.Resampling.LANCZOS)
    return _png(img), 'image/png'


def draw(spec):
    """(image bytes, content type) for one flyer. Same bytes every call."""
    if 'file' in spec:
        return _draw_file(spec)
    data, ctype, _ = _render(spec)
    return data, ctype


def drawn_strings(spec):
    """Every string the renderer drew for a drawn flyer, in drawing order;
    None for a flyer that is a committed picture."""
    if 'file' in spec:
        return None
    return _render(spec)[2]


def self_test(flyers=None):
    """Offline sanity check, the realistic-set twin of flyer_checks.self_test.
    Returns a list of problems (empty = fine)."""
    problems = []
    for spec in (FLYERS if flyers is None else flyers):
        name = spec['name']
        src = fc.source_text(spec)
        if not fc.check_read(spec, src)['ok']:
            problems.append(f'{name}: own text scored '
                            f'{fc.check_read(spec, src)}')
        if fc.check_read(spec, '')['ok']:
            problems.append(f'{name}: an empty read passed')
        if fc.check_read(spec, src + '\nRSVP by October 12')['ok']:
            problems.append(f'{name}: a made-up deadline passed')
        flipped = re.sub(
            r'\b([AaPp])\.?[Mm]\b',
            lambda m: 'PM' if m.group(1) in 'Aa' else 'AM', src)
        if flipped != src and fc.check_read(spec, flipped)['ok']:
            problems.append(f'{name}: flipped AM/PM passed')
        if any(fc.check_read(spec, r)['ok']
               for r in fc.swapped_weekday_reads(spec)):
            problems.append(f'{name}: swapped weekdays passed')
        if any(fc.check_read(spec, r)['ok']
               for r in fc.reversed_range_reads(spec)):
            problems.append(f'{name}: a start and end time written the wrong '
                            f'way round passed')
        gaps = fc.uncovered(spec)
        if gaps:
            problems.append(f'{name}: facts do not cover {gaps}')
        try:
            data, ctype = draw(spec)
            img = Image.open(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001
            problems.append(f'{name}: the picture did not draw ({exc!r})')
            continue
        if len(data) <= 4096:
            problems.append(f'{name}: the picture is only {len(data)} bytes')
        if min(img.size) < 700:
            problems.append(f'{name}: the picture is only {img.size}')
        if ctype not in ('image/png', 'image/jpeg'):
            problems.append(f'{name}: unexpected content type {ctype}')
    return problems
