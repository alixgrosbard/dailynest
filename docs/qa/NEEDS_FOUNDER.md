# Needs founder

Hub-curated list of things only Alix can do. The morning QA report renders every
top-level `- ` line below verbatim. Keep each item to one line, action first.
Clear a line once it's done. If this list is empty, the report says "Nothing needs
you today."

- URGENT — check Stripe for 3 subscriptions likely still charging deleted accounts (found during Postgres migration scoping, same class as the Deepshikha bug, predates that fix): sub_1TYx5gKHUpzKtnRHjKVJ253R, sub_1TbmZDKHUpzKtnRHHLa6g4rU, sub_1TmsIhKHUpzKtnRHY819BLlI. Each is attached to a household whose owning account no longer exists in the database at all. Search each ID in Stripe, cancel and refund if it's still active.
- Homepage hero phone + /sample-digest still show the OLD digest design (pre-redesign pill style) — every visitor's first look is a screenshot of a product you no longer ship. Say go and this gets rebuilt to match the real digest.
- R2 backup setup (10 min): create a Cloudflare R2 bucket named dailynest-backups + an API token, paste the four values into Render (R2_ENDPOINT_URL, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY). Then we run one backup + a restore drill together and arm it.
- Launch save@dailynest.io (15 min, guide: docs/handoffs/FORWARD_IN_DNS_SETUP.md): Namecheap MX for in.dailynest.io, Resend inbound route + webhook secret into Render, Google Admin group for the clean address. Then one test forward + a founder pilot week.
- Reconnect the Resend and Render integrations at claude.ai/customize/connectors (both expired), then delete the old exposed Resend API key.
- Flip QUIET_SUMMARY_COHERENCE=1 and NARRATIVE_POST_FILTER_GROUNDING=1 in Render when ready.
- Empty the Mac Trash (56GB).
