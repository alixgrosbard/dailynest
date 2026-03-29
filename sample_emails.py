"""
Sample test emails for DailyNest development and testing.
These simulate realistic school emails for Jack (ECFS, Class 1S) and Lucie (Brownstone, Oak Room).
"""

from datetime import datetime, timedelta


def get_sample_emails():
    """Return a list of sample school emails for testing."""

    # Calculate some dates relative to today
    today = datetime.now()
    tomorrow = today + timedelta(days=1)
    next_week = today + timedelta(days=7)
    in_two_weeks = today + timedelta(days=14)
    next_friday = today + timedelta(days=(4 - today.weekday() + 7) % 7 or 7)

    return [
        # Brownstone School - Oak Room emails
        {
            'id': 'sample_001',
            'sender': 'oakroom@brownstoneschool.org',
            'subject': 'Oak Room Weekly Update + Picture Day Reminder!',
            'date': today.strftime('%a, %d %b %Y 09:00:00 -0500'),
            'body': f'''Dear Oak Room Families,

Happy Monday! Here's what's happening this week in the Oak Room:

IMPORTANT REMINDER: Picture Day is {tomorrow.strftime('%A, %B %d')}!
Please have your child wear their favorite outfit. Individual photos will be taken in the morning.
If you'd like to order photos, the order forms are due by {next_friday.strftime('%A, %B %d')}.

This Week's Themes:
- We're continuing our exploration of "Community Helpers"
- Art project: Making thank-you cards for local firefighters
- Music: Learning new songs about helping others

BRING TO SCHOOL:
- A family photo for our "My Community" bulletin board (by Wednesday)
- Weather-appropriate extra clothes (it's getting chilly!)

Snack Schedule This Week:
- Monday: Smith family
- Tuesday: Johnson family
- Wednesday: YOUR FAMILY (please bring a nut-free snack for 12 children)
- Thursday: Davis family
- Friday: Wilson family

Please remember pickup is at 3:15 PM sharp. Let us know if someone different will be picking up.

Looking forward to a great week!

Warmly,
The Oak Room Teachers
Brownstone School''',
            'snippet': 'Oak Room Weekly Update - Picture Day Tomorrow!'
        },
        {
            'id': 'sample_002',
            'sender': 'info@brownstoneschool.org',
            'subject': 'Brownstone School: Early Dismissal Friday',
            'date': today.strftime('%a, %d %b %Y 10:30:00 -0500'),
            'body': f'''Dear Brownstone School Families,

This is a reminder that THIS FRIDAY, {next_friday.strftime('%B %d')}, is a Professional Development day for staff.

EARLY DISMISSAL: 12:00 PM (instead of regular 3:15 PM)

There will be no afterschool program on this day.
Please make arrangements for early pickup.

If you need extended care, Brooklyn Kids Club is offering supervision until 3 PM for an additional fee.
Sign up link: [link removed for testing]

Thank you for your understanding!

Best regards,
Brownstone School Administration''',
            'snippet': 'Early Dismissal Friday at 12:00 PM'
        },
        # Ethical Culture Fieldston - Class 1S emails
        {
            'id': 'sample_003',
            'sender': 'sshugar@ecfs.org',
            'subject': 'Class 1S Field Trip to Natural History Museum - Permission Slip Needed',
            'date': today.strftime('%a, %d %b %Y 11:15:00 -0500'),
            'body': f'''Dear Class 1S Families,

I'm excited to announce that our class will be visiting the American Museum of Natural History on {in_two_weeks.strftime('%A, %B %d')}!

This connects to our current unit on dinosaurs and prehistoric life. We'll be exploring the dinosaur halls and participating in a special workshop.

WHAT YOU NEED TO DO:
1. Sign and return the attached permission slip by {next_week.strftime('%A, %B %d')}
2. Pay the $15 trip fee via the parent portal
3. Let us know if you can chaperone (we need 4 parent volunteers!)

Trip Details:
- Date: {in_two_weeks.strftime('%A, %B %d, %Y')}
- Departure: 9:00 AM from school
- Return: 2:00 PM to school
- Lunch: Please pack a NUT-FREE bag lunch and water bottle
- Wear: Comfortable walking shoes and a Fieldston t-shirt if you have one

Please reach out if you have any questions!

Warmly,
Ms. Shugar
Class 1S
Ethical Culture Fieldston School''',
            'snippet': 'Field trip permission slip needed by next week'
        },
        {
            'id': 'sample_004',
            'sender': 'elandgren@ecfs.org',
            'subject': 'P+T Weekly Announcements - January',
            'date': today.strftime('%a, %d %b %Y 08:00:00 -0500'),
            'body': f'''ETHICAL CULTURE FIELDSTON SCHOOL
Parent + Teacher Weekly Announcements

Hello ECFS Families!

UPCOMING DATES:
• {next_friday.strftime('%B %d')}: Spirit Day - Wear your favorite sports team gear!
• {next_week.strftime('%B %d')}: Parent Coffee with Head of School (8:30 AM, Library)
• {in_two_weeks.strftime('%B %d')}: No School - MLK Day
• January 28: Report cards distributed
• February 2: Winter Concert (Grades K-2) at 6:00 PM in the auditorium

ACTION ITEMS:
1. Annual Fund - We're at 67% participation! Help us reach our goal.
2. Book Fair volunteers needed - Sign up at [link]
3. Lost and Found is overflowing - please check for your items!

REMINDER: Dismissal is at 3:00 PM for Lower School. Please be prompt as teachers have meetings.

The cafeteria menu has been updated for February - check the parent portal.

Questions? Email parents@ecfs.org

Best,
The P+T Communications Committee
Ethical Culture Fieldston School''',
            'snippet': 'P+T Weekly Announcements - Spirit Day Friday!'
        },
        {
            'id': 'sample_005',
            'sender': 'oakroom@brownstoneschool.org',
            'subject': 'URGENT: Costume needed for Winter Show!',
            'date': today.strftime('%a, %d %b %Y 14:00:00 -0500'),
            'body': f'''Dear Oak Room Families,

Our Winter Show is coming up on {(today + timedelta(days=10)).strftime('%A, %B %d')} at 10:00 AM!

Each child in the Oak Room will be a snowflake in our performance.

COSTUME NEEDED by {next_week.strftime('%A, %B %d')}:
- White t-shirt or white long-sleeve shirt
- White or silver leggings/pants
- White socks

We will provide sparkly headbands and wands at school.

The show will be held in the Brownstone School gymnasium.
Each family will receive 2 tickets. Additional tickets may be available closer to the date.

Please RSVP by {(today + timedelta(days=5)).strftime('%A, %B %d')} so we can plan seating.

Can't wait to see our little snowflakes shine!

The Oak Room Team
Brownstone School''',
            'snippet': 'Winter Show costume needed - white clothing'
        },
        {
            'id': 'sample_006',
            'sender': 'sshugar@ecfs.org',
            'subject': 'Class 1S - Reading Log Reminder + Conference Sign-ups',
            'date': (today - timedelta(days=1)).strftime('%a, %d %b %Y 16:00:00 -0500'),
            'body': f'''Hi 1S Families,

A few quick reminders:

READING LOGS: Please remember to return reading logs every Monday.
We've noticed some haven't come back in a few weeks. Reading at home is so important at this stage!
Goal: 15-20 minutes of reading together each night.

PARENT-TEACHER CONFERENCES: Sign-ups are now open!
Conferences will be held {(today + timedelta(days=21)).strftime('%B %d')} and {(today + timedelta(days=22)).strftime('%B %d')}.
Please sign up for a 20-minute slot using the link in the parent portal.
This is a great chance to discuss your child's progress and set goals for the spring.

LIBRARY BOOKS: A reminder that library books are due every Thursday.
Please help your child remember to bring their book back so they can check out a new one!

Have a great evening!
Ms. Shugar''',
            'snippet': 'Reading log reminder and conference sign-ups open'
        },
    ]


def get_sample_email_by_id(email_id: str):
    """Get a specific sample email by ID."""
    emails = get_sample_emails()
    for email in emails:
        if email['id'] == email_id:
            return email
    return None


if __name__ == '__main__':
    # Print sample emails for inspection
    import json
    emails = get_sample_emails()
    print(f"Sample Emails ({len(emails)} total):\n")
    for email in emails:
        print(f"ID: {email['id']}")
        print(f"From: {email['sender']}")
        print(f"Subject: {email['subject']}")
        print(f"Date: {email['date']}")
        print("-" * 50)
        print(email['body'][:300] + "...")
        print("=" * 50 + "\n")
