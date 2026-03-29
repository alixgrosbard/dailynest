#!/bin/bash
# Start DailyNest - runs web server and daily 7pm scheduler

cd "$(dirname "$0")"

# Activate virtual environment
source venv/bin/activate

# Set API key (you can also add this to your ~/.zshrc or ~/.bashrc)
export ANTHROPIC_API_KEY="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"

echo "🏠 Starting DailyNest..."
echo "   - Web server on http://localhost:5050"
echo "   - Daily digest at 7:00 PM ET"
echo ""
echo "Press Ctrl+C to stop"
echo ""

python main.py --server-bg
