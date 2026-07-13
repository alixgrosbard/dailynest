# Needs founder

Hub-curated list of things only Alix can do. The morning QA report renders every
top-level `- ` line below verbatim. Keep each item to one line, action first.
Clear a line once it's done. If this list is empty, the report says "Nothing needs
you today."

- Flip QUIET_SUMMARY_COHERENCE=1 and NARRATIVE_POST_FILTER_GROUNDING=1 in Render when ready.
- Delete the exposed Resend API key after the connector works.
- Empty the Mac Trash (56GB).
- Set RENDER_CONTRACT=shadow in Render: turns on the pre-send email checker (logs problems before customers see them; your morning report shows the count).
- Set NEWSLETTER_LINK_FOLLOW=1 in Render: lets DailyNest read enrolled camps' link-only weekly newsletters (the Ramapo Water Day fix).
- Get a free API key at jina.ai and add it in Render as JINA_API_KEY: gives our newsletter-reader its own quota (the shared one is exhausted; this is the last step of the Ramapo fix).
