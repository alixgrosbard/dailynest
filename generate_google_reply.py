"""Generate the Google OAuth verification reply as a .docx with screenshot placeholders."""

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH


def add_screenshot_placeholder(doc, caption):
    """Insert a visible placeholder box and caption where a screenshot should go."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(f"[ SCREENSHOT PLACEHOLDER: {caption} ]")
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

    # Add a visual spacer line to make the placeholder stand out
    border = doc.add_paragraph()
    border.alignment = WD_ALIGN_PARAGRAPH.CENTER
    border_run = border.add_run("— insert image above —")
    border_run.italic = True
    border_run.font.size = Pt(9)
    border_run.font.color.rgb = RGBColor(0xAA, 0xAA, 0xAA)


def add_heading(doc, text, size=14):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(size)


def add_body(doc, text):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.size = Pt(11)


def add_bullet(doc, text):
    p = doc.add_paragraph(style='List Bullet')
    run = p.add_run(text)
    run.font.size = Pt(11)


def add_numbered(doc, text):
    p = doc.add_paragraph(style='List Number')
    run = p.add_run(text)
    run.font.size = Pt(11)


def main():
    doc = Document()

    # Set default font
    style = doc.styles['Normal']
    style.font.name = 'Calibri'
    style.font.size = Pt(11)

    # Subject line
    subj = doc.add_paragraph()
    subj_label = subj.add_run("Subject: ")
    subj_label.bold = True
    subj.add_run("How to test DailyNest — step-by-step (Project parentos-484618)")

    doc.add_paragraph()

    # Greeting
    add_body(doc, "Hi OAuth Review Team,")
    add_body(
        doc,
        "Thanks for taking another look. I'm sorry the testing path wasn't clear — "
        "here's a clean step-by-step that should let you verify end-to-end "
        "functionality in about 2 minutes after consent."
    )

    # 30-second context
    add_heading(doc, "What DailyNest does (30-second context)", 13)
    add_body(
        doc,
        "DailyNest reads the last 24 hours of a parent's Gmail (read-only), uses AI "
        "to pull out school/kid-related items (permission slips, events, pickup changes, "
        "etc.), and sends a single daily summary email. Users can then add any extracted "
        "event to their Google Calendar with one click. Gmail readonly and Calendar are "
        "the two scopes that power everything visible in the product."
    )

    # Testing path
    add_heading(doc, "Testing path after OAuth consent", 14)

    # Step 1
    add_heading(doc, "Step 1 — Land on the inbox scan preview", 12)
    add_body(
        doc,
        "The OAuth callback (/auth/callback) automatically redirects new users to "
        "/scan-preview. This page begins reading the connected Gmail inbox immediately "
        "and shows the senders and categories it found. This is the first live "
        "demonstration that the gmail.readonly scope is in use. You should see a list "
        "of recent email senders populate within 10–20 seconds."
    )
    add_screenshot_placeholder(doc, "Scan preview page showing Gmail senders being read")

    # Step 2
    add_heading(doc, "Step 2 — Quick onboarding (about 60 seconds)", 12)
    add_body(
        doc,
        "Click \"Continue\" to go to /onboard. You'll be walked through 4 short steps:"
    )
    add_numbered(doc, "/onboard/children — optional: add a kid's name (click \"Skip for now\" if you don't want to)")
    add_numbered(doc, "/onboard/priorities — optional: things to flag (skippable)")
    add_numbered(doc, "/onboard/recipients — optional: add other emails (skippable)")
    add_numbered(doc, "/onboard/schedule — required: pick a timezone, frequency, and delivery time, then click \"Complete setup\"")
    add_body(doc, "Only the schedule step is required. After it, you land on /dashboard.")
    add_screenshot_placeholder(doc, "Onboarding schedule step (the required one)")

    # Step 3
    add_heading(doc, "Step 3 — Trigger a digest on demand", 12)
    add_body(
        doc,
        "On the dashboard you'll see a blue button: \"Send My First Digest\" "
        "(and below it, a \"Send Test Digest — Send Now\" card). Click either one."
    )
    add_bullet(doc, "The app re-scans the last 24 hours of Gmail, parses the emails with AI, and emails the resulting digest to the logged-in account.")
    add_bullet(doc, "Delivery typically takes 30–60 seconds. The dashboard will update when it's done.")
    add_bullet(doc, "Rate limit: one on-demand digest every 5 minutes.")
    add_screenshot_placeholder(doc, "Dashboard with 'Send My First Digest' button")

    # Step 4
    add_heading(doc, "Step 4 — Verify Gmail data was used", 12)
    add_body(
        doc,
        "After the digest lands, you can confirm the gmail.readonly scope was exercised "
        "in three places:"
    )
    add_numbered(doc, "The digest email itself in the reviewer inbox — generated from the scanned Gmail data.")
    add_numbered(doc, "Dashboard /dashboard — a \"What we scanned\" panel lists the senders from your inbox that were processed, along with email and event counts.")
    add_numbered(doc, "History /history — a timeline of every item the app has extracted from Gmail.")
    add_screenshot_placeholder(doc, "Delivered digest email in reviewer inbox")
    add_screenshot_placeholder(doc, "Dashboard 'What we scanned' panel")

    # Step 5 — Calendar scope
    add_heading(doc, "Step 5 — Verify the Calendar scope in action", 12)
    add_body(
        doc,
        "Inside the digest email, every event has a \"+ Calendar\" button next to it. "
        "Click one — it opens a confirmation page, and on confirm the event is added "
        "directly to your Google Calendar via the calendar scope. This is the entire "
        "reason the Calendar scope is requested: so parents don't have to re-type dates "
        "from school emails."
    )
    add_screenshot_placeholder(doc, "'+ Calendar' button in a digest email + event added to Google Calendar")

    # Empty inbox section
    add_heading(doc, "If the reviewer's test inbox has no parent/school emails", 13)
    add_body(
        doc,
        "This is handled gracefully — the digest still sends with a friendly empty-state "
        "message: \"No school emails in the past 24 hours. Enjoy the quiet!\" The subject "
        "line becomes \"DailyNest | [date] | All quiet\". So you'll get a real delivered "
        "digest email regardless of inbox contents, which is enough to confirm the OAuth "
        "integration works."
    )
    add_body(
        doc,
        "That said, if you'd like to see the AI extraction actually produce events and "
        "action items (and try the \"+ Calendar\" button from Step 5), the easiest way "
        "is to email yourself 2–3 sample parent-type emails from another account first. "
        "You can copy/paste these:"
    )

    # Sample email 1
    sample_p = doc.add_paragraph()
    sample_p.add_run("Subject: ").bold = True
    sample_p.add_run("Field trip permission slip — due Friday")
    add_body(
        doc,
        "Body: Hi parents, please sign and return the attached permission slip for our "
        "field trip to the Natural History Museum on Friday, May 2. Bring a bag lunch. "
        "Cost: $12. Thanks, Ms. Rivera"
    )

    # Sample email 2
    sample_p2 = doc.add_paragraph()
    sample_p2.add_run("Subject: ").bold = True
    sample_p2.add_run("School closed Monday for snow day")
    add_body(
        doc,
        "Body: Due to the storm, school will be closed on Monday, April 21. All "
        "after-school activities are also canceled. Stay warm!"
    )

    # Sample email 3
    sample_p3 = doc.add_paragraph()
    sample_p3.add_run("Subject: ").bold = True
    sample_p3.add_run("Soccer practice moved to 5:30pm Tuesday")
    add_body(
        doc,
        "Body: Hi families, practice this Tuesday has been moved from 4:00 to 5:30pm "
        "at the same field. Please bring shin guards. — Coach Miller"
    )

    add_body(
        doc,
        "Send those to the reviewer's Gmail, then click \"Send My First Digest\" on the "
        "dashboard and you'll see a fully populated digest with events, action items, "
        "and deadlines — each with a \"+ Calendar\" button to add to Google Calendar."
    )
    add_screenshot_placeholder(doc, "Fully populated digest with extracted events + '+ Calendar' buttons")

    # Scopes section
    add_heading(doc, "OAuth scopes used", 13)
    add_bullet(doc, "gmail.readonly — reads the last 24 hours of mail to find kid-related emails.")
    add_bullet(doc, "calendar — powers the \"+ Calendar\" button in every digest email. Clicking it adds the event directly to the user's Google Calendar so they don't have to re-type dates from school emails.")
    add_bullet(doc, "userinfo.email / userinfo.profile / openid — identify the signed-in user.")

    # Test credentials
    add_heading(doc, "Test URL and credentials", 13)
    add_bullet(doc, "Production URL: https://dailynest.io")
    add_bullet(doc, "Sign in with any Google account at https://dailynest.io/login")
    add_bullet(doc, "No invite code or test account required")

    # Closing
    add_body(
        doc,
        "Please let me know if anything is still unclear — happy to jump on a quick "
        "screen-share or send a short video walkthrough if it would help move the "
        "review along."
    )

    doc.add_paragraph()
    add_body(doc, "Thanks,")
    add_body(doc, "Alix")
    add_body(doc, "Founder, DailyNest")
    add_body(doc, "alix@dailynest.io")

    # Save
    output_path = '/Users/alix.anfang/dailynest/DailyNest_Google_OAuth_Reply.docx'
    doc.save(output_path)
    print(f"Saved: {output_path}")


if __name__ == '__main__':
    main()
