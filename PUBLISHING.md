# Publishing & scheduling

The newspaper is **live** at:

```
https://magnesiumk-gif.github.io/Daily-Planet/
```

That is served by GitHub Pages from the public repo
`magnesiumk-gif/Daily-Planet`. Nothing runs on the PC.

## The 4-hour timer

The workflow lives at `.github/workflows/daily-update.yml` and is already active:

```yaml
on:
  schedule:
    - cron: '0 */4 * * *'   # 00, 04, 08, 12, 16, 20 UTC
  workflow_dispatch:        # manual "run now" button
```

Each run rebuilds the paper on GitHub's servers, commits the new `index.html`,
and Pages republishes it. GitHub's minimum interval is 5 minutes, and public-repo
schedules only disable after 60 days without repo activity — this workflow's own
commits count, so it sustains itself.

## Verify a run

```powershell
gh run list --repo magnesiumk-gif/Daily-Planet
```

Or watch the **Actions** tab. Press **Run workflow** to trigger one immediately.

## If the workflow file ever needs re-adding

Adding or changing a file under `.github/workflows/` from the command line needs
a token with the `workflow` scope, which the default `gh` login does not have.
The reliable route is the web UI:

1. Open <https://github.com/magnesiumk-gif/Daily-Planet/new/main/.github/workflows>
2. Filename: `daily-update.yml`
3. Paste the contents of `.github/workflows/daily-update.yml`
4. **Commit changes**

## Notes

- GitHub Pages on a free account requires a **public** repo — this one is public.
- `.nojekyll` is in place so Jekyll leaves the static HTML alone.
- The repo page lists the source; the rendered paper is the Pages URL above,
  not the `github.com` repo page.
- The repo was renamed from `daily-chronicle` to `Daily-Planet`; GitHub keeps a
  redirect from the old path, but the canonical address is the one above.
