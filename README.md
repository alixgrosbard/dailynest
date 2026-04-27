# DailyNest - Your Family Command Center

A Python app that automatically parses school and activity emails and sends you a daily digest with action items, events, and schedule changes.

## Features

- **Gmail Integration**: Scans your Gmail for school-related emails
- **Smart Filtering**: Catches emails by sender, subject keywords, or body content
- **AI-Powered Parsing**: Uses Claude to extract events, action items, schedule changes, and things to bring
- **Child Attribution**: Identifies which child each item is for (Jack, Lucie, or both)
- **Beautiful Digest**: Sends a formatted HTML email at 7pm with everything organized by urgency
- **Calendar Integration**: One-click "Add to Calendar" buttons with confirmation pages
- **Duplicate Prevention**: Won't process the same email twice

## Quick Start

### 1. Install Dependencies

```bash
cd dailynest
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Set Up Google Cloud Credentials (Gmail + Calendar)

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a new project (or select existing)
3. Enable these APIs:
   - Gmail API
   - Google Calendar API
4. Configure OAuth consent screen:
   - User type: External
   - Add your email as a test user
   - Scopes needed:
     - `https://www.googleapis.com/auth/gmail.readonly`
     - `https://www.googleapis.com/auth/gmail.send`
     - `https://www.googleapis.com/auth/calendar`
5. Create OAuth 2.0 credentials:
   - Application type: Desktop app
   - Download the JSON file
   - Rename it to `credentials.json`
   - Move it to `dailynest/credentials/credentials.json`

### 3. Set Up Anthropic API Key

Get your API key from [Anthropic Console](https://console.anthropic.com/)

```bash
export ANTHROPIC_API_KEY="your-api-key-here"
```

Or add it to your shell profile (`~/.bashrc`, `~/.zshrc`, etc.)

### 4. Configure DailyNest

Edit `config.yaml`:

```yaml
# Set your email address
user_email: "your-actual-email@gmail.com"

# The watched senders are pre-configured for your schools
# Add any additional teacher emails here

# Adjust digest time if needed (default: 7pm ET)
digest:
  send_time: "19:00"
  timezone: "America/New_York"
```

### 5. First Run - Authorize Gmail

```bash
python main.py --test
```

This will:
1. Open a browser window for Google OAuth (first time only)
2. Run with sample test emails
3. Generate a preview of the digest

Check `data/digest_preview.html` to see what the email will look like!

### 6. Run for Real

```bash
# Run digest now (scans real Gmail)
python main.py

# Or run with scheduler (sends at 7pm daily)
python main.py --schedule
```

## Running Options

```bash
# Run digest immediately
python main.py

# Test with sample emails (no Gmail needed)
python main.py --test

# Run scheduler only (background, sends at configured time)
python main.py --schedule

# Run web server only (for calendar confirmations)
python main.py --server

# Run both scheduler and web server together (recommended for production)
python main.py --server-bg
```

## Setting Up Daily Runs

### Option A: Using the Built-in Scheduler

```bash
# This runs continuously and sends the digest at 7pm ET daily
python main.py --server-bg
```

Keep this running in a terminal, or use a process manager like `pm2` or `systemd`.

### Option B: Using Cron (Linux/Mac)

```bash
# Edit crontab
crontab -e

# Add this line (runs at 7pm ET every day)
0 19 * * * cd /path/to/dailynest && /path/to/venv/bin/python main.py >> /path/to/dailynest/logs/cron.log 2>&1
```

### Option C: Using Task Scheduler (Windows)

1. Open Task Scheduler
2. Create Basic Task
3. Trigger: Daily at 7:00 PM
4. Action: Start a program
5. Program: `C:\path\to\venv\Scripts\python.exe`
6. Arguments: `main.py`
7. Start in: `C:\path\to\dailynest`

## Calendar Confirmation Links

When you click "Add to Calendar" in the digest email:

1. The link goes to your DailyNest web server
2. You see a confirmation page with event details
3. Click "Add to Calendar" to actually add it
4. The event appears in your Google Calendar

**For this to work**, the web server must be running:

```bash
# Local (computer must be on)
python main.py --server

# Or combined with scheduler
python main.py --server-bg
```

**For remote access** (clicking from your phone):
- Deploy to a server (see "Deployment" section below)
- Or use a tunnel like ngrok: `ngrok http 5000`
- Update `base_url` in config.yaml to your public URL

## Deployment

DailyNest runs on **Render**. The full live setup (web service + 3 cron services) is documented in `render.yaml` and in `CLAUDE.md`.

In short:
- Web service: `gunicorn web_server:app --bind 0.0.0.0:10000 --workers 1 --timeout 240` on a 1GB persistent disk at `/var/data` (SQLite lives there).
- Cron services: `dailynest-briefing` (hourly), `dailynest-blog-drafter` (weekly), `dailynest-publish-reminder` (daily). All call HTTP endpoints on the web service.
- All env vars (`ANTHROPIC_API_KEY`, `GOOGLE_CLIENT_ID`, `STRIPE_SECRET_KEY`, etc.) are set in the Render dashboard, not in source.

`git push` to `main` triggers an auto-deploy on Render. There is no staging environment.

If you're rebuilding from scratch, `render.yaml` documents every service and env var the project needs.

## File Structure

```
dailynest/
├── config.yaml           # Your configuration (edit this!)
├── requirements.txt      # Python dependencies
├── main.py              # Main orchestrator
├── gmail_client.py      # Gmail API integration
├── claude_parser.py     # Claude AI parsing
├── calendar_client.py   # Google Calendar integration
├── digest_sender.py     # Email digest generator
├── web_server.py        # Flask server for calendar confirmations
├── database.py          # SQLite for tracking processed emails
├── sample_emails.py     # Test emails for development
├── credentials/         # Your Google OAuth credentials (gitignored)
│   ├── credentials.json # Download from Google Cloud Console
│   └── token.json       # Generated after first OAuth
└── data/                # Database and logs (gitignored)
    └── dailynest.db      # SQLite database
```

## Troubleshooting

### "credentials.json not found"
Download OAuth credentials from Google Cloud Console and save to `credentials/credentials.json`

### "ANTHROPIC_API_KEY not set"
Export your API key: `export ANTHROPIC_API_KEY="your-key"`

### "No emails found"
- Check that watched senders in config.yaml match actual sender addresses
- Try broadening the `scan_hours` setting
- Check Gmail to verify you have emails from those senders

### "Calendar links don't work"
- Make sure the web server is running (`python main.py --server`)
- Check that `base_url` in config.yaml matches where the server is running
- For mobile access, you need a public URL (deploy or use ngrok)

### OAuth errors
- Delete `credentials/token.json` and re-authorize
- Make sure your email is added as a test user in Google Cloud Console

## Privacy & Security

- All data stays on your machine (or your server)
- Emails are processed locally, only sent to Claude API for parsing
- No data is stored externally except in Google Calendar (when you confirm events)
- The SQLite database only stores email IDs and event details locally

## License

MIT - Use freely for your family!
