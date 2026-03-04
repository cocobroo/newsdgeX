#!/bin/bash
# ─────────────────────────────────────────────────────────────────
#  X Breaking News Bot — Startup Script
# ─────────────────────────────────────────────────────────────────

set -e

# Check Python
if ! command -v python3 &>/dev/null; then
    echo "ERROR: python3 not found. Install Python 3.11+."
    exit 1
fi

PYTHON=$(command -v python3.11 || command -v python3 || echo "python3")

# Create .env from example if missing
if [ ! -f .env ]; then
    echo "Creating .env from .env.example..."
    cp .env.example .env
    echo ""
    echo "─────────────────────────────────────────────────────────────"
    echo "  ACTION REQUIRED:"
    echo "  Edit .env and fill in your X API credentials."
    echo "  Then run this script again."
    echo "─────────────────────────────────────────────────────────────"
    echo ""
    exit 0
fi

# Create virtualenv if missing
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    $PYTHON -m venv .venv
fi

# Activate virtualenv
source .venv/bin/activate

# Install dependencies
echo "Installing dependencies..."
pip install -q -r requirements.txt

# Install Playwright browsers (only needed once)
if [ ! -f ".playwright_installed" ]; then
    echo "Installing Playwright browsers (first time only)..."
    playwright install chromium
    touch .playwright_installed
fi

echo ""
echo "═══════════════════════════════════════════════════════════════"
echo "  X Breaking News Bot — RUNNING"
echo "  Press Ctrl+C to stop."
echo "═══════════════════════════════════════════════════════════════"
echo ""

# Run the bot with auto-restart via nohup for 24/7 operation
# Use 'python bot.py' directly for foreground (logs visible)
# Use the nohup line below for background daemon mode

# FOREGROUND (default — see logs in terminal):
python bot.py

# BACKGROUND (uncomment to run as daemon, logs go to bot.log):
# nohup python bot.py >> bot.log 2>&1 &
# echo "Bot started in background. PID: $!"
# echo "Logs: tail -f bot.log"
