"""
Claude API integration for parsing school emails.
Extracts events, action items, schedule changes, and items to bring.
Auto-discovers children, schools, and family context from the emails themselves.
"""

import json
import os
from datetime import datetime
from typing import List, Dict, Any

import anthropic


class ClaudeParser:
    def __init__(self, model: str = "claude-sonnet-4-20250514", user_name: str = None,
                 priorities: List[str] = None, watch_keywords: List[str] = None,
                 skip_topics: List[str] = None, known_children: List[str] = None):
        self.client = anthropic.Anthropic(timeout=120.0)  # Uses ANTHROPIC_API_KEY env var
        self.model = model
        self.user_name = user_name
        self.priorities = priorities or []
        self.watch_keywords = watch_keywords or []
        self.skip_topics = skip_topics or []
        self.known_children = known_children or []
        self.max_body_length = 3000  # Truncate long emails
        self.batch_size = 10  # Process emails in batches

    def parse_emails(self, emails: List[Dict]) -> Dict[str, Any]:
        """
        Parse a batch of school emails and extract structured information.
        Handles large numbers of emails by processing in batches.
        """
        if not emails:
            return {
                'events': [],
                'action_items': [],
                'schedule_changes': [],
                'items_to_bring': [],
                'summary': 'No school emails found. Enjoy the quiet!'
            }

        # Process emails in batches
        all_results = {
            'events': [],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
        }

        total_batches = (len(emails) + self.batch_size - 1) // self.batch_size

        for i in range(0, len(emails), self.batch_size):
            batch = emails[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            print(f"  Processing batch {batch_num}/{total_batches} ({len(batch)} emails)...")

            try:
                batch_result = self._parse_batch(batch)

                # Attach Gmail message IDs and source info for each item
                for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
                    for item in batch_result.get(key, []):
                        email_num = item.get('source_email_num')
                        try:
                            email_num = int(email_num)
                        except (TypeError, ValueError):
                            email_num = None

                        source_email = None
                        if email_num and 1 <= email_num <= len(batch):
                            source_email = batch[email_num - 1]
                        elif len(batch) == 1:
                            source_email = batch[0]
                        else:
                            # Try to match by source_subject
                            subject = (item.get('source_subject', '') or '').lower()
                            if subject:
                                for email in batch:
                                    if subject in (email.get('subject', '') or '').lower():
                                        source_email = email
                                        break

                        if source_email:
                            item['gmail_id'] = source_email.get('id', '')
                            item['source_sender'] = source_email.get('sender', '')
                            item['source_subject_full'] = source_email.get('subject', '')
                        else:
                            item['gmail_id'] = ''
                            item['source_sender'] = ''
                            item['source_subject_full'] = ''

                # Merge results
                all_results['events'].extend(batch_result.get('events', []))
                all_results['action_items'].extend(batch_result.get('action_items', []))
                all_results['schedule_changes'].extend(batch_result.get('schedule_changes', []))
                all_results['items_to_bring'].extend(batch_result.get('items_to_bring', []))
            except Exception as e:
                print(f"  Error processing batch {batch_num}: {e}")
                continue

        # Deduplicate
        all_results['events'] = self._dedupe_events(all_results['events'])
        all_results['action_items'] = self._dedupe_by_key(all_results['action_items'], 'task')
        all_results['schedule_changes'] = self._dedupe_by_key(all_results['schedule_changes'], 'change')
        all_results['items_to_bring'] = self._dedupe_by_key(all_results['items_to_bring'], 'item')

        # Filter out past events and schedule changes (keep only today and future)
        today = datetime.now().strftime('%Y-%m-%d')
        all_results['events'] = [
            e for e in all_results['events']
            if not e.get('date') or (e.get('date') or '')[:10] >= today
        ]
        all_results['schedule_changes'] = [
            s for s in all_results['schedule_changes']
            if not s.get('date') or (s.get('date') or '')[:10] >= today
        ]

        # Generate conversational summary
        all_results['summary'] = self._generate_conversational_summary(all_results, emails)

        return all_results

    def _parse_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """Parse a single batch of emails."""
        emails_text = self._format_emails_for_prompt(emails)

        # Build user-specific personalization section
        personalization = self._format_personalization()

        # Child assignment instruction — if user has added kids, restrict to those names
        if self.known_children:
            known_kids_str = ', '.join(self.known_children)
            child_rule = (
                f'This family has the following kids: {known_kids_str}. '
                f'ONLY assign events to these children by name — if an email mentions a different child '
                f'(e.g. a classmate or teammate), use "Family" instead. '
                f'Never invent or guess child names outside this list.'
            )
        else:
            child_rule = 'If the email mentions a child by name (e.g., "Jack"), assign to that child.'

        prompt = f"""You are a helpful assistant for a busy working parent. Your job is to analyze their kid-related emails and extract important information.

{personalization}

TODAY'S DATE: {datetime.now().strftime('%A, %B %d, %Y')}

EMAILS TO ANALYZE:
{emails_text}

Analyze these emails and extract relevant information for a parent.

WHAT TO INCLUDE:
- Official communications from schools, activity providers, medical offices, and organizations
- Emails with specific dates, times, deadlines, or action items from institutions
- Formal invitations (Evite, Paperless Post, Partiful) with event details

WHAT TO SKIP:
- Casual parent-to-parent emails (playdates, "can you send me the class list", "want to meet at the zoo?")
- Short conversational messages between friends/family about logistics
- Emails FROM DailyNest, ParentOS, or any digest/summary email generated by our system
- Emails that are just one parent asking another parent a question

The distinction: an email FROM a dance studio about a recital = INCLUDE. An email FROM another mom saying "want to do a playdate Saturday?" = SKIP. An Evite with a party date/time/location = INCLUDE. A text-like email saying "can you send Mia's class list?" = SKIP.

STRICT RULES:

1. NEVER INVENT OR GUESS DATES. If the email does not state a specific date, DO NOT create an event.
   - BAD: Email mentions a birthday with no date -> you invent "April 5" -> WRONG
   - GOOD: Email mentions a birthday with no date -> SKIP (no actionable info)

2. ONLY create events with dates EXPLICITLY STATED in the email text.
   - "April 12 at 2pm" -> event on 2026-04-12 14:00 (explicit)
   - "this Saturday" -> calculate the actual date from today ({datetime.now().strftime('%A, %B %d, %Y')})

3. DO NOT create items from casual conversations between parents.
   - "Can you send me the class list for Mia's birthday?" -> SKIP entirely
   - "Want to meet at the Bronx Zoo on Friday?" -> SKIP entirely
   - These are personal conversations, not official communications.

4. For "weekly" or "recurring" mentions from official providers: only create ONE event for the next upcoming occurrence.

5. Read dates EXACTLY as written. If email says "April 12" the date is April 12. Do not change it.
   - If an invite says "Thu. Jun. 11" the date is June 11, NOT today's date. NEVER substitute today's date when a specific date is stated in the email.
   - If an email says "Jun. 11" or "June 11", the date is 2026-06-11. Parse the ACTUAL month and day from the text.

6. Today is {datetime.now().strftime('%A, %B %d, %Y')}. Only extract items for today or the future.

7. ONE EMAIL = ONE EVENT. Do not create multiple events from a single email.
   - If an email mentions "Dance Recital Tickets On Sale" in several ways (subject line, body header, sub-title), that is ONE event, not four.
   - Pick the most descriptive title and create a single event entry.
   - Only create multiple events from one email if it genuinely lists DIFFERENT events on DIFFERENT dates.

CHILD ASSIGNMENT:
- Only assign a child's name if the email EXPLICITLY mentions that child or is clearly about them.
- {child_rule}
- If the email is from a school/provider that only one child attends, assign to that child.
- Do NOT guess which child an activity belongs to. If uncertain, mark as "Family".
- Baseball and a boy's name = probably the boy. Ballet and a girl's name = probably the girl. But if the email doesn't specify, use "Family".

Assign a CATEGORY to each event from: SCHOOL, MEDICAL, SOCIAL, ACTIVITY, ADMIN, OTHER

Return your response as a JSON object with this exact structure:
{{
    "events": [
        {{
            "title": "Event name (include child's name, e.g. 'Jack -- dental treatment with Dr. Smith')",
            "date": "YYYY-MM-DD or YYYY-MM-DD HH:MM if time specified",
            "end_date": "YYYY-MM-DD HH:MM if applicable, otherwise null",
            "all_day": true/false,
            "child": "Child's name or Family",
            "category": "SCHOOL/MEDICAL/SOCIAL/ACTIVITY/ADMIN/OTHER",
            "location": "Location if mentioned, include full address if available",
            "description": "Brief description",
            "priority": true/false (true if it matches the parent's priorities/watch keywords above),
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "action_items": [
        {{
            "task": "What needs to be done",
            "deadline": "YYYY-MM-DD if specified, otherwise null",
            "urgency": "high/medium/low",
            "child": "Child's name or Family",
            "priority": true/false (true if it matches the parent's priorities/watch keywords above),
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "schedule_changes": [
        {{
            "change": "Description of the schedule change",
            "date": "YYYY-MM-DD",
            "type": "half_day/early_dismissal/closure/delay/other",
            "new_time": "New pickup/dismissal time if applicable",
            "child": "Child's name or Family",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ],
    "items_to_bring": [
        {{
            "item": "What to bring/buy",
            "date_needed": "YYYY-MM-DD if specified",
            "child": "Child's name or Family",
            "notes": "Any additional details",
            "source_subject": "Original email subject",
            "source_email_num": 1
        }}
    ]
}}

GUIDELINES:
1. ONLY extract events and dates that are TODAY or in the FUTURE. Skip anything that has already passed.
2. For action items, prioritize things with deadlines. Skip action items for past events.
3. Flag any schedule changes prominently - these affect pickup/dropoff!
4. Permission slips and forms = HIGH urgency
5. Payment deadlines = MEDIUM urgency
6. Calculate actual dates from relative references (e.g., "next Tuesday")
7. Events without specific times should have all_day: true
8. Include child's name in event titles when relevant (format: "Child -- event description")
9. For source_email_num, use the EMAIL number (1, 2, 3...) that the item came from
10. Do NOT extract duplicate items. If the same event appears in multiple emails, include it only once.

Return ONLY the JSON object, no other text."""

        response = self.client.messages.create(
            model=self.model,
            max_tokens=8192,
            messages=[{"role": "user", "content": prompt}]
        )

        response_text = response.content[0].text.strip()

        # Handle potential markdown code blocks
        if response_text.startswith('```'):
            lines = response_text.split('\n')
            end_idx = -1
            for i, line in enumerate(lines[1:], 1):
                if line.strip() == '```':
                    end_idx = i
                    break
            if end_idx > 0:
                response_text = '\n'.join(lines[1:end_idx])
            else:
                response_text = '\n'.join(lines[1:])

        try:
            return json.loads(response_text)
        except json.JSONDecodeError as e:
            print(f"    JSON parse error: {e}")
            print(f"    Response snippet: {response_text[:200]}...")
            return {'events': [], 'action_items': [], 'schedule_changes': [], 'items_to_bring': []}

    def _format_personalization(self) -> str:
        """
        Build a prompt section describing this user's personal priorities,
        watch keywords, and skip topics. Returns empty string if nothing is set.
        """
        parts = []
        if self.priorities:
            items = ', '.join(f'"{p}"' for p in self.priorities)
            parts.append(
                f"THIS PARENT'S TOP PRIORITIES — always flag anything matching these with priority=true:\n  {items}"
            )
        if self.watch_keywords:
            items = ', '.join(f'"{k}"' for k in self.watch_keywords)
            parts.append(
                f"ALWAYS INCLUDE emails that mention these keywords or people (even if you'd normally skip them):\n  {items}"
            )
        if self.skip_topics:
            items = ', '.join(f'"{t}"' for t in self.skip_topics)
            parts.append(
                f"SKIP emails primarily about these topics (the parent doesn't want to see them):\n  {items}"
            )

        if not parts:
            return ''
        return "PARENT PERSONALIZATION:\n" + "\n".join(parts) + "\n"

    def _format_emails_for_prompt(self, emails: List[Dict]) -> str:
        """Format emails for the Claude prompt, truncating long bodies."""
        formatted = []
        for i, email in enumerate(emails, 1):
            body = email.get('body', email.get('snippet', 'No content'))
            # Truncate long emails
            if len(body) > self.max_body_length:
                body = body[:self.max_body_length] + "\n... [truncated]"

            formatted.append(f"""
--- EMAIL {i} ---
From: {email.get('sender', 'Unknown')}
Subject: {email.get('subject', 'No subject')}
Date: {email.get('date', 'Unknown')}

{body}
--- END EMAIL {i} ---
""")
        return '\n'.join(formatted)

    def _generate_conversational_summary(self, results: Dict, emails: List[Dict]) -> str:
        """Generate a warm, conversational summary using Claude."""
        # Build a quick context of what was found
        events = results.get('events', [])
        actions = results.get('action_items', [])
        changes = results.get('schedule_changes', [])
        items = results.get('items_to_bring', [])

        total = len(events) + len(actions) + len(changes) + len(items)

        if total == 0:
            # Still use Claude for a nice empty-state message
            items_summary = "No kid-related items found in today's emails."
        else:
            parts = []
            for e in events:
                parts.append(f"Event: {e.get('title', '')} on {e.get('date', '')}")
            for a in actions:
                parts.append(f"Action ({a.get('urgency', 'low')}): {a.get('task', '')}")
            for c in changes:
                parts.append(f"Schedule change: {c.get('change', '')} on {c.get('date', '')}")
            for it in items:
                parts.append(f"Bring: {it.get('item', '')}")
            items_summary = "\n".join(parts)

        name_greeting = self.user_name if self.user_name else "there"
        today = datetime.now().strftime('%A')

        prompt = f"""Write a 2-3 sentence conversational summary for a parent's daily email digest. Address them as "{name_greeting}". Today is {today}.

Here's what was found in their kid-related emails today:
{items_summary}

The tone should be warm and personal, like a helpful friend giving a quick heads-up. Mention the most important items coming up. If it's a quiet day, acknowledge that. Do NOT use bullet points. Do NOT use emdashes. Keep it natural and brief. No more than 3 sentences."""

        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=300,
                messages=[{"role": "user", "content": prompt}]
            )
            return response.content[0].text.strip()
        except Exception:
            # Fallback to simple summary
            return self._generate_simple_summary(results)

    def _generate_simple_summary(self, results: Dict) -> str:
        """Fallback summary if Claude call fails."""
        parts = []
        schedule_changes = len(results.get('schedule_changes', []))
        if schedule_changes > 0:
            parts.append(f"{schedule_changes} schedule change(s) to note")
        high_urgency = [a for a in results.get('action_items', []) if a.get('urgency') == 'high']
        if high_urgency:
            parts.append(f"{len(high_urgency)} urgent action item(s)")
        events = len(results.get('events', []))
        if events > 0:
            parts.append(f"{events} upcoming event(s)")
        items = len(results.get('items_to_bring', []))
        if items > 0:
            parts.append(f"{items} thing(s) to bring")
        if parts:
            return "Today's digest includes: " + ", ".join(parts) + "."
        else:
            return "No major items found in recent emails. Enjoy the quiet!"

    def _dedupe_events(self, events: List[Dict]) -> List[Dict]:
        """Remove duplicate events based on normalized title and date.

        Uses two strategies:
        1. Substring match: if normalized title A contains B (or vice versa)
        2. Word overlap: if 60%+ of words are shared between titles on the same date

        Keeps the longest/most descriptive title.
        """
        import re

        def normalize(title: str) -> str:
            t = (title or '').strip().lower()
            t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
            t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
            t = re.sub(r'[^\w\s]', ' ', t)
            t = re.sub(r'\s+', ' ', t).strip()
            return t

        def words(s: str) -> set:
            return set(s.split()) - {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}

        def is_similar(a: str, b: str) -> bool:
            # Substring check
            if a in b or b in a:
                return True
            # Word overlap check
            wa, wb = words(a), words(b)
            if not wa or not wb:
                return False
            shorter = min(len(wa), len(wb))
            overlap = len(wa & wb)
            return overlap >= max(2, shorter * 0.6)

        unique = []
        for event in events:
            date = (event.get('date') or '')[:10]
            norm = normalize(event.get('title', ''))
            is_dup = False
            for i, existing in enumerate(unique):
                existing_date = (existing.get('date') or '')[:10]
                if date != existing_date:
                    continue
                existing_norm = normalize(existing.get('title', ''))
                if is_similar(norm, existing_norm):
                    # Keep the longer/more descriptive title
                    if len(event.get('title', '')) > len(existing.get('title', '')):
                        unique[i] = event
                    is_dup = True
                    break
            if not is_dup:
                unique.append(event)
        return unique

    def _dedupe_by_key(self, items: List[Dict], key: str) -> List[Dict]:
        """Remove duplicates based on a specific key."""
        seen = set()
        unique = []
        for item in items:
            val = (item.get(key) or '').lower()
            if val not in seen:
                seen.add(val)
                unique.append(item)
        return unique


def test_parser():
    """Test the parser with sample data."""
    parser = ClaudeParser()

    sample_emails = [
        {
            'id': 'test1',
            'sender': 'info@brownstoneschool.org',
            'subject': 'February/March School Closures',
            'date': 'Thu, 16 Jan 2025 09:00:00 -0500',
            'body': '''Dear Families,

Here are the upcoming school closure dates:

February 17 - Presidents Day (No School)
February 18 - Staff Development Day (No School)
February 19-21 - Winter Break (No School)
March 14 - Parent-Teacher Conferences (Early Dismissal 12pm)

Please plan accordingly!

Best,
Brownstone School'''
        }
    ]

    result = parser.parse_emails(sample_emails)
    print(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    test_parser()
