"""
Headline formatter: converts raw news text to punchy, all-caps X posts.
Rules:
  - ALL CAPS
  - Starts with BREAKING!!! for urgent items, else a relevant prefix
  - Max 260 chars (leaves room for newline + source tag)
  - Strips junk like timestamps, source names, URLs from the raw text
"""

import re
from dataclasses import dataclass

# Keywords that signal this is truly breaking/urgent
BREAKING_KEYWORDS = [
    "breaking", "urgent", "alert", "just in", "flash", "developing",
    "breaking news", "just now", "bomb", "attack", "crash", "explosion",
    "emergency", "critical", "war", "missile", "strike", "sanctions",
    "collapse", "ban", "surge", "plunge", "crash", "halted", "suspended",
    "arrested", "killed", "dead", "shot", "fire", "earthquake",
    "rate hike", "rate cut", "fed", "fomc", "cpi", "gdp", "nfp",
    "bankruptcy", "default", "bailout", "seized", "hack", "breach",
    "trump", "biden", "putin", "xi jinping", "israel", "iran", "ukraine",
    "sec", "doj", "fbi", "cia", "nato", "whitehouse",
]

# Prefixes to pick based on topic (checked in order)
TOPIC_PREFIXES = [
    (["war", "missile", "bomb", "attack", "strike", "military", "troops", "killed", "dead"], "WAR UPDATE!!!"),
    (["bitcoin", "btc", "crypto", "ethereum", "eth", "sol", "defi", "nft"], "CRYPTO ALERT!!!"),
    (["fed", "fomc", "rate hike", "rate cut", "interest rate", "powell", "inflation", "cpi", "gdp", "nfp", "jobs"], "MACRO ALERT!!!"),
    (["sec", "doj", "fbi", "lawsuit", "arrested", "indicted", "charges", "fraud"], "LEGAL ALERT!!!"),
    (["hack", "breach", "exploit", "stolen", "drained"], "SECURITY ALERT!!!"),
    (["oil", "opec", "crude", "gas", "energy"], "ENERGY ALERT!!!"),
    (["stocks", "nasdaq", "s&p", "dow", "market", "halted", "circuit breaker"], "MARKET ALERT!!!"),
    (["earthquake", "hurricane", "flood", "disaster", "tsunami"], "DISASTER ALERT!!!"),
    (["trump", "biden", "whitehouse", "president", "congress", "senate", "election"], "POLITICAL BREAKING!!!"),
    (["iran", "israel", "ukraine", "russia", "china", "taiwan", "nato"], "GEO BREAKING!!!"),
]


def _is_breaking(text: str) -> bool:
    lower = text.lower()
    return any(kw in lower for kw in BREAKING_KEYWORDS)


def _pick_prefix(text: str) -> str:
    lower = text.lower()
    for keywords, prefix in TOPIC_PREFIXES:
        if any(kw in lower for kw in keywords):
            return prefix
    return "BREAKING!!!"


def _clean_text(text: str) -> str:
    """Remove timestamps, source handles, URLs and extra whitespace."""
    # Remove URLs
    text = re.sub(r"https?://\S+", "", text)
    # Remove @handles and #tags
    text = re.sub(r"[@#]\w+", "", text)
    # Remove timestamps like "12:34", "12:34 PM", "2m ago", "3h ago"
    text = re.sub(r"\b\d{1,2}:\d{2}(\s?(AM|PM))?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+[smhd]\s+ago\b", "", text, flags=re.IGNORECASE)
    # Remove common source prefixes like "Reuters:" "Bloomberg:" etc.
    text = re.sub(r"^(reuters|bloomberg|cnbc|wsj|ft|ap|axios|politico|the block|coindesk|decrypt)[:\s\-]+", "", text, flags=re.IGNORECASE)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    # Remove trailing punctuation noise
    text = text.rstrip(".,;:")
    return text


@dataclass
class FormattedPost:
    content: str
    is_breaking: bool
    prefix: str


def format_headline(raw_text: str) -> FormattedPost | None:
    """
    Format a raw news text into a punchy X post.
    Returns None if the text is too short or noisy to post.
    """
    cleaned = _clean_text(raw_text)

    if len(cleaned) < 10:
        return None

    breaking = _is_breaking(cleaned)
    prefix = _pick_prefix(cleaned)

    # Build post: PREFIX + newline + ALL CAPS headline
    headline = cleaned.upper()

    # Truncate headline to fit within X's 280 char limit
    max_headline_len = 260 - len(prefix) - 2  # 2 for "\n\n"
    if len(headline) > max_headline_len:
        headline = headline[:max_headline_len - 3] + "..."

    content = f"{prefix}\n\n{headline}"

    return FormattedPost(
        content=content,
        is_breaking=breaking,
        prefix=prefix,
    )
