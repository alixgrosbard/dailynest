"""
Claude API integration for parsing school emails.
Extracts events, action items, schedule changes, and items to bring.
"""

import json
import os
from datetime import datetime
from typing import List, Dict, Any

import anthropic


class ClaudeParser:
    def __init__(self, model: str = "claude-sonnet-4-20250514", children: List[Dict] = None):
        self.client = anthropic.Anthropic()  # Uses ANTHROPIC_API_KEY env var
        self.model = model
        self.children = children or []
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

                # Merge results
                all_results['events'].extend(batch_result.get('events', []))
                all_results['action_items'].extend(batch_result.get('action_items', []))
                all_results['schedule_changes'].extend(batch_result.get('schedule_changes', []))
                all_results['items_to_bring'].extend(batch_result.get('items_to_bring', []))
            except Exception as e:
                print(f"  Error processing batch {batch_num}: {e}")
                continue

        # Deduplicate events by title+date
        all_results['events'] = self._dedupe_events(all_results['events'])
        all_results['schedule_changes'] = self._dedupe_by_key(all_results['schedule_changes'], 'change')

        # Generate overall summary
        all_results['summary'] = self._generate_summary(all_results)

        return all_results

    def _parse_batch(self, emails: List[Dict]) -> Dict[str, Any]:
        """Parse a single batch of emails."""
        emails_text = self._format_emails_for_prompt(emails)
        children_info = self._format_children_info()

        prompt = f"""You are a helpful assistant for a busy working parent. Your job is to analyze school and activity emails and extract important information.

CHILDREN IN THE FAMILY:
{children_info}

TODAY'S DATE: {datetime.now().strftime('%A, %B %d, %Y')}

EMAILS TO ANALYZE:
{emails_text}

Please analyze these emails and extract ALL relevant information. Be thorough - don't miss anything a parent would need to know!

IMPORTANT:
- Extract ALL dates mentioned, especially school closures, days off, holidays, breaks
- Include activity schedules (baseball, dance, etc.)
- For multi-day closures or breaks, create ONE event with start and end dates
- If an email lists multiple dates (like "school closed Feb 17, 18, 19"), extract EACH as a separate event

For each item, identify which child it's for based on context. If unclear, mark as "Both" or "Unknown".

Return your response as a JSON object with this exact structure:
{{
    "events": [
        {{
            "title": "Event name",
            "date": "YYYY-MM-DD or YYYY-MM-DD HH:MM if time specified",
            "end_date": "YYYY-MM-DD HH:MM if applicable, otherwise null",
            "all_day": true/false,
            "child": "Jack/Lucie/Both/Unknown",
            "location": "Location if mentioned",
            "description": "Brief description",
            "source_subject": "Original email subject"
        }}
    ],
    "action_items": [
        {{
            "task": "What needs to be done",
            "deadline": "YYYY-MM-DD if specified, otherwise null",
            "urgency": "high/medium/low",
            "child": "Jack/Lucie/Both/Unknown",
            "source_subject": "Original email subject"
        }}
    ],
    "schedule_changes": [
        {{
            "change": "Description of the schedule change",
            "date": "YYYY-MM-DD",
            "type": "half_day/early_dismissal/closure/delay/other",
            "new_time": "New pickup/dismissal time if applicable",
            "child": "Jack/Lucie/Both/Unknown",
            "source_subject": "Original email subject"
        }}
    ],
    "items_to_bring": [
        {{
            "item": "What to bring/buy",
            "date_needed": "YYYY-MM-DD if specified",
            "child": "Jack/Lucie/Both/Unknown",
            "notes": "Any additional details",
            "source_subject": "Original email subject"
        }}
    ]
}}

GUIDELINES:
1. Extract ALL dates - school closures, holidays, breaks, activity schedules
2. For action items, prioritize things with deadlines
3. Flag any schedule changes prominently - these affect pickup/dropoff!
4. Permission slips and forms = HIGH urgency
5. Payment deadlines = MEDIUM urgency
6. Calculate actual dates from relative references (e.g., "next Tuesday")
7. Events without specific times should have all_day: true
8. Be specific about which child based on school/activity mentioned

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
            # Find the end of the code block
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

    def _format_children_info(self) -> str:
        """Format children information for the prompt."""
        if not self.children:
            return "No children configured"

        lines = []
        for child in self.children:
            lines.append(
                f"- {child['name']}: {child['school']}, "
                f"Class/Room: {child['class_identifier']}, "
                f"Keywords: {', '.join(child.get('keywords', []))}"
            )
        return '\n'.join(lines)

    def _dedupe_events(self, events: List[Dict]) -> List[Dict]:
        """Remove duplicate events based on title and date."""
        seen = set()
        unique = []
        for event in events:
            key = (event.get('title', '').lower(), event.get('date', ''))
            if key not in seen:
                seen.add(key)
                unique.append(event)
        return unique

    def _dedupe_by_key(self, items: List[Dict], key: str) -> List[Dict]:
        """Remove duplicates based on a specific key."""
        seen = set()
        unique = []
        for item in items:
            val = item.get(key, '').lower()
            if val not in seen:
                seen.add(val)
                unique.append(item)
        return unique

    def _generate_summary(self, results: Dict) -> str:
        """Generate a friendly summary of all extracted items."""
        parts = []

        # Count schedule changes
        schedule_changes = len(results.get('schedule_changes', []))
        if schedule_changes > 0:
            parts.append(f"{schedule_changes} schedule change(s) to note")

        # Count high urgency items
        high_urgency = [a for a in results.get('action_items', []) if a.get('urgency') == 'high']
        if high_urgency:
            parts.append(f"{len(high_urgency)} urgent action item(s)")

        # Count upcoming events
        events = len(results.get('events', []))
        if events > 0:
            parts.append(f"{events} upcoming event(s)")

        # Count items to bring
        items = len(results.get('items_to_bring', []))
        if items > 0:
            parts.append(f"{items} thing(s) to bring")

        if parts:
            return "This digest includes: " + ", ".join(parts) + ". Check the details below!"
        else:
            return "No major items found in recent emails. Enjoy the quiet!"


def test_parser():
    """Test the parser with sample data."""
    parser = ClaudeParser(
        children=[
            {
                'name': 'Jack',
                'school': 'Ethical Culture Fieldston',
                'class_identifier': '1S',
                'keywords': ['fieldston', 'ethical culture', 'ecfs', '1S']
            },
            {
                'name': 'Lucie',
                'school': 'Brownstone',
                'class_identifier': 'Oak Room',
                'keywords': ['brownstone', 'oak room', 'oak']
            }
        ]
    )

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
