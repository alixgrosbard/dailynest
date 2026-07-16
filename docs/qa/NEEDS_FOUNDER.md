# Needs founder

Hub-curated list of things only Alix can do. The morning QA report renders every
top-level `- ` line below verbatim. Keep each item to one line, action first.
Clear a line once it's done. If this list is empty, the report says "Nothing needs
you today."

- Member home verdict: preview at dailynest.io/dashboard?home_v4=1 (now with Pause digests + Report a mistake). One go from you ships it to everyone.
- Pick the security credential placement from the mock (A: inside the privacy answer, C: footer line, or both — recommended A+C).
- R2 backup setup (10 min): create a Cloudflare R2 bucket named dailynest-backups + an API token, paste the four values into Render (R2_ENDPOINT_URL, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY). Then we run one backup + a restore drill together and arm it.
- Launch save@dailynest.io (15 min, guide: docs/handoffs/FORWARD_IN_DNS_SETUP.md): Namecheap MX for in.dailynest.io, Resend inbound route + webhook secret into Render, Google Admin group for the clean address. Then one test forward + a founder pilot week.
- Reconnect the Resend and Render integrations at claude.ai/customize/connectors (both expired), then delete the old exposed Resend API key.
- Flip QUIET_SUMMARY_COHERENCE=1 and NARRATIVE_POST_FILTER_GROUNDING=1 in Render when ready.
- Empty the Mac Trash (56GB).
