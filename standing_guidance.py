"""A standing rule is not a to-do.

Ashley Deitch's delivered letters, 2026-09-26 to 2026-09-28 (Resend HTML):
"Send Cody to school in sneakers", "Leave bikes and dogs off WSSL fields",
"Send athletes with footwear, sunscreen, and a water bottle", "Have Rodeph
Sholom School ID ready for entry and pickup" and "Tell WSSL coaches if
Oliver will miss a week" sat in To do with Did it buttons, beside real
deadlines, every morning for weeks. She cancelled on 2026-09-28 (no reason
given). A rule that is true every day is information, not homework, and
there is nothing to tick off.

`is_standing_guidance` is a pure text test on an UNDATED to-do. It is
deliberately narrow: a dated to-do, anything with a real ask (RSVP, pay,
sign, submit, register, a form) and a one-time supply request ("Send Room
301 a family photo") never match. The finalizer hides a match recoverably
(Hidden footer, one tap back) and stores the hide, so the row stops riding
back in through the Remember block.

Kill switch STANDING_GUIDANCE_FLOOR, unset = ON. SUNSET: retire the switch
after two clean fleet weeks with no standing-rule row recovered from the
Hidden footer; keep the rule.
"""

import os
import re


def enabled():
    raw = (os.environ.get('STANDING_GUIDANCE_FLOOR') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


# The rule is true on every occurrence, not once.
#
# Alix 2026-10-05, on the signed standard: "The fidgety items never become
# to dos = that rule is not just about fidget toys, right? It's the nature
# of that to do. A soft 'not to bring something' is not a to do." So a
# PROHIBITION is a standing rule whatever it names: "Stop sending fidgets",
# "Do not send toys", "No phones in class", "Leave scooters at home",
# "Kids should not bring nuts", "Please don't pack glass bottles". There is
# nothing to tick off. A real ask phrased as a negative ("Don't forget to
# pay the fee") keeps its ask word and stays, by the real-ask test below.
#
# The prohibition shapes are matched against the TITLE ONLY (PM review of
# PR 587, 2026-10-05: 13 real asks were hidden because a "should not" or a
# "leave ... at home" sat in the DETAIL line under a real task, "Pack a
# nut-free snack for the class party / Kids should not bring anything with
# peanuts"). The detail explains the rule; the title says what the parent
# does. The older every-day shapes below still read title and detail.
_PROHIBITION_RE = re.compile(
    r'(?:'
    r'^\s*(?:please\s+)?(?:do not|don\'?t|never|stop|avoid|refrain from|'
    r'no need to|there\'?s no need to)\b|'
    r'\b(?:not|never) to (?:bring|send|pack|wear|carry|use|share)\b|'
    r'\bshould(?:n\'?t| not| never)\b|'
    r'\b(?:leave|keep)\b[^.]{0,30}\bat home\b|'
    r'\b(?:is|are) not allowed\b|'
    r'^\s*no\s+(?:fidget|toys?|phones?|cell ?phones?|electronics|devices|'
    r'nuts?|peanuts?|tree nuts|gum|candy|sweets|snacks|outside food|'
    r'glass|balls?|trading cards|slime|jewel+ery|hats?|flip[- ]flops|'
    r'open[- ]toed|screens?|ipads?|tablets?)\b'
    r')',
    re.I)

_STANDING_RE = re.compile(
    r'(?:'
    r'\b(?:every|each)\s+(?:day|morning|afternoon|week|session|practice|'
    r'game|class|time|visit)\b|'
    r'\bdaily\b|'
    r'\bat all times\b|'
    r'\bgoing forward\b|'
    r'\bstanding\b|'
    r'\bin advance of any\b|'
    r'\bkeep (?:practicing|practising|working on|reading|reviewing)\b|'
    # A conditional: do this IF something happens. "Tell coaches if Oliver
    # will miss a week", "Email teachers when the schedule changes".
    r'\b(?:if|when|whenever)\b[^.]{0,50}\b(?:miss(?:es|ing)?|absent|'
    r'sick|late|changes?|running late)\b|'
    r'\bschedule changes\b|'
    # Field and building rules.
    r'\b(?:leave|keep)\b[^.]{0,30}\b(?:bikes?|dogs?|pets?|scooters?)\b|'
    r'\bno (?:bikes?|dogs?|pets?|scooters?)\b|'
    # Dress code: "Send Cody to school in sneakers", "Wear sneakers to gym".
    r'\bto (?:school|class|practice|camp|gym) in\b|'
    r'\bwear\b[^.]{0,30}\bto (?:school|class|practice|camp|gym)\b|'
    # ID at the door.
    r'\bid ready\b|'
    r'\b(?:school|student|photo) id\b[^.]{0,30}\b(?:entry|pickup|pick-up|'
    r'drop-off|dropoff)\b|'
    # The gear list a league sends for every session.
    r'\brequired gear\b|'
    r'\bsend (?:athletes|players|campers|students|kids) with\b|'
    r'\bsunscreen\b[^.]{0,40}\bwater bottle\b|'
    r'\bwater bottle\b[^.]{0,40}\bsunscreen\b'
    r')',
    re.I)

# A real ask always stays a to-do, whatever else the row says.
_REAL_ASK_RE = re.compile(
    r'(?:'
    r'\brsvp\b|\bpay\b|\bpayment\b|\bdeposit\b|\bfees?\b|\bsubmit\b|'
    r'\bsign\b|\bregist|\benroll|\bform\b|\bwaiver\b|\bpermission\b|'
    r'\bschedule (?:a|an|the|your)\b|\bbook\b|\bappointment\b|'
    r'\breply\b|\brespond\b|\bconfirm\b|\bvolunteer\b|\bdonat|\border\b|'
    r'\bpurchase\b|\bbuy\b|\bvaccin|\bimmuniz|\bphysical\b|\bmedic'
    r')',
    re.I)


# A named day or date means one occurrence, not a standing rule:
# "Tell Ms. Lee if Jack will be absent Friday" is a one-time note.
_ONE_OCCURRENCE_RE = re.compile(
    r'(?:'
    r'\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
    r'today|tomorrow|tonight)\b(?!s)|'
    r'\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d|'
    r'\b\d{1,2}/\d{1,2}\b'
    r')',
    re.I)


# A negative opener is only a rule when nothing after it says what to DO.
# PM review of PR 587 (2026-10-05), eight real asks the rule hid: "Stop the
# summer slide: complete reading log", "Never miss a game: download the
# TeamSnap app and accept the invite", "No need to bring lunch; just pack a
# water bottle for the field trip", "Don't throw away the costume — bring
# it back for the play", "Never been to camp? Attend the new-family info
# night", "Avoid late fees: add funds to the lunch account", "Don't let
# the deadline pass — turn in the yearbook photo", "Shouldn't miss: send
# in box tops by the end of the month"; and "Leave Lucie's scooter at home
# and walk to the bus stop for the walkathon". The clause after a colon, a
# dash, a semicolon, a question mark, "just", "but" or "and" that opens
# with a do-this verb is the to-do; the negative was the hook.
# Reliability beats tidiness: when in doubt, keep the to-do.
_CLAUSE_SPLIT_RE = re.compile(
    r'(?:\s*[:;?\u2013\u2014]\s*|\s+-\s+|\s+--\s+|\s+(?:just|but|and|then)\s+)',
    re.I)
_DO_THIS_RE = re.compile(
    r'^\s*(?:please\s+|just\s+|then\s+)*(?:'
    r'complete|download|accept|attend|add|turn in|hand in|bring|send|pack|walk|'
    r'return|fill|sign|submit|pay|register|rsvp|reply|respond|confirm|email|'
    r'call|text|pick up|drop off|check|label|wear|order|buy|purchase|schedule|'
    r'book|update|upload|print|renew|join|log in|login|enroll|enrol|apply|'
    r'reserve|save the date|mark your calendar|grab|finish|read|review|'
    r'write|choose|select|vote|donate|volunteer|arrange|set up|install|'
    r'collect|deliver|mail|post|share|forward|sell|show up|be at|meet'
    r')\b',
    re.I)


# A later clause that opens with one of these is a description or another
# rule, not something to do: "No toys — they get lost", "No gum; it sticks".
_NOT_AN_ORDER_RE = re.compile(
    r"^\s*(?:they|it|its|it'?s|this|that|these|those|there|we|you'?re|"
    r"our|your|their|students?|kids?|children|campers?|players?|parents?|"
    r"families|everyone|nobody|nothing|the|a|an|all|any|some|each|every|"
    r"is|are|was|were|will|would|can|could|may|might|must|has|have|had|"
    r"no|not|never|only|also|too|either|even|so|because|since|as|or)\b",
    re.I)


def _clause_is_an_order(part: str) -> bool:
    """A clause that tells the parent to do something: it opens with a
    do-this verb, or it is an imperative that is not itself a rule. PM review
    of PR 587 (2026-10-05): an allowlist of verbs kept missing real asks
    ("Avoid the crowd: use the side entrance", "Don't be late: drop Lucie
    off by 7:45", "No toys, but do send a stuffed animal"), so any order
    after the hook keeps the to-do."""
    part = (part or '').strip()
    if _DO_THIS_RE.match(part):
        return True
    if len(part.split()) < 2:
        return False
    if _NOT_AN_ORDER_RE.match(part):
        return False
    # Another prohibition or every-day rule is not the ask.
    if _PROHIBITION_RE.search(part) or _STANDING_RE.search(part):
        return False
    return True


def _tail_has_instruction(task: str) -> bool:
    """True when some clause after the first says what to do."""
    parts = _CLAUSE_SPLIT_RE.split(str(task or ''))
    return any(_clause_is_an_order(part) for part in parts[1:])


# "Don't forget to return the library books" is a task wearing a negative,
# and so are "Don't miss picture day" and "Don't wait to grab the costume".
# "Stop by the office" is an errand, not a prohibition.
_DONT_FORGET_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:do not|don'?t) (?:forget|miss|wait|delay)|"
    r"stop (?:by|in|at)|(?:do not|don'?t) leave without)\b", re.I)


def is_standing_guidance(task, description='', deadline=None):
    """True when an undated to-do is a rule that is true every day."""
    if deadline and str(deadline).strip():
        return False
    task = str(task or '').strip()
    if not task:
        return False
    blob = f'{task}. {description or ""}'
    if _REAL_ASK_RE.search(task) or _ONE_OCCURRENCE_RE.search(task):
        return False
    if _DONT_FORGET_RE.match(task):
        return False
    if _PROHIBITION_RE.search(task):
        # "Stop the summer slide: complete reading log" is a to-do with a
        # hook in front; "Stop sending fidgets to school" is a rule. Only a
        # negative OPENER earns this second look: "Follow the drop-off
        # rules" and "Email the teachers if plans change" are rules by
        # their every-day shape and stay rules.
        return not _tail_has_instruction(task)
    return bool(_STANDING_RE.search(blob))
