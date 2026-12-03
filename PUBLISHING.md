# Publishing & scheduling — one manual step left

The newspaper is **live** at:

```
https://magnesiumk-gif.github.io/daily-chronicle/
```

That is served by GitHub Pages from the public repo
`magnesiumk-gif/daily-chronicle`. Nothing runs on the PC.

## The one thing that is not done: the 4-hour timer

The workflow file `.github/workflows/daily-update.yml` exists in this folder but
**is not on GitHub yet**. Pushing it requires a token with the `workflow` scope,
and the `gh` device-code refresh kept timing out before it could be authorized.

### Fastest fix — paste it in the browser (about 60 seconds, no terminal)

1. Open <https://github.com/magnesiumk-gif/daily-chronicle/new/main/.github/workflows>
   (or: repo → **Add file → Create new file**).
2. In the filename box type: `daily-update.yml`
3. Paste the contents of this folder's `.github/workflows/daily-update.yml`.
4. Scroll down, click **Commit changes**.

The schedule starts immediately. Check it under the **Actions** tab.

### Alternative — re-authorize the CLI with the extra scope

```powershell
& "C:\Program Files\GitHub CLI\gh.exe" auth refresh --hostname github.com --scopes workflow
```

Complete the browser device flow, then:

```powershell
cd C:\Users\magne\.openclaw\workspace\daily-chronicle
git add .github/workflows/daily-update.yml
git commit -m "Add 4-hourly rebuild workflow"
git push
```

### What the workflow does once it is there

```yaml
on:
  schedule:
    - cron: '0 */4 * * *'   # 00, 04, 08, 12, 16, 20 UTC
  workflow_dispatch:        # manual "run now" button
```

Each run rebuilds the paper on GitHub's servers, commits the new `index.html`,
and Pages republishes it. Confirmed from GitHub's docs: the minimum interval is
5 minutes, and public-repo schedules only disable after 60 days without repo
activity — this workflow's own commits count, so it sustains itself.

## Verify after enabling

```powershell
gh run list --repo magnesiumk-gif/daily-chronicle
```

Or watch the **Actions** tab. First scheduled run appears within 4 hours; press
**Run workflow** to trigger one immediately.

## Notes

- GitHub Pages on a free account requires a **public** repo — this one is public.
- `.nojekyll` is in place so Jekyll leaves the static HTML alone.
- The repo page itself lists the source; the rendered paper is the Pages URL
  above, not the `github.com` repo page.
