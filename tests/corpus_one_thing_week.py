"""Real rows from real letters (founder's Gmail, 2026-08-14 to 21).

Six friendly households + the founder's own week. Titles are verbatim
from the letters; [!] rows carry urgency='high'. Dates the letters
printed are converted to ISO. Used by tests/test_digest_worth.py to
pin the one-thing pick for every household we can see.
"""

H = 'high'


def a(task, urg=None, deadline=None):
    return {'task': task, 'deadline': deadline, 'urgency': urg}


def e(title, date):
    return {'title': title, 'date': date}


HOUSEHOLDS = {
    # Jordan, Fri Aug 14. The letter's own lede led with the tickets.
    'jordan': {
        'today': '2026-08-14',
        'actions': [
            a('View Central Synagogue High Holy Day household tickets', H),
            a('Order PS 267 school supplies, pay lice check fee, and cover '
              'field trip costs'),
            a('Register for Imagine Swimming fall weekly classes'),
            a('Keep Julian home from Camp Central if unwell'),
        ],
        'events': [
            e('Mohawk Day Camp: Week 8', '2026-08-17'),
            e('PS 267 First Day of School 2026-2027', '2026-09-10'),
        ],
    },
    # Becky, Fri Aug 14. SMNS paperwork deadline was the lede.
    'becky': {
        'today': '2026-08-14',
        'actions': [
            a("Submit Millie's SMNS required paperwork tomorrow", H,
              deadline='2026-08-15'),
            a("Confirm Millie's health form on file is current at SMNS", H),
            a('Bring photo and change of clothes to SMNS Meet & Greet'),
            a('Register on Remini app before school begins'),
            a("Check Sound Beach Pediatrics portal for Oliver's new document "
              'from Dr. Schunk'),
            a("Log into patient portal to review Oliver's Aug 13 visit summary"),
            a("Tip Millie's Mohawk Day Camp staff via Grazzee app or cash "
              'envelopes'),
            a("Tip Oliver's Mohawk Day Camp staff via Grazzee app or cash "
              'envelopes'),
            a('Complete the YWCA Gymnastics Program Enrollment Survey for '
              'Millie'),
        ],
        'events': [
            e("SMNS: 2's Playground Playdate", '2026-08-20'),
            e('SMNS: First Day of School', '2026-09-01'),
        ],
    },
    # Lauren, Fri Aug 14.
    'lauren': {
        'today': '2026-08-14',
        'actions': [
            a('Register for She Plays On Field Day, Oakland (free, girls '
              'grades 3-8)', H),
            a('Register for She Plays On Field Day, San Francisco (free, '
              'girls grades 3-8)', H),
            a('Review CommunityPass account balance after Camp Kaleidoscope '
              'withdrawals'),
            a('Set up Automatic Payments for Schoolmates Flexi-Care via '
              'CommunityPass'),
            a('Complete waiver/liability agreement for City of Piedmont '
              'recreation program'),
            a('Pay outstanding CommunityPass/CapturePoint balance of ~$371'),
            a('Reply to Sugar Bowl Academy to confirm contact info for '
              'Isabelle and Charlie', H),
            a('Register Isabelle for fall soccer (Team Japan U8), available '
              'starting today', H),
            a("Download BYGA app and set up account for Isabelle's PSC Fall "
              'Rec Soccer team', H),
            a('Complete Wildwood Minimates Intake Form on CommunityPass', H),
            a('Return get-to-know-you sheet for Minimates (in Charlie\'s '
              'backpack)', H),
        ],
        'events': [
            e('Oakland Roots SC Soccer Girl Scout Night', '2026-08-15'),
            e('Skyline Lacrosse Club: Try Lacrosse', '2026-08-16'),
            e('PUSD Back-to-School Night: Early Dismissal', '2026-08-27'),
        ],
    },
    # Meg, Sun Aug 16. Physical form due Aug 24 per the lede.
    'meg': {
        'today': '2026-08-16',
        'actions': [
            a('Register for Hamptons Back From Camp Flag Football '
              'Tournament', H),
            a("Complete Eddie's ECFS annual physical form in Magnus "
              'Health', H),
            a('Register for Fastbreak Fall Flag Football League', H),
            a("Address Eddie's Meningococcal ACWY re-vaccination with "
              'physician', H),
            a("Pay Louie's Chelsea Piers Soccer Club fall season fee via "
              'DASH', H),
            a('Reply to Keren Adler confirming tutor contact before feedback '
              'session'),
            a('Complete ECFS Handbook Attestation in Magnus Health, Charlie'),
            a("Review and update Louie's Flex Schedule in Ramapo parent "
              'portal'),
            a('Submit Transportation Request Forms via Ramapo Portal, Louie'),
        ],
        'events': [
            e('Ramapo Country Day Camp: Green Out Theme Day', '2026-08-20'),
            e('Ramapo Country Day Camp: Session Ends', '2026-08-21'),
        ],
    },
    # Frances, Sun Aug 16. The pickup window closed that afternoon.
    'frances': {
        'today': '2026-08-16',
        'actions': [
            a('Pick up auction winnings in Florence, MA tomorrow (2-5 PM) or '
              'Monday (10 AM-12 PM)', H),
            a('Attend collateral session with Dr. Juneja at Mount Sinai on '
              'August 18, parent only', H),
            a('Register Carlin for the 58th Annual Atlantic Open', H),
            a('Book hotel for Atlantic Open in Washington, DC', H),
            a('Register Anthony for 6th-grade fall sports (soccer or cross '
              'country) at CGPS', H),
            a('Register Florie for Ailey School First Steps and Bounding '
              'Boys programs', H),
            a('Register online for NY State Chess Championship (Sept 4-7, '
              'Albany) and book hotel'),
            a('Watch for Camp Merrie-Woode admission/wait-list notification '
              'for Florie'),
            a("Sign and upload Steve & Kate's Camp state-required camper "
              'paperwork for Florie'),
        ],
        'events': [
            e('Auction winnings pickup, Florence, MA', '2026-08-16'),
            e('Collateral session with Dr. Juneja, parent only', '2026-08-18'),
            e('Atlantic Open, chess tournament', '2026-08-21'),
        ],
    },
    # Betty, Sat Aug 15. The $100 cancel-by row was dated that day.
    'betty': {
        'today': '2026-08-15',
        'actions': [
            a("Cancel Mary's KSD spot before August 15 if needed",
              deadline='2026-08-15'),
            a('Open August Schools portal to view health form follow-up'),
            a('Download PlayMetrics app and set up for Fusion Soccer U12 '
              'team'),
            a('Provide additional information to verify Fusion Soccer '
              'competitive league'),
            a('Watch Breck carline safety video and share with all drivers'),
            a('Complete overdue health enrollment for Breck School 2026-27 '
              '(Anne, John, Mary)'),
            a('Complete OWSC 2-hour volunteer DIBS requirement for 25/26 '
              'season'),
            a('Pay remaining balance to Fusion Soccer Club for competitive '
              'team'),
            a('Check Veracross for MS Girls Soccer team placement'),
        ],
        'events': [
            e('Fusion Soccer Preseason Training Camp, U7-U11 Begins',
              '2026-08-17'),
            e('OWSC Competitive Season: Team Practices Can Begin',
              '2026-08-17'),
        ],
    },
}
