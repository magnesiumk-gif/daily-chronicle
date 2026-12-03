# The Daily Chronicle

A self-updating, paywall-free vintage newspaper. Every four hours a small Python
bot gathers public dispatches from six live news feeds and prints them into an
aged, black-and-white broadsheet with a hand-set masthead and Ken Burns stills.

**Live page:** `index.html` — static, no server, no tracking, no paywall.

## What it does

- Pulls the top three stories from **NPR, The Guardian, BBC News, NBC News,
  ABC News and The Independent** — all paywall-free public RSS.
- Only prints stories published in the **last 14 hours**, so a paper set six
  times a day actually changes instead of repeating stale headlines.
- Resolves a real, high-resolution photograph for every story: the feed's own
  media fields first, then the article page's `og:image` when the feed only
  offers a thumbnail.
- Skips any story whose only picture is a publisher placeholder graphic, and
  takes a fresh story from the next feed instead.
- Interleaves the feeds, so no column fills with a single masthead.
- Names each edition by the time of day it is printed — Morning, Afternoon,
  Evening or Overnight.
- Renders a three-column broadsheet that collapses to two columns on tablets and
  one on phones.

### Feeds rejected, with the evidence

Kept here so nobody re-adds them on a hunch.

| Feed | Why it is out |
| --- | --- |
| CNN | Feed frozen at April 2023 (last updated Aug 2024) — printed years-old news |
| AP News (Google News) | Returns one identical Google placeholder image for every story |
| Sky News | Only 5 entries, ~4 inside the freshness window |
| Al Jazeera, CBS, DW, Euronews, Washington Post | Ship no images at all |
| USA Today | HTTP 402 |

## Run it locally

```powershell
cd daily-chronicle
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python build_prophet.py
```

Then open `index.html`. Every run reprints the edition.

Or serve it and refresh in place:

```powershell
.\venv\Scripts\python.exe -m http.server 8099
# http://127.0.0.1:8099/index.html
```

## Put it on the internet, updating every 4 hours

No server, no hosting bill, and **nothing runs on this PC**. GitHub Actions
rebuilds the paper on a schedule, commits the new `index.html`, and GitHub Pages
serves it.

**1. Create a public repository** — e.g. `daily-chronicle`.
GitHub Pages on a free account requires a public repo.

**2. Push this folder:**

```powershell
git init
git add .
git commit -m "The Daily Chronicle: first edition"
git branch -M main
git remote add origin https://github.com/<your-user>/daily-chronicle.git
git push -u origin main
```

**3. Enable Pages:** *Settings → Pages → Source: Deploy from a branch →
Branch: `main` → Folder: `/ (root)` → Save.*

Your paper appears at:

```
https://<your-user>.github.io/daily-chronicle/
```

**4. The schedule is already set** in `.github/workflows/daily-update.yml`:

```yaml
on:
  schedule:
    - cron: '0 */4 * * *'   # 00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC
  workflow_dispatch:         # also runnable by hand from the Actions tab
```

The root URL redirects to `index.html`, so the bare link works.

### Notes that matter

- GitHub's minimum scheduled interval is **5 minutes**, so every 4 hours is fine.
- Scheduled runs can start a few minutes late during busy periods — that is
  normal and harmless.
- GitHub disables scheduled workflows in public repos after **60 days without
  repository activity**. The workflow's own commit every 4 hours counts as
  activity, so it keeps itself alive.
- `workflow_dispatch` is there so you can force an edition immediately from
  **Actions → Daily Update → Run workflow**.
- `.nojekyll` stops GitHub Pages from running Jekyll over the static site.

### Optional settings

| Kind | Name | Value | Effect |
| --- | --- | --- | --- |
| Variable | `DAILY_CHRONICLE_VIDEO` | `1` | Re-enables moving pictures |
| Secret | `PEXELS_API_KEY` | your Pexels key | Stock video instead of archive film |
| Variable | `DAILY_CHRONICLE_MAX_AGE_HOURS` | e.g. `24` | Widens the freshness window |

*Settings → Secrets and variables → Actions.*

## Moving pictures (currently parked)

Motion is built and wired but switched **off**: none of these feeds publish
video, and stock clips made story matching unreliable. Good photos beat a
mislabelled video.

With `DAILY_CHRONICLE_VIDEO=1`, each story tries in order:

1. A native video enclosure in the feed.
2. **Pexels** stock video, if `PEXELS_API_KEY` is set.
3. **Wikimedia Commons** archive film matched to the story topic
   (480p VP9 transcode, 3–45 s, landscape only, ~2 MB).

Anything from sources 2 or 3 is captioned *"illustrative"*, because it is never
footage of the specific event being reported.

## Files

| File | Purpose |
| --- | --- |
| `build_prophet.py` | Fetches feeds and renders `index.html` |
| `requirements.txt` | `feedparser`, `requests` |
| `.github/workflows/daily-update.yml` | 4-hourly rebuild and commit |
| `.nojekyll` | Disables Jekyll on Pages |
| `index.html` | Generated edition (committed by the workflow) |

## Notes

- A failing feed logs a warning and is skipped; it never aborts the build.
- Every title, summary and URL is HTML-escaped before rendering.
- `prefers-reduced-motion` disables the Ken Burns and flicker animation.
- The Guardian's CDN signs its image URLs against the width parameter, so their
  photos stay at the 700 px the feed publishes — still ample for three columns.
