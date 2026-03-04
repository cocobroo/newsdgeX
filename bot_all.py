"""
X Breaking News Bot — All-in-one file for Windows.
Scrapes glint.trade/terminal and posts breaking news to X automatically.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Set

# ── Auto-install missing packages ─────────────────────────────────────────────
def install(pkg):
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", pkg])

try:
    import tweepy
except ImportError:
    print("Installing tweepy..."); install("tweepy"); import tweepy

try:
    from playwright.async_api import async_playwright
except ImportError:
    print("Installing playwright..."); install("playwright")
    import subprocess; subprocess.call(["playwright", "install", "chromium"])
    from playwright.async_api import async_playwright

try:
    import aiosqlite
except ImportError:
    print("Installing aiosqlite..."); install("aiosqlite"); import aiosqlite

try:
    from dotenv import load_dotenv
except ImportError:
    print("Installing python-dotenv..."); install("python-dotenv"); from dotenv import load_dotenv

# ── Config ────────────────────────────────────────────────────────────────────
load_dotenv()

X_API_KEY            = os.getenv("X_API_KEY", "")
X_API_SECRET         = os.getenv("X_API_SECRET", "")
X_ACCESS_TOKEN       = os.getenv("X_ACCESS_TOKEN", "")
X_ACCESS_TOKEN_SECRET= os.getenv("X_ACCESS_TOKEN_SECRET", "")
POLL_INTERVAL        = float(os.getenv("POLL_INTERVAL", "2"))
MIN_TWEET_INTERVAL   = float(os.getenv("MIN_TWEET_INTERVAL", "60"))
REQUIRE_BREAKING     = os.getenv("REQUIRE_BREAKING", "false").lower() == "true"
HEADLESS             = os.getenv("HEADLESS", "false").lower() == "true"

GLINT_URL     = "https://glint.trade/terminal"
COOKIES_FILE  = Path("glint_cookies.json")
DB_PATH       = Path("posted.db")

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("bot")

# ── Formatter ─────────────────────────────────────────────────────────────────
BREAKING_KEYWORDS = [
    "breaking","urgent","alert","just in","flash","developing","bomb",
    "attack","crash","explosion","emergency","critical","war","missile",
    "strike","sanctions","collapse","ban","surge","plunge","halted",
    "suspended","arrested","killed","dead","shot","fire","earthquake",
    "rate hike","rate cut","fed","fomc","cpi","gdp","nfp","bankruptcy",
    "default","bailout","seized","hack","breach","trump","biden","putin",
    "xi jinping","israel","iran","ukraine","sec","doj","fbi","nato",
]

TOPIC_PREFIXES = [
    (["war","missile","bomb","attack","strike","military","killed","dead"], "WAR UPDATE!!!"),
    (["bitcoin","btc","crypto","ethereum","eth","sol","defi"], "CRYPTO ALERT!!!"),
    (["fed","fomc","rate hike","rate cut","powell","inflation","cpi","gdp","nfp"], "MACRO ALERT!!!"),
    (["sec","doj","fbi","lawsuit","arrested","indicted","fraud"], "LEGAL ALERT!!!"),
    (["hack","breach","exploit","stolen","drained"], "SECURITY ALERT!!!"),
    (["oil","opec","crude","gas","energy"], "ENERGY ALERT!!!"),
    (["stocks","nasdaq","s&p","dow","halted","circuit breaker"], "MARKET ALERT!!!"),
    (["earthquake","hurricane","flood","disaster","tsunami"], "DISASTER ALERT!!!"),
    (["trump","biden","whitehouse","president","congress","senate"], "POLITICAL BREAKING!!!"),
    (["iran","israel","ukraine","russia","china","taiwan","nato"], "GEO BREAKING!!!"),
]

def _fingerprint(text):
    return hashlib.md5(text.strip().lower()[:120].encode()).hexdigest()[:16]

def _clean(text):
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[@#]\w+", "", text)
    text = re.sub(r"\b\d{1,2}:\d{2}(\s?(AM|PM))?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+[smhd]\s+ago\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(reuters|bloomberg|cnbc|wsj|ft|ap|axios|coindesk)[:\s\-]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".,;:")
    return text

def format_post(raw_text):
    cleaned = _clean(raw_text)
    if len(cleaned) < 10:
        return None
    lower = cleaned.lower()
    is_breaking = any(kw in lower for kw in BREAKING_KEYWORDS)
    prefix = "BREAKING!!!"
    for keywords, p in TOPIC_PREFIXES:
        if any(kw in lower for kw in keywords):
            prefix = p
            break
    headline = cleaned.upper()
    max_len = 260 - len(prefix) - 2
    if len(headline) > max_len:
        headline = headline[:max_len-3] + "..."
    return prefix + "\n\n" + headline, is_breaking

# ── Database ──────────────────────────────────────────────────────────────────
async def db_connect():
    db = await aiosqlite.connect(DB_PATH)
    await db.execute("""CREATE TABLE IF NOT EXISTS posted (
        id TEXT PRIMARY KEY, content TEXT, url TEXT,
        posted_at TEXT DEFAULT (datetime('now')))""")
    await db.commit()
    return db

async def was_posted(db, fp):
    cur = await db.execute("SELECT 1 FROM posted WHERE id=?", (fp,))
    return await cur.fetchone() is not None

async def mark_posted(db, fp, content, url=None):
    await db.execute("INSERT OR IGNORE INTO posted(id,content,url) VALUES(?,?,?)", (fp, content, url))
    await db.commit()

# ── Scraper ───────────────────────────────────────────────────────────────────
MIN_LEN, MAX_LEN = 15, 500
NEWS_SELECTORS = ["[class*='news']","[class*='feed']","[class*='headline']",
                  "[class*='alert']","[class*='item']","[class*='message']","li","article","div"]

async def detect_selector(page):
    for sel in NEWS_SELECTORS:
        try:
            els = await page.query_selector_all(sel)
            hits = 0
            for el in els[:30]:
                t = (await el.inner_text()).strip()
                if MIN_LEN < len(t) < MAX_LEN:
                    hits += 1
            if hits >= 3:
                return sel
        except Exception:
            continue
    return "div"

async def scrape_items(page, selector, seen):
    items = []
    try:
        els = await page.query_selector_all(selector)
        for el in els:
            try:
                text = (await el.inner_text()).strip()
                if not (MIN_LEN < len(text) < MAX_LEN):
                    continue
                fp = _fingerprint(text)
                if fp not in seen:
                    items.append((text, fp))
            except Exception:
                continue
    except Exception:
        pass
    return items

# ── Poster ────────────────────────────────────────────────────────────────────
class XPoster:
    def __init__(self):
        self.client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
            wait_on_rate_limit=True,
        )
        self._last = 0
        self._count = 0

    def post(self, content):
        elapsed = time.time() - self._last
        if elapsed < MIN_TWEET_INTERVAL:
            time.sleep(MIN_TWEET_INTERVAL - elapsed)
        try:
            r = self.client.create_tweet(text=content)
            tid = str(r.data["id"])
            self._last = time.time()
            self._count += 1
            url = f"https://x.com/i/web/status/{tid}"
            logger.info("POSTED [#%d]: %s", self._count, url)
            return True, url
        except tweepy.TweepyException as e:
            err = str(e)
            if "duplicate" in err.lower() or "187" in err:
                return False, "duplicate"
            if "429" in err:
                logger.warning("Rate limit — waiting 15 min")
                time.sleep(900)
            logger.error("Post failed: %s", err)
            return False, err

# ── Main ──────────────────────────────────────────────────────────────────────
async def run():
    if not all([X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET]):
        logger.error("Faltan credenciales de X. Crea un archivo .env con tus claves.")
        sys.exit(1)

    db = await db_connect()
    poster = XPoster()
    seen: Set[str] = set()

    logger.info("=" * 55)
    logger.info("  X Breaking News Bot — Iniciando")
    logger.info("  Intervalo minimo entre tweets: %.0fs", MIN_TWEET_INTERVAL)
    logger.info("=" * 55)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=HEADLESS,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        )
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            viewport={"width": 1920, "height": 1080},
        )

        # Load saved cookies
        if COOKIES_FILE.exists():
            cookies = json.loads(COOKIES_FILE.read_text())
            if cookies:
                await ctx.add_cookies(cookies)
                logger.info("Sesion de glint.trade cargada.")

        page = await ctx.new_page()
        await page.goto(GLINT_URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)

        # Check if login needed
        url = page.url.lower()
        if any(x in url for x in ["login", "signin", "auth"]):
            logger.warning("=" * 55)
            logger.warning("  ACCION REQUERIDA: Inicia sesion en glint.trade")
            logger.warning("  El bot continuara automaticamente.")
            logger.warning("=" * 55)
            await page.wait_for_url(
                lambda u: not any(x in u.lower() for x in ["login","signin","auth"]),
                timeout=300000
            )
            cookies = await ctx.cookies()
            COOKIES_FILE.write_text(json.dumps(cookies, indent=2))
            logger.info("Login guardado. Nunca mas necesitaras hacerlo.")
            await page.goto(GLINT_URL, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

        # Detect news selector
        selector = await detect_selector(page)
        logger.info("Selector de noticias: %s", selector)

        # Seed existing items (don't repost old news)
        initial = await scrape_items(page, selector, seen)
        for _, fp in initial:
            seen.add(fp)
        logger.info("Ignorando %d noticias ya visibles. Esperando noticias NUEVAS...", len(initial))

        # Inject MutationObserver for real-time detection
        await page.evaluate("""
            window.__newTexts = [];
            new MutationObserver(ms => {
                for (const m of ms)
                    for (const n of m.addedNodes)
                        if (n.nodeType===1) window.__newTexts.push(n.innerText||'');
            }).observe(document.body, {childList:true, subtree:true});
        """)

        logger.info("Monitoreando en tiempo real... (Ctrl+C para detener)")

        while True:
            try:
                # Fast path: mutation observer
                new_texts = await page.evaluate("window.__newTexts.splice(0)")
                for raw in new_texts:
                    text = raw.strip()
                    if not (MIN_LEN < len(text) < MAX_LEN):
                        continue
                    fp = _fingerprint(text)
                    if fp in seen or await was_posted(db, fp):
                        continue
                    seen.add(fp)
                    result = format_post(text)
                    if not result:
                        continue
                    content, is_breaking = result
                    if REQUIRE_BREAKING and not is_breaking:
                        continue
                    logger.info("NUEVA NOTICIA: %s", text[:80])
                    ok, url_or_err = poster.post(content)
                    if ok:
                        await mark_posted(db, fp, content, url_or_err)

                # Slow path: full scan
                items = await scrape_items(page, selector, seen)
                for text, fp in items:
                    if await was_posted(db, fp):
                        seen.add(fp)
                        continue
                    seen.add(fp)
                    result = format_post(text)
                    if not result:
                        continue
                    content, is_breaking = result
                    if REQUIRE_BREAKING and not is_breaking:
                        continue
                    logger.info("NUEVA NOTICIA: %s", text[:80])
                    ok, url_or_err = poster.post(content)
                    if ok:
                        await mark_posted(db, fp, content, url_or_err)

                await asyncio.sleep(POLL_INTERVAL)

            except KeyboardInterrupt:
                break
            except Exception as e:
                logger.error("Error: %s — recargando en 10s...", e)
                await asyncio.sleep(10)
                try:
                    await page.reload(wait_until="domcontentloaded", timeout=30000)
                    await asyncio.sleep(3)
                    await page.evaluate("""
                        window.__newTexts = [];
                        new MutationObserver(ms => {
                            for (const m of ms)
                                for (const n of m.addedNodes)
                                    if (n.nodeType===1) window.__newTexts.push(n.innerText||'');
                        }).observe(document.body, {childList:true, subtree:true});
                    """)
                except Exception:
                    pass

        await db.close()
        await browser.close()
        logger.info("Bot detenido. Tweets posteados esta sesion: %d", poster._count)

if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nBot detenido.")
