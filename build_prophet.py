#!/usr/bin/env python3
"""
build_prophet.py — The Daily Chronicle

Fetches live, paywall-free news from public RSS feeds and renders a
self-contained vintage broadsheet at ./index.html.

Usage:
    python build_prophet.py

Video sourcing, in order:
    1. Native video enclosure in the feed (none of the four feeds carry one).
    2. Pexels stock video, if PEXELS_API_KEY is set.
    3. Wikimedia Commons archive film matched to the story's topic.
Archive clips are always labelled "illustrative" in the page, because they are
never footage of the specific event being reported.
"""

from __future__ import annotations

import html
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import feedparser
import requests

USER_AGENT = "DailyChronicleBot/1.0"
TIMEOUT = 15
MAX_PER_FEED = 6
SUMMARY_LIMIT = 260
MAX_VIDEOS = 6
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia requires a descriptive UA with a contact point.
COMMONS_UA = (
    "DailyChronicleBot/1.0 (https://github.com/magnesiumk-gif/Daily-Planet; "
    "chronicle-bot@example.org) python-requests"
)
OUTPUT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")

# Only report stories from this window, so a newspaper printed every four hours
# actually changes between editions instead of repeating stale headlines.
MAX_AGE_HOURS = float(os.environ.get("DAILY_CHRONICLE_MAX_AGE_HOURS", "14"))

# Moving pictures are parked for now. Set DAILY_CHRONICLE_VIDEO=1 to re-enable
# native enclosures, Pexels stock and Commons archive film.
INCLUDE_VIDEO = os.environ.get("DAILY_CHRONICLE_VIDEO", "0").strip().lower() in (
    "1", "true", "yes", "on"
)

# A plain browser UA is needed for article pages that reject bot strings.
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Every desk the paper draws from, tagged with the section it files under.
# (section key, source name, feed url, how many stories to take)
DESKS: list[tuple[str, str, str, int]] = [
    # --- World -------------------------------------------------------------
    ("world", "BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml", 3),
    ("world", "France 24", "https://www.france24.com/en/rss", 3),
    ("world", "Sky News", "https://feeds.skynews.com/feeds/rss/world.xml", 2),
    ("world", "The Independent", "https://www.independent.co.uk/news/world/rss", 3),
    ("world", "NBC News", "https://feeds.nbcnews.com/nbcnews/public/news", 3),
    ("world", "NPR", "https://feeds.npr.org/1004/rss.xml", 3),
    ("world", "Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", 3),
    # --- Politics ----------------------------------------------------------
    ("politics", "ABC News", "https://abcnews.go.com/abcnews/politicsheadlines", 4),
    ("politics", "BBC News", "https://feeds.bbci.co.uk/news/politics/rss.xml", 4),
    ("politics", "NBC News", "https://feeds.nbcnews.com/nbcnews/public/politics", 4),
    ("politics", "ProPublica", "https://www.propublica.org/feeds/propublica/main", 3),
    ("politics", "The Independent", "https://www.independent.co.uk/news/world/americas/us-politics/rss", 3),
    # --- Business ----------------------------------------------------------
    ("business", "ABC News", "https://abcnews.go.com/abcnews/moneyheadlines", 4),
    ("business", "New York Post", "https://nypost.com/business/feed/", 4),
    ("business", "BBC News", "https://feeds.bbci.co.uk/news/business/rss.xml", 3),
    ("business", "CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html", 3),
    ("business", "NBC News", "https://feeds.nbcnews.com/nbcnews/public/business", 3),
    # --- Technology --------------------------------------------------------
    ("technology", "ABC News", "https://abcnews.go.com/abcnews/technologyheadlines", 4),
    ("technology", "BBC News", "https://feeds.bbci.co.uk/news/technology/rss.xml", 3),
    ("technology", "The Guardian", "https://www.theguardian.com/uk/technology/rss", 3),
    ("technology", "NBC News", "https://feeds.nbcnews.com/nbcnews/public/tech", 3),
    # --- Science -----------------------------------------------------------
    ("science", "BBC News", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", 5),
    ("science", "The Guardian", "https://www.theguardian.com/science/rss", 3),
    ("science", "France 24", "https://www.france24.com/en/tag/science/rss", 2),
    # --- Health ------------------------------------------------------------
    ("health", "BBC News", "https://feeds.bbci.co.uk/news/health/rss.xml", 4),
    ("health", "The Guardian", "https://www.theguardian.com/society/health/rss", 3),
    ("health", "NPR", "https://feeds.npr.org/1128/rss.xml", 3),
    # --- Culture -----------------------------------------------------------
    ("culture", "The Independent", "https://www.independent.co.uk/arts-entertainment/rss", 5),
    ("culture", "BBC News", "https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml", 4),
    ("culture", "Sky News", "https://feeds.skynews.com/feeds/rss/entertainment.xml", 3),
    ("culture", "The Guardian", "https://www.theguardian.com/uk/culture/rss", 3),
    # --- Sports ------------------------------------------------------------
    ("sports", "ABC News", "https://abcnews.go.com/abcnews/sportsheadlines", 5),
    ("sports", "BBC News", "https://feeds.bbci.co.uk/sport/rss.xml", 4),
    ("sports", "New York Post", "https://nypost.com/sports/feed/", 4),
    ("sports", "Sky News", "https://feeds.skynews.com/feeds/rss/sports.xml", 3),
    ("sports", "The Guardian", "https://www.theguardian.com/uk/sport/rss", 3),
]

# Every desk above is free to read end to end. Carried: ABC News, BBC News,
# NBC News, Sky News, France 24, NPR, ProPublica, Al Jazeera, New York Post,
# The Independent and The Guardian.
#
# Deliberately excluded:
#   The New York Times - almost everything sits behind a subscription wall.
#   AP News            - RSS returns 403.
#   Reuters            - feeds.reuters.com is retired (connection fails).
#   CBS, CNBC, Al Jazeera world, DW, Moscow Times - live feeds, no usable images.
#   USA Today          - HTTP 402.

# Kept as an alias so code that iterates sources keeps working.
FEEDS = DESKS

# Rejected feeds, with the evidence, so they are not re-added blindly:
#   CNN            — feed frozen at April 2023 (last feed update Aug 2024)
#   AP News        — Google News returns one identical placeholder image per story
#   Sky News       — only 5 entries, 4 inside the freshness window
#   Al Jazeera, CBS, DW, Euronews, Washington Post — ship no images
#   USA Today      — HTTP 402
#   NYT Sports     — empty feed (0 entries)
#   NPR Science    — nothing fresh, 1 of 6 entries carries a picture

VIDEO_EXTS = (".mp4", ".webm", ".m4v", ".mov", ".ogv")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")

# Headline keyword -> Wikimedia Commons search topic.
# Only topics that reliably return well-labelled, landscape archive footage.
TOPIC_MAP = [
    (("wildfire", "blaze", "bushfire", "firefighter"), "wildfire"),
    (("hurricane", "typhoon", "cyclone", "storm", "el nino", "elnino"), "hurricane satellite"),
    (("flood", "monsoon", "rainfall"), "flood"),
    (("earthquake", "volcano", "eruption"), "earthquake"),
    (("climate", "warming", "emissions", "carbon"), "climate"),
    (("nasa", "rocket", "spacecraft", "orbit", "moon", "mars", "satellite"), "nasa launch"),
    (("semiconductor", "chip", "nvidia", "microchip", "gpu"), "semiconductor microchip"),
    (("robot", "robots", "artificial intelligence", " ai ", "algorithm", "algorithms"), "robot"),
    (("protest", "demonstration", "rally", "march"), "protest crowd"),
    (("court", "trial", "judge", "verdict", "justice", "supreme court"), "courthouse justice"),
    (("senate", "congress", "parliament", "hearing", "lawmakers"), "parliament building"),
    (("election", "elections", "vote", "voter", "voters", "voting", "ballot", "ballots", "poll", "polls"), "voting ballot"),
    (("refugee", "migrant", "border", "asylum"), "refugees"),
    (("war", "conflict", "military", "troops", "airstrike"), "soldiers military"),
    (("hospital", "doctor", "virus", "outbreak", "vaccine", "health"), "hospital laboratory"),
    (("bank", "inflation", "economy", "market", "tariff", "trade"), "stock exchange"),
    (("oil", "pipeline", "power plant", "turbine", "solar", "nuclear"), "power plant turbines"),
    (("ocean", "sea", "coast", "coral"), "ocean waves"),
    (("train", "railway", "airport", "traffic", "highway"), "train station"),
    (("school", "student", "university", "teacher"), "school classroom"),
    (("farm", "crop", "harvest", "drought", "agriculture"), "farm harvest"),
    (("city", "urban", "skyline", "capital"), "city skyline"),
]

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for",
    "with", "at", "by", "from", "as", "is", "are", "was", "were", "be",
    "been", "being", "that", "this", "these", "those", "it", "its", "his",
    "her", "their", "our", "your", "my", "we", "you", "they", "he", "she",
    "i", "not", "no", "yes", "says", "said", "after", "before", "over",
    "under", "into", "about", "up", "down", "out", "new", "how", "why",
    "what", "who", "when", "where", "will", "would", "can", "could",
    "may", "might", "has", "have", "had", "do", "does", "did", "than",
    "then", "there", "here", "more", "most", "much", "many", "some",
    "says", "tells", "asks", "urges", "warns", "amid", "against",
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def esc(value: str) -> str:
    """HTML-escape text and attribute values."""
    return html.escape(value or "", quote=True)


def strip_html(raw: str) -> str:
    """Remove tags/entities and collapse whitespace from an RSS summary."""
    if not raw:
        return ""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def clean_summary(text: str) -> str:
    """Drop publisher navigation boilerplate that leaks into RSS summaries.

    The Guardian ships lines like "All the latest football news going into the
    weekend | Fixtures | Tables | Mail Alex", which reads as nonsense next to a
    headline.
    """
    if not text:
        return ""
    # Cut everything from a pipe-separated link farm onward.
    if text.count("|") >= 2:
        head = text.split("|")[0].strip()
        if len(head) >= 40:
            text = head
    # Boilerplate that can appear anywhere, not just at the start.
    for phrase in (
        "All the latest football news",
        "All the latest news",
        "Sign up for our newsletter",
        "Subscribe to our newsletter",
        "Follow us on Twitter",
        "Read more:",
        "This article was amended",
        "Fixtures | Tables",
    ):
        idx = text.lower().find(phrase.lower())
        if idx > 0:
            text = text[:idx].rstrip(" \u2014-:|\u00b7,")
        elif idx == 0:
            rest = text[len(phrase):].lstrip(" \u2014-:|\u00b7")
            text = rest if len(rest) >= 40 else ""
    # Trailing pipe fragments left behind ("... into the weekend | Fixtures").
    if " | " in text and len(text.split(" | ")[0]) >= 40:
        text = text.split(" | ")[0]
    text = re.sub(r"\s+", " ", text).strip()
    return text


def truncate(text: str, limit: int = SUMMARY_LIMIT) -> str:
    """Truncate at a word boundary, adding an ellipsis when cut."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    cut = cut.rstrip(" ,;:-–—")
    # Do not leave a dangling quote or an opening fragment like "NBC News'.
    if cut.count("'") % 2 == 1:
        cut = cut[: cut.rfind("'")].rstrip(" ,;:-–—")
    return cut + "\u2026"


def url_path(url: str) -> str:
    try:
        return urlparse(url).path.lower()
    except Exception:
        return ""


def is_video(url: str, mime: str = "") -> bool:
    if mime and mime.lower().startswith("video/"):
        return True
    return url_path(url).endswith(VIDEO_EXTS)


def is_image(url: str, mime: str = "") -> bool:
    if mime and mime.lower().startswith("image/"):
        return True
    return url_path(url).endswith(IMAGE_EXTS)


def is_junk(url: str) -> bool:
    """Reject tracking pixels, placeholders and non-content assets."""
    low = (url or "").lower()
    if not low or low.startswith("undefined") or low.startswith("data:"):
        return True
    if any(bad in low for bad in ("rss-pixel", "/tracking/", "tracking/", ".svg")):
        return True
    # Broadcaster fallback art, served when a story has no picture of its own.
    # These are indistinguishable generic graphics, so they are worse than none.
    return any(
        bad in low
        for bad in (
            "abc_news_default",
            "default_2000",
            "placeholder",
            "no-image",
            "no_image",
            "fallback-image",
            "generic-image",
            "news-generic",
        )
    )


def image_score(url: str) -> int:
    """Rough width estimate so the largest available image wins."""
    match = re.search(r"[?&]width=(\d+)", url)
    if match:
        return int(match.group(1))
    match = re.search(r"/standard/(\d+)/", url)
    if match:
        return int(match.group(1))
    match = re.search(r"/(\d{3,4})x(\d{3,4})/", url)
    if match:
        return int(match.group(1))
    return 0


def upgrade_image(url: str) -> str:
    """Ask the CDN for a print-sized rendition instead of a thumbnail.

    Only unsigned CDNs are rewritten. The Guardian's `i.guim.co.uk` URLs carry
    an `s=` signature that covers the width parameter, so rewriting it returns
    401; for those we keep the URL exactly as the feed published it.
    """
    out = url
    if "guim.co.uk" in out:
        return out
    if "ichef.bbci.co.uk" in out:
        return re.sub(r"(/ace/standard/)\d+/", r"\g<1>976/", out)
    if "s.abcnews.com" in out:
        # 384px 4x3 thumbs upscale to 1200px 4x3 on the same path.
        return re.sub(r"_(\d+)x(\d+)_(\d+)\.jpg", r"_\g<1>x\g<2>_1200.jpg", out)
    return out


def fetch_og_image(link: str) -> str:
    """Read og:image off the article page when the feed ships no picture.

    Best-effort and silent on failure: some publishers reject non-browser
    clients, and a missing image is never fatal.
    """
    if not link or not link.startswith("http"):
        return ""
    try:
        resp = requests.get(
            link, timeout=8, headers={"User-Agent": BROWSER_UA}, allow_redirects=True
        )
        if resp.status_code != 200:
            return ""
        if "html" not in resp.headers.get("content-type", "").lower():
            return ""
        patterns = (
            r'<meta[^>]+property=["\']og:image:secure_url["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
        )
        for pattern in patterns:
            match = re.search(pattern, resp.text, re.I)
            if match:
                url = html.unescape(match.group(1)).strip()
                if url.startswith("http") and not is_junk(url):
                    return url
    except Exception:
        return ""
    return ""


def links_from_html(markup: str) -> list[tuple[str, str]]:
    """Pull <img>, <video> and <source> URLs out of an RSS content blob."""
    found: list[tuple[str, str]] = []
    if not markup:
        return found
    for match in re.finditer(r"<(img|video|source)\b[^>]*>", markup, re.I):
        tag_name = match.group(1).lower()
        tag = match.group(0)
        src = re.search(r"""\bsrc\s*=\s*["']([^"']+)["']""", tag, re.I)
        if not src:
            continue
        url = html.unescape(src.group(1))
        mime = ""
        mtype = re.search(r"""\btype\s*=\s*["']([^"']+)["']""", tag, re.I)
        if mtype:
            mime = mtype.group(1)
        if not mime:
            # CDN URLs often have no extension (NPR's format/webp/ paths).
            # The element name is reliable evidence of the media kind.
            mime = "image/*" if tag_name == "img" else "video/*"
        found.append((url, mime))
    return found


def collect_media_links(entry) -> list[tuple[str, str]]:
    """Return (url, mime) pairs from every place feeds stash media."""
    found: list[tuple[str, str]] = []

    for enc in entry.get("enclosures", []) or []:
        url = enc.get("href") or enc.get("url") or ""
        mime = enc.get("type") or ""
        if url:
            found.append((url, mime))

    for media in entry.get("media_content", []) or []:
        url = media.get("url") or ""
        mime = media.get("type") or ""
        if url:
            found.append((url, mime))

    for thumb in entry.get("media_thumbnail", []) or []:
        url = thumb.get("url") or ""
        if url:
            found.append((url, "image/jpeg"))

    # Many feeds (notably NPR) only ship media inside the content HTML.
    for block in entry.get("content", []) or []:
        found.extend(links_from_html(block.get("value", "")))
    found.extend(links_from_html(entry.get("summary", "") or ""))

    return [(u, m) for u, m in found if not is_junk(u)]


def pick_media(media: list[tuple[str, str]]) -> tuple[str, str]:
    """Choose the best video and the largest image from a media list."""
    video = ""
    images: list[str] = []

    for url, mime in media:
        if not video and is_video(url, mime):
            video = url
            continue
        if is_image(url, mime):
            images.append(url)

    if not images:
        return video, ""

    best = max(images, key=image_score)
    return video, upgrade_image(best)


def is_hi_res(url: str, min_width: int = 600) -> bool:
    """Is this picture large enough to print, or just a thumbnail?"""
    return image_score(url) >= min_width


def keywords(headline: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", headline)
    return [w.lower() for w in words if w.lower() not in STOPWORDS and len(w) > 3]


# Section assignment for the desk tabs. Each entry is (key, label, needles).
# Order matters: the first section matching a headline wins, so the specific
# desks are listed before the broad ones.
SECTIONS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "technology",
        "Technology",
        (
            "ai", "artificial intelligence", "nvidia", "chip", "chips",
            "semiconductor", "tech", "google", "microsoft", "apple", "meta",
            "openai", "robot", "software", "cyber", "hack", "data center",
            "algorithm", "silicon", "gpu", "startup", "spacex", "satellite",
            "tesla", "smartphone", "app",
        ),
    ),
    (
        "business",
        "Business",
        (
            "market", "markets", "stock", "stocks", "economy", "economic",
            "inflation", "bank", "banks", "trade", "tariff", "tariffs",
            "investor", "investors", "investing", "earnings", "revenue",
            "price", "prices", "jobs", "unemployment", "retail", "billion",
            "million", "merger", "currency", "dollar", "buffett", "wall street",
        ),
    ),
    (
        "health",
        "Health",
        (
            "health", "hospital", "doctor", "doctors", "disease", "virus",
            "covid", "vaccine", "cancer", "medical", "medicine", "drug",
            "drugs", "outbreak", "patients", "fda", "nurse", "opioid",
            "obesity", "autism", "pandemic",
        ),
    ),
    (
        "science",
        "Science",
        (
            "science", "scientist", "scientists", "research", "study", "climate",
            "nasa", "space", "asteroid", "planet", "ocean", "species", "fossil",
            "physics", "biology", "discovery", "wildlife", "volcano", "earthquake",
            "weather", "hurricane", "wildfire", "emissions", "carbon", "el nino",
        ),
    ),
    (
        "sports",
        "Sports",
        (
            "sport", "sports", "football", "soccer", "basketball", "baseball",
            "nfl", "nba", "olympic", "olympics", "tennis", "golf", "cricket",
            "coach", "league", "tournament", "athlete", "championship", "match",
        ),
    ),
    (
        "culture",
        "Culture",
        (
            "film", "movie", "movies", "music", "album", "artist", "art", "books",
            "book", "novel", "author", "theatre", "theater", "museum", "fashion",
            "celebrity", "actor", "actress", "netflix", "grammy", "oscar", "royal",
            "duchess", "duke", "cookies", "recipe", "coachella", "blackpink",
        ),
    ),
    (
        "politics",
        "Politics",
        (
            "trump", "biden", "senate", "congress", "parliament", "election",
            "elections", "vote", "voters", "voter", "ballot", "democrat",
            "democrats", "republican", "republicans", "lawmaker", "lawmakers",
            "white house", "government", "minister", "president", "policy",
            "legislation", "supreme court", "testimony", "hearing", "campaign",
            "political", "subpoena", "governor",
        ),
    ),
]

DEFAULT_SECTION = ("world", "World")

# Desk names are per-feed; readers should see the outlet, not the feed.
BRAND_NAMES = {
    "BBC Sport": "BBC News",
    "BBC Science": "BBC News",
    "BBC Health": "BBC News",
    "BBC Politics": "BBC News",
    "BBC Business": "BBC News",
    "BBC Technology": "BBC News",
    "BBC Entertainment": "BBC News",
    "Sky Sports": "Sky News",
    "NBC Politics": "NBC News",
    "NBC Business": "NBC News",
    "NBC Tech": "NBC News",
    "NPR Health": "NPR",
}


def brand(feed_name: str) -> str:
    """Collapse section feeds onto the outlet that publishes them."""
    return BRAND_NAMES.get(feed_name, feed_name)


# Section key -> display label, used when a desk is pinned to a section.
SECTION_LABELS = {key: label for key, label, _ in SECTIONS}
SECTION_LABELS["world"] = "World"


def classify(title: str) -> tuple[str, str]:
    """Assign a story to a desk section using whole-word headline matching."""
    low = title.lower()
    for key, label, needles in SECTIONS:
        for needle in needles:
            pattern = r"(?<![a-z])" + re.escape(needle) + r"(?![a-z])"
            if re.search(pattern, low):
                return key, label
    return DEFAULT_SECTION


def topic_for(headline: str) -> str:
    """Map a headline to a Commons topic, or '' when nothing fits confidently.

    Whole-word matching only. Substring matching turned "Warren" into "war" and
    attached a soldiers clip to a retirement story.
    """
    low = headline.lower()
    best = ""
    best_pos = len(low) + 1
    for needles, topic in TOPIC_MAP:
        for needle in needles:
            key = needle.strip()
            if not key:
                continue
            for match in re.finditer(rf"(?<![a-z]){re.escape(key)}(?![a-z])", low):
                if match.start() < best_pos:
                    best, best_pos = topic, match.start()
                break
    return best


# --------------------------------------------------------------------------
# Wikimedia Commons archive film
# --------------------------------------------------------------------------

def _commons_get(params: dict, attempts: int = 3) -> dict | None:
    """Query the Commons API, tolerating rate limits and non-JSON replies."""
    for attempt in range(attempts):
        try:
            resp = requests.get(
                COMMONS_API,
                params={"action": "query", "format": "json", **params},
                headers={"User-Agent": COMMONS_UA, "Accept": "application/json"},
                timeout=20,
            )
            if resp.status_code == 429:
                time.sleep(2.0 * (attempt + 1) + random.uniform(0, 0.6))
                continue
            if resp.status_code != 200:
                time.sleep(1.0 + random.uniform(0, 0.4))
                continue
            if "json" not in resp.headers.get("content-type", ""):
                # Wikimedia occasionally returns an HTML error page.
                time.sleep(1.2 + random.uniform(0, 0.6))
                continue
            payload = resp.json()
            if "error" in payload:
                return None
            return payload
        except (requests.RequestException, json.JSONDecodeError, ValueError):
            time.sleep(1.0 + random.uniform(0, 0.4))
    return None


def _usable(duration, width, height, size_bytes) -> bool:
    """Clip quality gate: short, landscape, and small enough to stream."""
    if not duration or not width or not height:
        return False
    if not (3.0 <= float(duration) <= 45.0):
        return False
    if width <= height:          # landscape only
        return False
    if width < 320:
        return False
    if size_bytes and size_bytes > 40 * 1024 * 1024:
        return False
    return True


def search_archive_video(topic: str, seen: set[str]) -> dict | None:
    """Find one landscape archive clip for a topic. Returns None if none fit."""
    payload = _commons_get(
        {
            "generator": "search",
            "gsrsearch": f"filetype:video {topic}",
            "gsrnamespace": "6",
            "gsrlimit": "12",
            "prop": "videoinfo",
            "viprop": "url|mime|size|dimensions|duration|derivatives",
        }
    )
    if not payload:
        return None

    pages = ((payload.get("query") or {}).get("pages") or {})
    candidates = []
    for page in pages.values():
        info = (page.get("videoinfo") or [{}])[0]
        title = page.get("title", "")
        if not info.get("url") or title in seen:
            continue
        if not _usable(
            info.get("duration"),
            info.get("width"),
            info.get("height"),
            info.get("size"),
        ):
            continue

        # Prefer the 480p VP9 transcode: a few MB instead of hundreds.
        src = ""
        for key in ("480p.vp9.webm", "360p.vp9.webm", "240p.vp9.webm"):
            for deriv in info.get("derivatives") or []:
                if deriv.get("transcodekey") == key and deriv.get("src"):
                    src = deriv["src"]
                    break
            if src:
                break
        if not src:
            continue

        candidates.append(
            {
                "src": src,
                "title": title.replace("File:", ""),
                "page": info.get("descriptionurl", ""),
                "duration": round(float(info.get("duration") or 0), 1),
                "width": info.get("width"),
            }
        )

    if not candidates:
        return None

    # Shortest clips loop most convincingly in a newspaper column.
    candidates.sort(key=lambda c: (abs(c["duration"] - 12), -c["width"]))
    return candidates[0]


def pexels_video(headline: str, api_key: str) -> str:
    """Pexels stock video. Returns a direct .mp4 URL or ''."""
    kws = keywords(headline)[:3]
    if not kws:
        return ""
    try:
        resp = requests.get(
            "https://api.pexels.com/videos/search",
            params={"query": " ".join(kws), "per_page": 1, "orientation": "landscape"},
            headers={"Authorization": api_key, "User-Agent": USER_AGENT},
            timeout=10,
        )
        if resp.status_code != 200:
            return ""
        videos = (resp.json() or {}).get("videos") or []
        if not videos:
            return ""
        files = videos[0].get("video_files") or []
        mp4s = [f for f in files if (f.get("file_type") or "").lower() == "video/mp4"]
        if not mp4s:
            return ""
        preferred = [f for f in mp4s if 480 <= (f.get("width") or 0) <= 1280]
        mp4s.sort(key=lambda f: f.get("width") or 0)
        return (preferred[0] if preferred else mp4s[0]).get("link") or ""
    except Exception:
        return ""


# --------------------------------------------------------------------------
# Feed fetching
# --------------------------------------------------------------------------

def entry_age_hours(entry) -> float | None:
    """Hours since an entry was published, or None when undated."""
    for key in ("published_parsed", "updated_parsed"):
        stamp = entry.get(key)
        if not stamp:
            continue
        try:
            published = datetime(*stamp[:6], tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        return (datetime.now(timezone.utc) - published).total_seconds() / 3600.0
    return None


def fetch_feed(name: str, url: str, section: str = "", limit: int = 0) -> list[dict]:
    """Pull one desk's stories.

    `section` pins every story to that desk, so a Business feed never has to be
    re-guessed from its headline. An empty section falls back to the classifier.
    """
    take = limit or MAX_PER_FEED
    articles: list[dict] = []
    try:
        response = requests.get(
            url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}
        )
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
    except Exception as exc:  # noqa: BLE001 - a bad feed must never kill the build
        print(f"[warn] {name}: feed unavailable ({exc})")
        return articles

    entries = parsed.get("entries", []) or []
    if not entries:
        print(f"[warn] {name}: no entries returned")

    for entry in entries:
        if len(articles) >= take:
            break

        age = entry_age_hours(entry)
        if age is not None and age > MAX_AGE_HOURS:
            continue

        title = strip_html(entry.get("title", ""))
        link = entry.get("link", "") or ""
        if not title or not link:
            continue

        summary_raw = entry.get("summary", "") or entry.get("description", "") or ""
        summary = truncate(clean_summary(strip_html(summary_raw)))

        video_url, image_url = pick_media(collect_media_links(entry))
        if not image_url or not is_hi_res(image_url):
            # Feed picture is missing or thumbnail-sized; the article page
            # usually advertises a full-width og:image instead.
            better = fetch_og_image(link)
            if better:
                image_url = upgrade_image(better)

        # A story whose only picture is publisher fallback art is skipped, and a
        # fresh story from the next feed takes the slot instead.
        if not image_url:
            continue

        if section:
            cat_key, cat_label = section, SECTION_LABELS.get(section, section.title())
        else:
            cat_key, cat_label = classify(title)

        articles.append(
            {
                "feed": brand(name),
                "title": title,
                "link": link,
                "summary": summary,
                "video": video_url,
                "image": image_url,
                "video_kind": "native" if video_url else "",
                "video_credit": "",
                "video_page": "",
                "age_hours": age,
                "category": cat_key,
                "category_label": cat_label,
            }
        )

    return articles


# --------------------------------------------------------------------------
# HTML rendering
# --------------------------------------------------------------------------

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>The Daily Planet — __DATE__</title>
<meta name="description" content="The Daily Planet: an independent newspaper assembled every four hours from the world's free press.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=UnifrakturMaguntia&family=Libre+Franklin:wght@400;500;600;700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;0,8..60,700;1,8..60,400&display=swap" rel="stylesheet">
<style>
  :root {
    --paper: #ffffff;
    --ink: #121212;
    --ink-soft: #333333;
    --muted: #666666;
    --rule: #dfdfdf;
    --rule-dark: #121212;
    --blue: #326891;
    --hover: #f7f7f7;
  }

  * { box-sizing: border-box; }

  html { background: var(--paper); }

  body {
    margin: 0;
    padding: 0 0 3rem;
    background: var(--paper);
    color: var(--ink);
    font-family: "Libre Franklin", -apple-system, "Segoe UI", Arial, sans-serif;
    font-size: 16px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }

  a { color: inherit; text-decoration: none; }

  .wrap { max-width: 1240px; margin: 0 auto; padding: 0 20px; }

  /* ---------------- utility strip ---------------- */
  .utility {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 9px 0 7px;
    font-size: 11px;
    letter-spacing: 0.02em;
  }
  .utility .left { display: flex; gap: 14px; color: var(--ink-soft); }
  .utility .left span { cursor: default; }
  .utility .right { display: flex; gap: 12px; align-items: center; color: var(--muted); }
  .utility .pill {
    background: var(--ink);
    color: #fff;
    padding: 5px 11px;
    border-radius: 3px;
    font-weight: 600;
    font-size: 10.5px;
    letter-spacing: 0.04em;
  }

  /* ---------------- masthead ---------------- */
  .masthead {
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: end;
    gap: 1rem;
    padding: 4px 0 10px;
  }
  .mast-date { font-size: 12.5px; line-height: 1.45; color: var(--ink); }
  .mast-date strong { font-weight: 600; display: block; }
  .mast-date span { color: var(--muted); font-size: 11.5px; }
  .logo {
    font-family: "UnifrakturMaguntia", "Source Serif 4", serif;
    font-weight: 400;
    font-size: clamp(2.4rem, 6.2vw, 4.6rem);
    line-height: 0.95;
    text-align: center;
    letter-spacing: 0.005em;
    white-space: nowrap;
  }
  .mast-right {
    text-align: right;
    font-size: 11.5px;
    color: var(--muted);
    line-height: 1.6;
  }
  .mast-right b { color: var(--ink); font-weight: 600; }

  .rule-thick { border-top: 1px solid var(--rule-dark); }
  .rule-thin { border-top: 1px solid var(--rule); margin-top: 2px; }

  /* ---------------- section nav ---------------- */
  .nav {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0 26px;
    padding: 9px 0 10px;
    font-size: 12.5px;
    font-weight: 500;
  }
  .nav button {
    appearance: none;
    background: none;
    border: 0;
    padding: 2px 0;
    font: inherit;
    color: var(--ink);
    cursor: pointer;
    border-bottom: 2px solid transparent;
    transition: color .12s ease, border-color .12s ease;
  }
  .nav button:hover { color: var(--blue); }
  .nav button[aria-selected="true"] {
    border-bottom-color: var(--ink);
    font-weight: 700;
  }

  /* ---------------- desk ---------------- */
  .desk-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 1rem;
    padding: 16px 0 10px;
    border-top: 1px solid var(--rule-dark);
    margin-top: 0;
  }
  .desk-head h2 {
    margin: 0;
    font-family: "Source Serif 4", Georgia, serif;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
  }
  .desk-head .count { font-size: 11.5px; color: var(--muted); }

  .desk {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 0;
    border-top: 1px solid var(--rule);
  }

  article {
    padding: 18px 18px 22px;
    border-right: 1px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    display: flex;
    flex-direction: column;
  }
  /* The hidden attribute must beat the flex display above, otherwise a
     filtered-out card keeps rendering. */
  article[hidden] { display: none !important; }
  .desk article:nth-child(4n) { border-right: none; }

  /* Featured story spans two columns and gets the large treatment. */
  article.feature {
    grid-column: span 2;
    grid-row: span 2;
    padding: 20px 24px 24px;
  }
  /* Let the lead photograph absorb the extra height of a two-row card,
     instead of leaving a dead band of white under the text. */
  article.feature figure.media {
    display: flex;
    flex-direction: column;
    flex: 1 1 auto;
    min-height: 0;
  }
  article.feature .frame {
    flex: 1 1 auto;
    aspect-ratio: auto;
    min-height: 300px;
    max-height: 430px;
  }
  article.feature .hed {
    font-size: clamp(1.7rem, 2.8vw, 2.35rem);
    line-height: 1.1;
    margin: 10px 0 10px;
    letter-spacing: -0.012em;
  }
  article.feature .dek { font-size: 1.02rem; line-height: 1.5; }

  .kicker {
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--ink);
  }
  .kicker .src { color: var(--muted); font-weight: 500; letter-spacing: 0.06em; }

  .trending {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    margin: 8px 0 2px;
    padding: 4px 9px;
    background: #fdeceb;
    border-left: 3px solid #c8102e;
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #a00d24;
  }
  .trending .n {
    background: #c8102e;
    color: #fff;
    padding: 2px 6px;
    letter-spacing: 0.04em;
    border-radius: 2px;
  }

  .also {
    font-size: 11px;
    color: var(--muted);
    line-height: 1.5;
    margin: 2px 0 10px;
    padding-top: 8px;
    border-top: 1px solid var(--rule);
  }
  .also a { color: var(--blue); }
  .also a:hover { text-decoration: underline; }

  .hed {
    font-family: "Source Serif 4", Georgia, serif;
    font-weight: 700;
    font-size: 1.16rem;
    line-height: 1.2;
    margin: 8px 0 8px;
    letter-spacing: -0.004em;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  article.feature .hed { -webkit-line-clamp: 3; }
  .hed a:hover { text-decoration: underline; text-decoration-thickness: 1px; }

  .dek {
    font-family: "Source Serif 4", Georgia, serif;
    font-size: 0.93rem;
    line-height: 1.5;
    color: var(--ink-soft);
    margin: 0 0 10px;
  }

  .meta {
    margin-top: auto;
    font-size: 10.5px;
    color: var(--muted);
    display: flex;
    gap: 10px;
    align-items: center;
    letter-spacing: 0.03em;
  }

  /* ---------------- media ---------------- */
  figure.media { margin: 0 0 12px; }

  .frame {
    position: relative;
    overflow: hidden;
    background: #f2f2f2;
    aspect-ratio: 3 / 2;
  }
  article.feature .frame { aspect-ratio: 16 / 9; }

  .frame img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
    animation: drift 9s ease-in-out infinite alternate;
    transform-origin: 50% 48%;
    will-change: transform;
  }

  @keyframes drift {
    0%   { transform: scale(1.0) translate3d(0, 0, 0); }
    50%  { transform: scale(1.08) translate3d(-1.6%, 1.2%, 0); }
    100% { transform: scale(1.04) translate3d(1.4%, -1.0%, 0); }
  }

  figcaption.credit {
    font-size: 9.5px;
    color: var(--muted);
    padding-top: 4px;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }

  .empty {
    padding: 60px 0 80px;
    text-align: center;
    color: var(--muted);
    font-family: "Source Serif 4", Georgia, serif;
    font-size: 1rem;
  }

  /* ---------------- footer ---------------- */
  .colophon {
    margin-top: 34px;
    padding-top: 14px;
    border-top: 1px solid var(--rule-dark);
    font-size: 11px;
    color: var(--muted);
    display: flex;
    flex-wrap: wrap;
    gap: 6px 18px;
    justify-content: space-between;
  }
  .colophon .logo-small {
    font-family: "UnifrakturMaguntia", serif;
    font-size: 15px;
    color: var(--ink);
  }

  /* ---------------- responsive ---------------- */
  @media (max-width: 1000px) {
    .desk { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .desk article:nth-child(4n) { border-right: 1px solid var(--rule); }
    .desk article:nth-child(2n) { border-right: none; }
    /* A two-row lead cannot be honoured in a two-column layout without it
       swallowing the whole row, so it goes back to a single row. */
    article.feature {
      grid-column: span 2;
      grid-row: auto;
    }
    article.feature figure.media { display: block; }
    article.feature .frame {
      aspect-ratio: 16 / 9;
      min-height: 0;
      max-height: none;
      flex: none;
    }
    .masthead { grid-template-columns: 1fr; justify-items: center; gap: .5rem; }
    .mast-date, .mast-right { text-align: center; }
  }

  @media (max-width: 620px) {
    /* minmax(0, 1fr) rather than 1fr: a plain 1fr track has an automatic
       minimum, so a wide grid item can push the column past the viewport. */
    .desk { grid-template-columns: minmax(0, 1fr); }
    .desk article { border-right: none !important; }
    article.feature {
      grid-column: span 1;
      grid-row: auto;
      padding: 14px 0 18px;
    }
    article { padding: 14px 0 18px; }

    /* The lead runs full width, so its photo must not be forced tall. */
    article.feature figure.media { display: block; }
    article.feature .frame {
      aspect-ratio: 16 / 9;
      min-height: 0;
      max-height: none;
      flex: none;
    }
    article.feature .hed {
      font-size: clamp(1.35rem, 6.2vw, 1.75rem);
      line-height: 1.15;
    }
    .desk-head {
      flex-direction: column;
      align-items: flex-start;
      gap: 2px;
      padding: 12px 0 8px;
    }
    .nav {
      gap: 0 14px;
      font-size: 12px;
      padding: 8px 0 9px;
    }
    .utility {
      justify-content: center;
      padding: 7px 0 5px;
      font-size: 10.5px;
    }
    .utility .left { display: none; }
    .masthead { padding: 2px 0 8px; }
    .logo { font-size: clamp(1.9rem, 10.5vw, 2.6rem); }
    .mast-right { font-size: 10.5px; }
    .wrap { padding: 0 15px; }

    /* On a phone the nameplate should come first, then the date. */
    .masthead { display: flex; flex-direction: column; align-items: center; }
    .masthead .logo { order: 1; }
    .masthead .mast-date { order: 2; text-align: center; }
    .masthead .mast-right { order: 3; text-align: center; }
  }

  @media (prefers-reduced-motion: reduce) {
    .frame img { animation: none; }
  }
</style>
</head>
<body>

<div class="wrap">

  <div class="utility">
    <div class="left">
      <span>U.S.</span><span>International</span><span>Canada</span>
      <span>Español</span><span>中文</span>
    </div>
    <div class="right">
      <span>__EDITION__ Edition</span>
      <span class="pill">Free to read</span>
    </div>
  </div>

  <header class="masthead">
    <div class="mast-date">
      <strong>__DATE__</strong>
      <span>Today's Paper</span>
    </div>
    <div class="logo">The Daily Planet</div>
    <div class="mast-right">
      <div><b>Vol. CXXIV</b> · No. __ISSUE__</div>
      <div>Updated __TIME__ UTC</div>
    </div>
  </header>

  <div class="rule-thick"></div>
  <div class="rule-thin"></div>

  <nav class="nav" id="nav" aria-label="Sections">
    <button type="button" data-cat="trending" aria-selected="false">Trending</button>
    <button type="button" data-cat="all" aria-selected="true">Top Stories</button>
    <button type="button" data-cat="world" aria-selected="false">World</button>
    <button type="button" data-cat="politics" aria-selected="false">Politics</button>
    <button type="button" data-cat="business" aria-selected="false">Business</button>
    <button type="button" data-cat="technology" aria-selected="false">Technology</button>
    <button type="button" data-cat="science" aria-selected="false">Science</button>
    <button type="button" data-cat="health" aria-selected="false">Health</button>
    <button type="button" data-cat="culture" aria-selected="false">Culture</button>
    <button type="button" data-cat="sports" aria-selected="false">Sports</button>
  </nav>

  <div class="rule-thin"></div>

  <div class="desk-head">
    <h2 id="desk-title">Top Stories</h2>
    <div class="count" id="desk-count">__COUNT__ stories</div>
  </div>

  <main class="desk" id="desk">
__ARTICLES__
  </main>

  <p class="empty" id="empty" hidden>No stories filed in this section yet. Try another section, or check back after the next edition.</p>

  <footer class="colophon">
    <div class="logo-small">The Daily Planet</div>
    <div>Assembled from __FEEDCOUNT__ free newsrooms · all reporting belongs to its publisher</div>
    <div>Last updated __TIME__ UTC</div>
  </footer>

</div>

<script>
(function () {
  var desk = document.getElementById('desk');
  var nav = document.getElementById('nav');
  var title = document.getElementById('desk-title');
  var count = document.getElementById('desk-count');
  var empty = document.getElementById('empty');
  var cards = Array.prototype.slice.call(desk.querySelectorAll('article'));

  function labelFor(cat) {
    var btn = nav.querySelector('button[data-cat="' + cat + '"]');
    return btn ? btn.textContent : 'Top Stories';
  }

  function show(cat) {
    var shown = 0;
    cards.forEach(function (card) {
      var match;
      if (cat === 'trending') {
        match = Number(card.getAttribute('data-coverage') || 0) > 1;
      } else if (cat === 'all') {
        match = true;
      } else {
        match = card.getAttribute('data-cat') === cat;
      }
      card.hidden = !match;
      card.classList.remove('feature');
      if (match) { shown++; }
    });
    // Exactly one visible card gets the large treatment.
    for (var i = 0; i < cards.length; i++) {
      if (!cards[i].hidden) { cards[i].classList.add('feature'); break; }
    }
    title.textContent = labelFor(cat);
    count.textContent = shown + (shown === 1 ? ' story' : ' stories');
    empty.hidden = shown !== 0;
  }

  nav.addEventListener('click', function (e) {
    var btn = e.target.closest('button[data-cat]');
    if (!btn) return;
    Array.prototype.forEach.call(nav.querySelectorAll('button'), function (b) {
      b.setAttribute('aria-selected', b === btn ? 'true' : 'false');
    });
    show(btn.getAttribute('data-cat'));
  });

  show('all');
})();
</script>
</body>
</html>
"""


def render_media(article: dict, tall: bool = False, eager: bool = False) -> str:
    """Render the picture with a small credit line under it."""
    if article.get("image"):
        caption = "Photograph \u00b7 " + esc(article["feed"])
        loading = "eager" if eager else "lazy"
        return (
            '<figure class="media">'
            '<div class="frame">'
            f'<img src="{esc(article["image"])}" alt="{esc(article["title"])}" '
            f'loading="{loading}" referrerpolicy="no-referrer">'
            "</div>"
            f'<figcaption class="credit">{caption}</figcaption>'
            "</figure>"
        )
    return ""


def render_article(article: dict, feature: bool = False, eager: bool = False) -> str:
    classes = "feature" if feature else ""
    cat = esc(article.get("category", "world"))
    media = render_media(article, eager=eager)
    age = article.get("age_hours")
    age_text = f"{age:.0f}h ago" if isinstance(age, (int, float)) else "today"

    coverage = article.get("coverage") or []
    others = article.get("cluster_links") or []
    badge = ""
    also = ""
    if feature and len(coverage) > 1:
        badge = (
            '<div class="trending">Trending '
            f'<span class="n">{len(coverage)} outlets</span></div>'
        )
    if others:
        names = []
        seen = set()
        for o in others:
            if o["feed"] in seen:
                continue
            seen.add(o["feed"])
            names.append(
                f'<a href="{esc(o["link"])}" target="_blank" '
                f'rel="noopener noreferrer">{esc(o["feed"])}</a>'
            )
        if names:
            also = (
                '<div class="also">Also covered by '
                + ", ".join(names)
                + "</div>"
            )

    return (
        f'<article class="{classes}" data-cat="{cat}"'
        f' data-coverage="{len(coverage)}">'
        f'<div class="kicker">{esc(article.get("category_label", "World"))} '
        f'<span class="src">· {esc(article["feed"])}</span></div>'
        + badge
        + media
        + f'<h3 class="hed"><a href="{esc(article["link"])}" target="_blank" '
        f'rel="noopener noreferrer">{esc(article["title"])}</a></h3>'
        f'<p class="dek">{esc(article["summary"])}</p>'
        + also
        + f'<div class="meta"><span>{age_text}</span></div>'
        "</article>"
    )


def edition_labels(now: datetime) -> tuple[str, str]:
    """Name the edition after the time of day it is printed."""
    hour = now.hour
    if 5 <= hour < 12:
        return "Morning", "Morning"
    if 12 <= hour < 17:
        return "Afternoon", "Afternoon"
    if 17 <= hour < 22:
        return "Evening", "Evening"
    return "Overnight", "Overnight"


def build_html(articles: list[dict]) -> str:
    now = datetime.now(timezone.utc)
    # Avoid %-d, which does not exist on Windows.
    edition_date = f"{now.strftime('%A, %B')} {now.day}, {now.year}"
    updated_at = now.strftime("%H:%M")
    edition_name, _ = edition_labels(now)

    blocks = []
    for index, article in enumerate(articles):
        # Every picture loads eagerly. With lazy loading, a section tab can pull
        # a previously off-screen card into view before the browser fetches it,
        # leaving an empty grey frame where a photo should be.
        blocks.append(render_article(article, feature=(index == 0), eager=True))
    article_blocks = "\n".join(blocks)

    page = PAGE_TEMPLATE
    for token, value in (
        ("__DATE__", esc(edition_date)),
        ("__EDITION__", edition_name),
        ("__ISSUE__", now.strftime("%j")),
        ("__TIME__", esc(updated_at)),
        ("__COUNT__", str(len(articles))),
        ("__FEEDCOUNT__", str(len({a["feed"] for a in articles}))),
        ("__ARTICLES__", article_blocks),
    ):
        page = page.replace(token, value)
    return page


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def attach_video(articles: list[dict], api_key: str) -> None:
    """Give each story a moving picture, best source first, honestly labelled.

    Every attempt is individually guarded: a failure downgrades that one story
    to a still image and never aborts the build.
    """
    used_clips: set[str] = set()
    attached = 0

    for article in articles:
        if attached >= MAX_VIDEOS:
            break
        if article.get("video"):
            attached += 1
            continue

        if api_key:
            stock = pexels_video(article["title"], api_key)
            if stock:
                article["video"] = stock
                article["video_kind"] = "stock"
                attached += 1
                print(f"    stock  {article['title'][:58]}")
                continue

        topic = topic_for(article["title"])
        if not topic:
            continue

        clip = search_archive_video(topic, used_clips)
        if not clip:
            continue

        used_clips.add(clip["title"])
        article["video"] = clip["src"]
        article["video_kind"] = "archive"
        article["video_page"] = clip["page"]
        attached += 1
        print(f"    archive[{topic}] {clip['duration']}s  {article['title'][:46]}")


# The order sections appear when the front page interleaves them.
SECTION_ORDER = [
    "world", "politics", "business", "technology",
    "science", "health", "culture", "sports",
]


# Words too common to signal that two headlines are about the same event.
CLUSTER_STOP = set(
    """the a an and or but for to of in on at by from with after before over
    under into out up down off again more most less least very just only also
    than then that this these those it its as is are was were be been being has
    have had does do did not no nor so if when while where who whom whose which
    what why how about against between during through without within would could
    should may might must can will shall says said say new news report reports
    reported according officials people world today week month year years first
    last next one two three four five six seven eight nine ten another other
    some many much own same such both each few here there now still yet even
    ever never always often sometimes back around again away""".split()
)

# Words that appear in so many headlines that sharing one means nothing.
CLUSTER_TOO_COMMON = set(
    """uk us usa america american britain british europe european global
    government minister president prime court police death dies died killed
    kill kills live update breaking latest video watch exclusive analysis
    opinion comment review""".split()
)


def cluster_tokens(title: str) -> set[str]:
    """Significant lowercase words from a headline, for similarity matching."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]{2,}", title.lower())
    out = set()
    for word in words:
        if word in CLUSTER_STOP or word in CLUSTER_TOO_COMMON:
            continue
        out.add(word)
    return out


def rank_trending(articles: list[dict]) -> list[dict]:
    """Order stories by how many distinct newsrooms are covering the same event.

    Two headlines are treated as the same story when they share at least two
    significant words. A story carried by four separate publishers is, by any
    reasonable definition, what is trending today.

    The article that heads the cluster becomes the lead and inherits a
    ``coverage`` list naming every outlet running it.
    """
    tokens = [cluster_tokens(a["title"]) for a in articles]
    n = len(articles)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        for j in range(i + 1, n):
            if not tokens[i] or not tokens[j]:
                continue
            shared = tokens[i] & tokens[j]
            if len(shared) < 2:
                continue
            # Two words that are only generic geography still do not count.
            if all(len(w) < 4 for w in shared):
                continue
            union(i, j)

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)

    # Score: how many distinct publishers, then how recent, then how many
    # articles in total.
    def score(members: list[int]) -> tuple:
        outlets = {articles[m]["feed"] for m in members}
        ages = [articles[m].get("age_hours") for m in members]
        ages = [a for a in ages if isinstance(a, (int, float))]
        newest = min(ages) if ages else 999.0
        return (len(outlets), len(members), -newest)

    ordered = sorted(clusters.values(), key=score, reverse=True)

    ranked: list[dict] = []
    for members in ordered:
        members = sorted(
            members,
            key=lambda m: (
                -(len(articles[m].get("summary") or "")),
                articles[m].get("age_hours") if isinstance(articles[m].get("age_hours"), (int, float)) else 999,
            ),
        )
        head = articles[members[0]]
        others = [articles[m] for m in members[1:]]
        outlets = []
        for m in members:
            name = articles[m]["feed"]
            if name not in outlets:
                outlets.append(name)
        head["coverage"] = outlets
        head["story_count"] = len(members)
        head["cluster_links"] = [
            {"feed": o["feed"], "title": o["title"], "link": o["link"]}
            for o in others
        ]
        ranked.append(head)
        # Remaining coverage is folded into the lead, not printed again.
        for m in members[1:]:
            articles[m]["_dup"] = True

    kept = [a for a in articles if not a.get("_dup")]
    for article in articles:
        article.pop("_dup", None)
    return ranked + [a for a in kept if a not in ranked]


def interleave(articles: list[dict]) -> list[dict]:
    """Round-robin across sections, then across publishers within a section.

    A front page should mix World, Politics, Business and so on rather than
    stacking every story from the busiest desk at the top.
    """
    by_section: dict[str, list[dict]] = {}
    for article in articles:
        by_section.setdefault(article.get("category", "world"), []).append(article)

    groups: list[list[dict]] = []
    for key in SECTION_ORDER:
        group = by_section.get(key)
        if not group:
            continue
        buckets: dict[str, list[dict]] = {}
        for article in group:
            buckets.setdefault(article["feed"], []).append(article)
        mixed: list[dict] = []
        depth = max((len(v) for v in buckets.values()), default=0)
        for i in range(depth):
            for feed in buckets:
                if i < len(buckets[feed]):
                    mixed.append(buckets[feed][i])
        groups.append(mixed)

    out: list[dict] = []
    depth = max((len(g) for g in groups), default=0)
    for i in range(depth):
        for group in groups:
            if i < len(group):
                out.append(group[i])
    return out


def main() -> int:
    print("The Daily Planet - gathering dispatches...")
    articles: list[dict] = []
    seen_titles: set[str] = set()
    seen_links: set[str] = set()

    for section, name, url, take in DESKS:
        batch = fetch_feed(name, url, section=section, limit=take)
        kept = 0
        for article in batch:
            title_key = re.sub(r"\s+", " ", article["title"]).strip().lower()
            link_key = article["link"].strip().lower()
            if title_key in seen_titles or link_key in seen_links:
                continue
            seen_titles.add(title_key)
            seen_links.add(link_key)
            articles.append(article)
            kept += 1
        print(f"[ok] {section:<10} {name}: {kept}")

    if not articles:
        print("[error] No articles could be fetched from any feed.", file=sys.stderr)
        return 1

    # Group stories that several newsrooms are covering, and put the most
    # widely reported one first. That story becomes the lead.
    print("  ranking by cross-outlet coverage...")
    ranked = rank_trending(articles)
    if ranked:
        lead_outlets = ranked[0].get("coverage") or []
        print(f"  lead: {len(lead_outlets)} outlets - {ranked[0]['title'][:56]}")

    # Interleave everything below the lead so the grid still mixes sections,
    # while the trending story stays pinned as the main article.
    articles = ranked[:1] + interleave(ranked[1:])

    api_key = (os.environ.get("PEXELS_API_KEY", "") or "").strip()
    if INCLUDE_VIDEO:
        print(
            "  video source: "
            + ("Pexels + archive" if api_key else "archive (no Pexels key)")
        )
        attach_video(articles, api_key)
    else:
        print("  video: parked (images only)")

    page = build_html(articles)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as handle:
        handle.write(page)

    videos = sum(1 for a in articles if a.get("video"))
    archive = sum(1 for a in articles if a.get("video_kind") == "archive")
    photos = sum(1 for a in articles if a.get("image"))
    bare = len(articles) - photos
    size = os.path.getsize(OUTPUT_FILE)
    print(f"[done] Wrote {OUTPUT_FILE} ({size:,} bytes)")
    print(
        f"[done] {len(articles)} articles - {photos} with pictures "
        f"({bare} text-only){'' if not videos else f' - {videos} motion'}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - final guard: no raw traceback
        print(f"[fatal] Build failed: {exc}", file=sys.stderr)
        sys.exit(1)

