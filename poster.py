"""
X (Twitter) poster using Tweepy v4 with OAuth 1.0a (free tier compatible).
Free tier allows write-only access: 1,500 tweets/month.
"""

import logging
import time
from dataclasses import dataclass

import tweepy

logger = logging.getLogger(__name__)


@dataclass
class PostResult:
    success: bool
    tweet_id: str | None = None
    error: str | None = None
    url: str | None = None


class XPoster:
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        access_token: str,
        access_token_secret: str,
    ):
        self._client = tweepy.Client(
            consumer_key=api_key,
            consumer_secret=api_secret,
            access_token=access_token,
            access_token_secret=access_token_secret,
            wait_on_rate_limit=True,
        )
        self._last_post_time: float = 0
        self._min_interval: float = 60.0  # minimum seconds between tweets (avoid spam)
        self._post_count: int = 0

    def set_min_interval(self, seconds: float):
        """Adjust minimum interval between tweets."""
        self._min_interval = max(5.0, seconds)

    def post(self, content: str) -> PostResult:
        """Post a tweet. Enforces minimum interval between posts."""
        now = time.time()
        elapsed = now - self._last_post_time
        if elapsed < self._min_interval:
            wait = self._min_interval - elapsed
            logger.debug("Rate limiting: waiting %.1fs before next post.", wait)
            time.sleep(wait)

        try:
            response = self._client.create_tweet(text=content)
            tweet_id = str(response.data["id"])
            self._last_post_time = time.time()
            self._post_count += 1
            url = f"https://x.com/i/web/status/{tweet_id}"
            logger.info("Tweet posted [#%d]: %s", self._post_count, url)
            return PostResult(success=True, tweet_id=tweet_id, url=url)

        except tweepy.TweepyException as e:
            error_msg = str(e)
            logger.error("Tweet failed: %s", error_msg)

            # Handle duplicate content error (Twitter rejects exact duplicate tweets)
            if "duplicate" in error_msg.lower() or "187" in error_msg:
                logger.warning("Duplicate tweet detected — skipping.")
                return PostResult(success=False, error="duplicate")

            # Handle rate limit
            if "429" in error_msg or "rate limit" in error_msg.lower():
                logger.warning("Rate limit hit — waiting 15 minutes.")
                time.sleep(900)
                return PostResult(success=False, error="rate_limit")

            return PostResult(success=False, error=error_msg)

    @property
    def post_count(self) -> int:
        return self._post_count
