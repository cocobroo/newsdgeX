"""
Main bot orchestrator.
Connects scraper → formatter → poster in an async pipeline.
Runs 24/7 with auto-restart on failure.
"""

import asyncio
import logging
import os
import signal
import sys
from datetime import datetime

import colorlog
from dotenv import load_dotenv

from db import Database
from formatter import format_headline
from poster import XPoster
from scraper import GlintScraper

load_dotenv()

# ── Logging setup ────────────────────────────────────────────────────────────
handler = colorlog.StreamHandler()
handler.setFormatter(colorlog.ColoredFormatter(
    "%(log_color)s%(asctime)s [%(levelname)s] %(message)s%(reset)s",
    datefmt="%H:%M:%S",
    log_colors={
        "DEBUG": "cyan",
        "INFO": "green",
        "WARNING": "yellow",
        "ERROR": "red",
        "CRITICAL": "bold_red",
    },
))
logging.basicConfig(level=logging.INFO, handlers=[handler])
logger = logging.getLogger("bot")

# ── Config from .env ─────────────────────────────────────────────────────────
X_API_KEY = os.getenv("X_API_KEY", "")
X_API_SECRET = os.getenv("X_API_SECRET", "")
X_ACCESS_TOKEN = os.getenv("X_ACCESS_TOKEN", "")
X_ACCESS_TOKEN_SECRET = os.getenv("X_ACCESS_TOKEN_SECRET", "")

# How often to poll (seconds) — lower = faster but more CPU
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "2"))

# Minimum seconds between tweets (avoid spam; free tier: 1500/month = 1 per ~30min ok,
# but breaking news can cluster — set to 60s minimum)
MIN_TWEET_INTERVAL = float(os.getenv("MIN_TWEET_INTERVAL", "60"))

# Only post if item has breaking keywords (True = strict, False = post everything)
REQUIRE_BREAKING = os.getenv("REQUIRE_BREAKING", "false").lower() == "true"

# Headless browser for glint.trade (False = shows browser window for login)
HEADLESS = os.getenv("HEADLESS", "true").lower() == "true"


def _validate_config():
    missing = []
    if not X_API_KEY:
        missing.append("X_API_KEY")
    if not X_API_SECRET:
        missing.append("X_API_SECRET")
    if not X_ACCESS_TOKEN:
        missing.append("X_ACCESS_TOKEN")
    if not X_ACCESS_TOKEN_SECRET:
        missing.append("X_ACCESS_TOKEN_SECRET")
    if missing:
        logger.critical("Missing required env vars: %s", ", ".join(missing))
        logger.critical("Copy .env.example to .env and fill in your X API credentials.")
        sys.exit(1)


async def run_bot():
    _validate_config()

    db = Database()
    await db.connect()

    poster = XPoster(
        api_key=X_API_KEY,
        api_secret=X_API_SECRET,
        access_token=X_ACCESS_TOKEN,
        access_token_secret=X_ACCESS_TOKEN_SECRET,
    )
    poster.set_min_interval(MIN_TWEET_INTERVAL)

    scraper = GlintScraper(headless=HEADLESS)

    logger.info("=" * 60)
    logger.info("  X Breaking News Bot — Starting up")
    logger.info("  Poll interval : %.1fs", POLL_INTERVAL)
    logger.info("  Min tweet gap : %.0fs", MIN_TWEET_INTERVAL)
    logger.info("  Require breaking keywords: %s", REQUIRE_BREAKING)
    logger.info("=" * 60)

    stats = await db.get_stats()
    logger.info("Historical stats: %d total tweets, %d in last 24h",
                stats["total_posted"], stats["posted_last_24h"])

    try:
        async for news_item in scraper.stream(poll_interval=POLL_INTERVAL):
            # Skip if already posted (across restarts)
            if await db.was_posted(news_item.raw_id):
                continue

            # Format the headline
            post = format_headline(news_item.text)
            if post is None:
                logger.debug("Skipped (too short/noisy): %s", news_item.text[:60])
                continue

            # Apply REQUIRE_BREAKING filter if enabled
            if REQUIRE_BREAKING and not post.is_breaking:
                logger.debug("Skipped (not breaking): %s", news_item.text[:60])
                continue

            logger.info("─" * 60)
            logger.info("POSTING: %s", post.content[:120])

            result = poster.post(post.content)

            if result.success:
                await db.mark_posted(news_item.raw_id, post.content, result.url)
                logger.info("SUCCESS: %s", result.url)
            elif result.error == "duplicate":
                # Still mark as posted to avoid retrying
                await db.mark_posted(news_item.raw_id, post.content, None)
            else:
                logger.warning("Post failed (%s) — will retry next scan.", result.error)

    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        await scraper.stop()
        await db.close()
        stats = await db.get_stats() if False else {"total_posted": poster.post_count}
        logger.info("Session ended. Posted %d tweets this session.", poster.post_count)


async def main_with_restart():
    """Run the bot with automatic restart on unexpected crashes."""
    restart_count = 0
    max_restart_delay = 300  # 5 minutes max

    while True:
        try:
            await run_bot()
            break  # Clean exit (KeyboardInterrupt)
        except SystemExit:
            break
        except Exception as e:
            restart_count += 1
            delay = min(30 * restart_count, max_restart_delay)
            logger.error("Bot crashed (attempt %d): %s", restart_count, e)
            logger.error("Restarting in %ds...", delay)
            await asyncio.sleep(delay)


if __name__ == "__main__":
    # Handle Ctrl+C gracefully
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(main_with_restart())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
    finally:
        loop.close()
