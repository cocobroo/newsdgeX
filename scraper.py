"""
Scraper for glint.trade/terminal using Playwright.
Monitors for new news items and yields them in real-time.
Handles login session persistence via cookies.
"""

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Set

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

logger = logging.getLogger(__name__)

COOKIES_FILE = Path("session_cookies.json")
GLINT_URL = "https://glint.trade/terminal"

# CSS selectors to try for news items — adjust if glint.trade changes their DOM
NEWS_SELECTORS = [
    "[class*='news']",
    "[class*='feed']",
    "[class*='headline']",
    "[class*='alert']",
    "[class*='item']",
    "[class*='story']",
    "[class*='message']",
    "[class*='terminal']",
    "li",
    "article",
]

# Minimum text length to consider an element a news item
MIN_TEXT_LENGTH = 15
MAX_TEXT_LENGTH = 500


@dataclass
class NewsItem:
    text: str
    source: str
    timestamp: datetime
    raw_id: str  # unique fingerprint


def _fingerprint(text: str) -> str:
    """Create a short stable ID for a news item based on its content."""
    import hashlib
    return hashlib.md5(text.strip().lower()[:120].encode()).hexdigest()[:16]


class GlintScraper:
    def __init__(self, headless: bool = True):
        self.headless = headless
        self._seen: Set[str] = set()
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    async def _save_cookies(self):
        cookies = await self._context.cookies()
        COOKIES_FILE.write_text(json.dumps(cookies, indent=2))
        logger.info("Session cookies saved.")

    async def _load_cookies(self) -> bool:
        if COOKIES_FILE.exists():
            cookies = json.loads(COOKIES_FILE.read_text())
            if cookies:
                await self._context.add_cookies(cookies)
                logger.info("Loaded saved session cookies.")
                return True
        return False

    async def _detect_news_container(self, page: Page) -> str | None:
        """Auto-detect which selector contains the news feed."""
        for sel in NEWS_SELECTORS:
            try:
                elements = await page.query_selector_all(sel)
                candidates = []
                for el in elements[:30]:
                    text = (await el.inner_text()).strip()
                    if MIN_TEXT_LENGTH < len(text) < MAX_TEXT_LENGTH:
                        candidates.append(text)
                if len(candidates) >= 3:
                    logger.info("News container detected with selector: %s", sel)
                    return sel
            except Exception:
                continue
        return None

    async def _extract_news_from_page(self, page: Page, selector: str) -> list[NewsItem]:
        """Extract all visible news items from the page."""
        items = []
        try:
            elements = await page.query_selector_all(selector)
            for el in elements:
                try:
                    text = (await el.inner_text()).strip()
                    if not (MIN_TEXT_LENGTH < len(text) < MAX_TEXT_LENGTH):
                        continue
                    # Skip navigation, buttons, footers
                    tag = await el.evaluate("el => el.tagName.toLowerCase()")
                    if tag in ("nav", "button", "footer", "header", "script", "style"):
                        continue
                    fp = _fingerprint(text)
                    if fp not in self._seen:
                        items.append(NewsItem(
                            text=text,
                            source="glint.trade",
                            timestamp=datetime.utcnow(),
                            raw_id=fp,
                        ))
                except Exception:
                    continue
        except Exception as e:
            logger.debug("Error extracting news: %s", e)
        return items

    async def _wait_for_login(self, page: Page):
        """Open browser visibly so user can log in manually, then save cookies."""
        logger.warning("=" * 60)
        logger.warning("ACTION REQUIRED: Log in to glint.trade in the browser window.")
        logger.warning("The bot will continue automatically once you're logged in.")
        logger.warning("=" * 60)

        # Wait for URL to NOT be login/auth related
        await page.wait_for_url(
            lambda url: "login" not in url.lower() and "auth" not in url.lower() and "signin" not in url.lower(),
            timeout=300_000,  # 5 minute timeout for manual login
        )
        await asyncio.sleep(2)
        await self._save_cookies()
        logger.info("Login detected. Session saved.")

    async def _is_logged_in(self, page: Page) -> bool:
        """Check if we're on the terminal (logged in) or redirected to login."""
        url = page.url.lower()
        return "login" not in url and "signin" not in url and "auth" not in url

    async def start(self):
        """Initialize the browser and navigate to glint.trade."""
        playwright = await async_playwright().start()
        self._browser = await playwright.chromium.launch(
            headless=self.headless,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        self._context = await self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1920, "height": 1080},
        )

        has_cookies = await self._load_cookies()
        self._page = await self._context.new_page()

        logger.info("Navigating to %s ...", GLINT_URL)
        try:
            await self._page.goto(GLINT_URL, wait_until="domcontentloaded", timeout=30_000)
        except Exception as e:
            logger.error("Navigation error: %s", e)

        await asyncio.sleep(3)

        if not await self._is_logged_in(self._page):
            if self.headless:
                # Relaunch visible for manual login
                await self._browser.close()
                self._browser = await playwright.chromium.launch(headless=False)
                self._context = await self._browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    )
                )
                self._page = await self._context.new_page()
                await self._page.goto(GLINT_URL, wait_until="domcontentloaded", timeout=30_000)

            await self._wait_for_login(self._page)

            # Navigate back to terminal after login
            await self._page.goto(GLINT_URL, wait_until="domcontentloaded", timeout=30_000)
            await asyncio.sleep(3)

        logger.info("Logged in. Terminal loaded.")

    async def stream(self, poll_interval: float = 3.0) -> AsyncGenerator[NewsItem, None]:
        """
        Continuously monitor glint.trade/terminal for new news.
        Yields NewsItem objects as they appear.
        """
        if self._page is None:
            await self.start()

        # Auto-detect the news container selector
        selector = None
        for attempt in range(10):
            selector = await self._detect_news_container(self._page)
            if selector:
                break
            logger.debug("Selector detection attempt %d failed, waiting...", attempt + 1)
            await asyncio.sleep(5)

        if not selector:
            logger.warning("Could not auto-detect news container. Using fallback: 'div'")
            selector = "div"

        # Seed seen set with items already on screen (don't post old news on startup)
        initial_items = await self._extract_news_from_page(self._page, selector)
        for item in initial_items:
            self._seen.add(item.raw_id)
        logger.info("Seeded %d existing items. Now watching for NEW items...", len(initial_items))

        # Inject a MutationObserver for faster detection of new DOM nodes
        await self._page.evaluate("""
            window.__newNodes = [];
            const observer = new MutationObserver(mutations => {
                for (const m of mutations) {
                    for (const node of m.addedNodes) {
                        if (node.nodeType === 1) {
                            window.__newNodes.push(node.innerText || node.textContent || '');
                        }
                    }
                }
            });
            observer.observe(document.body, { childList: true, subtree: true });
        """)
        logger.info("MutationObserver injected. Streaming news...")

        while True:
            try:
                # Fast path: check MutationObserver buffer
                new_texts = await self._page.evaluate("""
                    (() => {
                        const nodes = window.__newNodes.splice(0);
                        return nodes;
                    })()
                """)

                for raw_text in new_texts:
                    text = raw_text.strip()
                    if not (MIN_TEXT_LENGTH < len(text) < MAX_TEXT_LENGTH):
                        continue
                    fp = _fingerprint(text)
                    if fp not in self._seen:
                        self._seen.add(fp)
                        item = NewsItem(
                            text=text,
                            source="glint.trade",
                            timestamp=datetime.utcnow(),
                            raw_id=fp,
                        )
                        logger.info("NEW: %s", text[:80])
                        yield item

                # Slow path: full DOM scan every poll_interval
                all_items = await self._extract_news_from_page(self._page, selector)
                for item in all_items:
                    if item.raw_id not in self._seen:
                        self._seen.add(item.raw_id)
                        logger.info("NEW (scan): %s", item.text[:80])
                        yield item

                await asyncio.sleep(poll_interval)

            except Exception as e:
                logger.error("Stream error: %s — reconnecting in 10s...", e)
                await asyncio.sleep(10)
                try:
                    await self._page.reload(wait_until="domcontentloaded", timeout=30_000)
                    await asyncio.sleep(3)
                    # Re-inject observer after reload
                    await self._page.evaluate("""
                        window.__newNodes = [];
                        const observer = new MutationObserver(mutations => {
                            for (const m of mutations) {
                                for (const node of m.addedNodes) {
                                    if (node.nodeType === 1) {
                                        window.__newNodes.push(node.innerText || node.textContent || '');
                                    }
                                }
                            }
                        });
                        observer.observe(document.body, { childList: true, subtree: true });
                    """)
                except Exception as reload_err:
                    logger.error("Reload failed: %s", reload_err)

    async def stop(self):
        if self._browser:
            await self._browser.close()
