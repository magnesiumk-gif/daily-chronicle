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
MAX_PER_FEED = 3
SUMMARY_LIMIT = 260
MAX_VIDEOS = 6
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia requires a descriptive UA with a contact point.
COMMONS_UA = (
    "DailyChronicleBot/1.0 (https://github.com/daily-chronicle; "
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

FEEDS = [
    ("NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("The Guardian", "https://www.theguardian.com/world/rss"),
    ("BBC News", "https://feeds.bbci.co.uk/news/rss.xml"),
    ("NBC News", "https://feeds.nbcnews.com/nbcnews/public/news"),
    ("ABC News", "https://abcnews.go.com/abcnews/internationalheadlines"),
    ("The Independent", "https://www.independent.co.uk/news/world/rss"),
]

# Rejected feeds, with the evidence, so they are not re-added blindly:
#   CNN            — feed frozen at April 2023 (last feed update Aug 2024)
#   AP News        — Google News returns one identical placeholder image per story
#   Sky News       — only 5 entries, 4 within the freshness window
#   Al Jazeera, CBS, DW, Euronews, Washington Post — ship no images
#   USA Today      — HTTP 402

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


def truncate(text: str, limit: int = SUMMARY_LIMIT) -> str:
    """Truncate at a word boundary, adding an ellipsis when cut."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-–—") + "…"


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


def fetch_feed(name: str, url: str) -> list[dict]:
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
        if len(articles) >= MAX_PER_FEED:
            break

        age = entry_age_hours(entry)
        if age is not None and age > MAX_AGE_HOURS:
            continue

        title = strip_html(entry.get("title", ""))
        link = entry.get("link", "") or ""
        if not title or not link:
            continue

        summary_raw = entry.get("summary", "") or entry.get("description", "") or ""
        summary = truncate(strip_html(summary_raw))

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

        articles.append(
            {
                "feed": name,
                "title": title,
                "link": link,
                "summary": summary,
                "video": video_url,
                "image": image_url,
                "video_kind": "native" if video_url else "",
                "video_credit": "",
                "video_page": "",
                "age_hours": age,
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
<title>The Daily Chronicle — {edition_date}</title>
<meta name="description" content="The Daily Chronicle: a vintage broadsheet assembled daily from the world's free press.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=UnifrakturMaguntia&amp;family=Playfair+Display:ital,wght@0,400;0,700;0,900;1,400;1,700&amp;family=IM+Fell+English:ital@0;1&amp;display=swap" rel="stylesheet">
<style>
  :root {{
    --paper: #e8dec8;
    --ink: #1c1811;
    --ink-soft: #3a3226;
    --rule: #2b2419;
    --faint: #6b5d45;
  }}

  * {{ box-sizing: border-box; }}

  html {{ background: #d9cdb2; }}

  body {{
    margin: 0;
    padding: 0 0 3rem;
    color: var(--ink);
    background-color: var(--paper);
    background-image:
      radial-gradient(ellipse at 18% 8%, rgba(120, 96, 60, 0.10), transparent 55%),
      radial-gradient(ellipse at 84% 92%, rgba(96, 74, 44, 0.12), transparent 60%),
      url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='180' height='180'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='3' stitchTiles='stitch'/><feColorMatrix type='saturate' values='0'/></filter><rect width='100%25' height='100%25' filter='url(%23n)' opacity='0.055'/></svg>");
    font-family: "IM Fell English", Georgia, "Times New Roman", serif;
    font-size: 18px;
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }}

  a {{ color: inherit; }}

  .sheet {{
    max-width: 1180px;
    margin: 0 auto;
    padding: 2.2rem 2.4rem 3rem;
    background: rgba(240, 232, 214, 0.55);
    box-shadow: 0 0 0 1px rgba(60, 46, 26, 0.25), 0 22px 48px rgba(60, 44, 22, 0.18);
  }}

  /* ---------- Masthead ---------- */
  .masthead {{ text-align: center; }}

  .eyebrow {{
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    font-size: 0.74rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    color: var(--ink-soft);
    border-bottom: 1px solid var(--rule);
    padding-bottom: 0.55rem;
  }}

  .masthead h1 {{
    font-family: "UnifrakturMaguntia", "Playfair Display", serif;
    font-weight: 400;
    font-size: clamp(2.6rem, 7.4vw, 5.6rem);
    line-height: 1.02;
    margin: 0.55rem 0 0.4rem;
    letter-spacing: 0.015em;
  }}

  .double-rule {{
    border-top: 3px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    height: 5px;
    margin: 0.5rem 0 0.45rem;
  }}

  .double-rule.thin {{
    border-top: 2px solid var(--rule);
    border-bottom: 1px solid var(--rule);
    height: 4px;
  }}

  .edition-line {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0.4rem 1.4rem;
    font-size: 0.72rem;
    letter-spacing: 0.2em;
    text-transform: uppercase;
    color: var(--ink-soft);
    padding: 0.45rem 0 0.2rem;
  }}

  /* ---------- Lead ---------- */
  .lead {{
    margin: 2.1rem 0 1.6rem;
    padding-bottom: 1.5rem;
    border-bottom: 1px solid var(--rule);
    display: grid;
    grid-template-columns: 1.35fr 1fr;
    gap: 2rem;
    align-items: start;
  }}

  .lead h2 {{
    font-family: "Playfair Display", serif;
    font-weight: 900;
    font-size: clamp(2rem, 4.4vw, 3.3rem);
    line-height: 1.05;
    margin: 0 0 0.6rem;
    letter-spacing: -0.01em;
  }}

  .lead h2 a {{ text-decoration: none; }}
  .lead h2 a:hover {{ text-decoration: underline; text-decoration-thickness: 2px; }}

  .lead .deck {{
    font-size: 1.12rem;
    line-height: 1.5;
    color: var(--ink-soft);
  }}

  .lead .deck::first-letter {{
    float: left;
    font-family: "Playfair Display", serif;
    font-weight: 900;
    font-size: 4.4rem;
    line-height: 0.82;
    padding: 0.1rem 0.55rem 0 0;
    color: var(--ink);
  }}

  .kicker {{
    font-size: 0.7rem;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    color: var(--faint);
    margin-bottom: 0.7rem;
  }}

  /* ---------- Grid ---------- */
  .broadsheet {{
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0;
  }}

  .broadsheet > article {{
    padding: 0 1.5rem 1.7rem;
    border-right: 1px solid rgba(43, 36, 25, 0.35);
    margin-bottom: 1.4rem;
  }}

  .broadsheet > article:nth-child(3n) {{ border-right: none; }}

  .broadsheet > article:nth-child(n + 4) {{
    border-top: 1px solid rgba(43, 36, 25, 0.35);
    padding-top: 1.6rem;
  }}

  article h3 {{
    font-family: "Playfair Display", serif;
    font-weight: 700;
    font-size: 1.42rem;
    line-height: 1.14;
    margin: 0.7rem 0 0.5rem;
  }}

  article h3 a {{ text-decoration: none; }}
  article h3 a:hover {{ text-decoration: underline; text-decoration-thickness: 1.5px; }}

  article p {{ margin: 0; font-size: 1rem; }}

  .section-tag {{
    font-family: "IM Fell English", serif;
    font-size: 0.66rem;
    letter-spacing: 0.24em;
    text-transform: uppercase;
    color: var(--faint);
    border-top: 1px solid rgba(43, 36, 25, 0.35);
    padding-top: 0.4rem;
    display: block;
    margin-bottom: 0.55rem;
  }}

  /* ---------- Media frames ---------- */
  figure.media {{ margin: 0 0 0.85rem; }}

  .frame {{
    position: relative;
    overflow: hidden;
    background: #14110c;
    border: 1px solid var(--rule);
    box-shadow: inset 0 0 0 3px var(--paper), inset 0 0 0 4px rgba(43, 36, 25, 0.5);
    aspect-ratio: 16 / 10;
  }}

  .frame.tall {{ aspect-ratio: 4 / 3; }}

  .frame video,
  .frame .living {{
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }}

  .frame video {{
    filter: grayscale(100%) contrast(1.35) sepia(18%);
  }}

  .frame .living {{
    filter: grayscale(100%) contrast(1.35) sepia(18%);
    animation: kenburns 24s ease-in-out infinite alternate;
    transform-origin: 52% 48%;
    will-change: transform;
  }}

  .frame.flicker::after {{
    content: "";
    position: absolute;
    inset: 0;
    pointer-events: none;
    background: rgba(232, 222, 200, 0.06);
    mix-blend-mode: screen;
    animation: flicker 5.5s steps(12, end) infinite;
  }}

  .no-media {{
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    font-family: "UnifrakturMaguntia", serif;
    font-size: 2.1rem;
    color: rgba(232, 222, 200, 0.5);
    letter-spacing: 0.05em;
  }}

  figcaption.credit {{
    font-size: 0.66rem;
    letter-spacing: 0.13em;
    text-transform: uppercase;
    color: var(--faint);
    padding-top: 0.35rem;
    border-bottom: 1px dotted rgba(43, 36, 25, 0.4);
    padding-bottom: 0.3rem;
  }}

  @keyframes kenburns {{
    0%   {{ transform: scale(1.02) translate3d(0, 0, 0); }}
    35%  {{ transform: scale(1.10) translate3d(-1.8%, 1.2%, 0); }}
    70%  {{ transform: scale(1.14) translate3d(1.6%, -1.4%, 0); }}
    100% {{ transform: scale(1.06) translate3d(-0.8%, -0.6%, 0); }}
  }}

  @keyframes flicker {{
    0%   {{ opacity: 0.10; }}
    8%   {{ opacity: 0.02; }}
    16%  {{ opacity: 0.14; }}
    27%  {{ opacity: 0.04; }}
    38%  {{ opacity: 0.12; }}
    49%  {{ opacity: 0.01; }}
    61%  {{ opacity: 0.13; }}
    73%  {{ opacity: 0.03; }}
    86%  {{ opacity: 0.09; }}
    100% {{ opacity: 0.05; }}
  }}

  /* ---------- Footer ---------- */
  .colophon {{
    margin-top: 1.6rem;
    padding-top: 1.1rem;
    border-top: 3px double var(--rule);
    text-align: center;
    font-size: 0.74rem;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--ink-soft);
  }}

  .colophon .rule {{
    font-family: "UnifrakturMaguntia", serif;
    font-size: 1rem;
    letter-spacing: 0.1em;
    text-transform: none;
    color: var(--faint);
    margin-top: 0.35rem;
  }}

  .colophon .small {{
    text-transform: none;
    letter-spacing: 0.02em;
    font-size: 0.72rem;
    color: var(--faint);
    margin-top: 0.5rem;
  }}

  /* ---------- Responsive ---------- */
  @media (max-width: 900px) {{
    .sheet {{ padding: 1.6rem 1.4rem 2.4rem; }}
    .broadsheet {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .broadsheet > article:nth-child(3n) {{ border-right: 1px solid rgba(43, 36, 25, 0.35); }}
    .broadsheet > article:nth-child(2n) {{ border-right: none; }}
    .broadsheet > article:nth-child(n + 3) {{
      border-top: 1px solid rgba(43, 36, 25, 0.35);
      padding-top: 1.6rem;
    }}
    .lead {{ grid-template-columns: 1fr; gap: 1.2rem; }}
    .lead .media {{ order: -1; }}
  }}

  @media (max-width: 600px) {{
    body {{ font-size: 17px; }}
    .sheet {{ padding: 1.2rem 1rem 2rem; }}
    .broadsheet {{ grid-template-columns: 1fr; }}
    .broadsheet > article {{
      border-right: none;
      padding: 0 0 1.4rem;
      border-bottom: 1px solid rgba(43, 36, 25, 0.3);
    }}
    .broadsheet > article:nth-child(n + 3) {{ padding-top: 0; border-top: none; }}
    .eyebrow {{ flex-direction: column; gap: 0.2rem; }}
  }}

  @media (prefers-reduced-motion: reduce) {{
    .frame .living, .frame.flicker::after {{ animation: none; }}
  }}
</style>
</head>
<body>
<div class="sheet">

  <header class="masthead">
    <div class="eyebrow">
      <span>Vol. CXXIV · No. {issue_no}</span>
      <span>Price: One Penny</span>
      <span>{edition_name} Edition</span>
    </div>
    <h1>The Daily Chronicle</h1>
    <div class="double-rule"></div>
    <div class="edition-line">
      <span>{edition_date}</span>
      <span>Compiled from the World's Free Press</span>
      <span>{edition_slot} Edition</span>
    </div>
    <div class="double-rule thin"></div>
  </header>

  {lead_block}

  <main class="broadsheet">
    {article_blocks}
  </main>

  <footer class="colophon">
    <div>Set in UnifrakturMaguntia, Playfair Display &amp; IM Fell English — printed by machine in the cloud.</div>
    <div>All dispatches belong to their respective publishers. Headlines link to the original reporting.</div>
    {video_note}
    <div class="rule">— Last updated {updated_at} UTC —</div>
  </footer>

</div>
</body>
</html>
"""


def render_media(article: dict, tall: bool = False) -> str:
    """Render the media frame plus an honest credit line."""
    classes = "frame" + (" tall" if tall else "")
    poster = esc(article.get("image", ""))
    caption = ""

    if article.get("video"):
        mime = "video/webm" if article["video"].endswith(".webm") else "video/mp4"
        kind = article.get("video_kind", "")
        if kind == "archive":
            caption = "Archive film — illustrative · Wikimedia Commons"
        elif kind == "stock":
            caption = "Stock film — illustrative · Pexels"
        else:
            caption = "Video · " + esc(article["feed"])

        frame = (
            f'<div class="{classes}">'
            f'<video autoplay loop muted playsinline preload="metadata" '
            f'poster="{poster}" aria-label="{esc(article["title"])}">'
            f'<source src="{esc(article["video"])}" type="{mime}">'
            f"</video></div>"
        )
    elif article.get("image"):
        frame = (
            f'<div class="{classes} flicker">'
            f'<img class="living" src="{poster}" '
            f'alt="{esc(article["title"])}" loading="lazy" referrerpolicy="no-referrer">'
            f"</div>"
        )
        caption = "Photograph · " + esc(article["feed"])
    else:
        frame = (
            f'<div class="{classes}"><div class="no-media">The Chronicle</div></div>'
        )

    if not caption:
        return frame
    return f'<figure class="media">{frame}<figcaption class="credit">{caption}</figcaption></figure>'


def render_article(article: dict) -> str:
    return f"""<article>
  <span class="section-tag">{esc(article["feed"])}</span>
  {render_media(article)}
  <h3><a href="{esc(article["link"])}" target="_blank" rel="noopener noreferrer">{esc(article["title"])}</a></h3>
  <p>{esc(article["summary"])}</p>
</article>"""


def render_lead(article: dict) -> str:
    return f"""<section class="lead">
  <div class="copy">
    <div class="kicker">Lead Story · {esc(article["feed"])}</div>
    <h2><a href="{esc(article["link"])}" target="_blank" rel="noopener noreferrer">{esc(article["title"])}</a></h2>
    <p class="deck">{esc(article["summary"])}</p>
  </div>
  <div class="media">{render_media(article, tall=True)}</div>
</section>"""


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
    updated_at = now.strftime("%Y-%m-%d %H:%M:%S")
    edition_name, edition_slot = edition_labels(now)

    lead = articles[0]
    rest = articles[1:]
    lead_block = render_lead(lead)
    article_blocks = "\n".join(render_article(a) for a in rest)

    if any(a.get("video") for a in articles):
        video_note = (
            '<div class="small">Moving pictures marked \u201carchive film\u201d are '
            "illustrative footage from Wikimedia Commons and are not recordings "
            "of the events described.</div>"
        )
    else:
        video_note = ""

    return PAGE_TEMPLATE.format(
        edition_date=esc(edition_date),
        edition_name=edition_name,
        edition_slot=edition_slot,
        issue_no=now.strftime("%j"),
        lead_block=lead_block,
        article_blocks=article_blocks,
        video_note=video_note,
        updated_at=esc(updated_at),
    )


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


def interleave(articles: list[dict]) -> list[dict]:
    """Round-robin across feeds so no column fills with one masthead.

    Feeds are visited in their configured order, one story each per pass, so a
    six-feed edition never shows three NPR items side by side.
    """
    buckets: dict[str, list[dict]] = {}
    for article in articles:
        buckets.setdefault(article["feed"], []).append(article)

    order = [feed for feed, _ in FEEDS if feed in buckets]
    order += [feed for feed in buckets if feed not in order]

    out: list[dict] = []
    depth = max((len(v) for v in buckets.values()), default=0)
    for i in range(depth):
        for feed in order:
            if i < len(buckets[feed]):
                out.append(buckets[feed][i])
    return out


def main() -> int:
    print("The Daily Chronicle - gathering dispatches...")
    articles: list[dict] = []
    seen_titles: set[str] = set()
    seen_links: set[str] = set()

    for name, url in FEEDS:
        batch = fetch_feed(name, url)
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
        print(f"[ok] {name}: {kept} article(s)")

    if not articles:
        print("[error] No articles could be fetched from any feed.", file=sys.stderr)
        return 1

    articles = interleave(articles)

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
