# Needs founder

Hub-curated list of things only Alix can do. The morning QA report renders every
top-level `- ` line below verbatim. Keep each item to one line, action first.
Clear a line once it's done. If this list is empty, the report says "Nothing needs
you today."

- Aug 17 after they land: quality-check Andrea, Betty, and Meg's first live 2.0 digests (7am format, mailbox scan). Do not email them.
- Homepage hero phone + /sample-digest still show the OLD digest design (pre-redesign pill style) — every visitor's first look is a screenshot of a product you no longer ship. Say go and this gets rebuilt to match the real digest.
- R2 backup setup (10 min): create a Cloudflare R2 bucket named dailynest-backups + an API token, paste the four values into Render (R2_ENDPOINT_URL, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY). Then we run one backup + a restore drill together and arm it.
- Launch save@dailynest.io (15 min, guide: docs/handoffs/FORWARD_IN_DNS_SETUP.md): Namecheap MX for in.dailynest.io, Resend inbound route + webhook secret into Render, Google Admin group for the clean address. Then one test forward + a founder pilot week.
- Reconnect the Resend and Render integrations at claude.ai/customize/connectors (both expired), then delete the old exposed Resend API key.
- Aug 18: fire the September grade advance. Step 1 dry-run (/admin/grade-advance-batch?key=...&dry=1), review every family's email in the preview, then &execute=1&send_email=1. 37 kids advance, 24 families emailed; the email also chases the ~9 kids with no grade recorded. I'll remind you.
- Paste the one-line deploy-protocol adoption note into the quality-fixer and Postgres sessions when you're next in them (I'll give you the line).
- Empty the Mac Trash (56GB).
