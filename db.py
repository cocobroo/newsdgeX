"""
SQLite database for tracking posted items and deduplication across restarts.
"""

import asyncio
import logging
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

DB_PATH = Path("posted.db")


class Database:
    def __init__(self):
        self._db: aiosqlite.Connection | None = None

    async def connect(self):
        self._db = await aiosqlite.connect(DB_PATH)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS posted (
                id TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                tweet_url TEXT,
                posted_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await self._db.execute("""
            CREATE TABLE IF NOT EXISTS seen (
                fingerprint TEXT PRIMARY KEY,
                first_seen TEXT NOT NULL DEFAULT (datetime('now'))
            )
        """)
        await self._db.commit()
        logger.info("Database ready: %s", DB_PATH)

    async def was_posted(self, fingerprint: str) -> bool:
        cursor = await self._db.execute(
            "SELECT 1 FROM posted WHERE id = ?", (fingerprint,)
        )
        return await cursor.fetchone() is not None

    async def mark_posted(self, fingerprint: str, content: str, tweet_url: str | None = None):
        await self._db.execute(
            "INSERT OR IGNORE INTO posted (id, content, tweet_url) VALUES (?, ?, ?)",
            (fingerprint, content, tweet_url),
        )
        await self._db.commit()

    async def was_seen(self, fingerprint: str) -> bool:
        cursor = await self._db.execute(
            "SELECT 1 FROM seen WHERE fingerprint = ?", (fingerprint,)
        )
        return await cursor.fetchone() is not None

    async def mark_seen(self, fingerprint: str):
        await self._db.execute(
            "INSERT OR IGNORE INTO seen (fingerprint) VALUES (?)", (fingerprint,)
        )
        await self._db.commit()

    async def get_stats(self) -> dict:
        cursor = await self._db.execute("SELECT COUNT(*) FROM posted")
        row = await cursor.fetchone()
        total = row[0] if row else 0
        cursor = await self._db.execute(
            "SELECT COUNT(*) FROM posted WHERE posted_at >= datetime('now', '-24 hours')"
        )
        row = await cursor.fetchone()
        today = row[0] if row else 0
        return {"total_posted": total, "posted_last_24h": today}

    async def close(self):
        if self._db:
            await self._db.close()
