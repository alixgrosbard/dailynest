#!/bin/bash
# Start DailyNest - runs web server and daily 7pm scheduler

cd "$(dirname "$0")"

# Activate virtual environment
source venv/bin/activate

# ANTHROPIC_API_KEY must already be set in your shell environment (e.g. in
# ~/.zshrc or ~/.bashrc). The Anthropic SDK reads it automatically; this
# script no longer hardcodes a key.
if [ -z "$ANTHROPIC_API_KEY" ]; then
    echo "ERROR: ANTHROPIC_API_KEY is not set in your environment."
    echo "Add it to ~/.zshrc or ~/.bashrc, then re-run this script."
    exit 1
fi

echo "🏠 Starting DailyNest..."
echo "   - Web server on http://localhost:5050"
echo "   - Daily digest at 7:00 PM ET"
echo ""
echo "Press Ctrl+C to stop"
echo ""

python main.py --server-bg
