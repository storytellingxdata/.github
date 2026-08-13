# Job Ad Finder

A phone-first job search app that runs itself on GitHub Actions. No computer needed.

## How it works

Every day (~7am Pacific) a workflow pulls fresh remote listings from six free job
APIs — Remotive, RemoteOK, Jobicy, Working Nomads, Himalayas, We Work Remotely —
scores them against three tracks, and publishes:

| What | Where | Best for |
|------|-------|----------|
| **[JOBS.md](../JOBS.md)** | repo root | Reading in the GitHub mobile app |
| **[docs/index.html](../docs/index.html)** | GitHub Pages (if enabled) | Filterable dashboard in a browser |
| **Notification issue** | repo Issues tab | Push notifications on your phone |

The three tracks:
1. **Grant Writing & Fundraising** — grant writer/manager, proposal writer, philanthropy, donor relations, development
2. **Data Storytelling & Visualization** — data storytelling, dataviz, data journalism, BI/insights
3. **Data Research** — research analyst, policy research, program evaluation, OSINT, data collection

## Using it from your phone

- **Read jobs:** open `JOBS.md` in the GitHub app. 🆕 marks listings first seen today.
- **Get notified:** watch this repo (Watch → All activity, or Custom → Issues) in the
  GitHub app. Each day with new matches opens an issue titled "Jobs: N new matches".
  Close the issue when you've gone through it.
- **Run it now:** github.com → this repo → Actions → Job Finder → Run workflow
  (works in the mobile browser).
- **Tune the search:** edit [`config.json`](config.json) right in the GitHub app
  (open file → pencil icon → commit). Add/remove keywords, change `min_score`
  (higher = stricter), `max_age_days`, or the exclusion list. The next run picks
  it up.

## Optional: nicer dashboard via GitHub Pages

Repo Settings → Pages → Source: "Deploy from a branch" → branch `main`, folder
`/docs`. Then the filterable dashboard lives at a stable URL you can add to your
phone's home screen.

## Notes

- The scheduled run only fires on the default branch — merge this branch to `main`
  to start the daily cadence. Until then, use "Run workflow" manually.
- `data/seen.json` remembers which listings you've already been shown, so 🆕 flags
  and notification issues only cover genuinely new ads.
- All APIs used are free and keyless; per their terms, listings link back to the
  source board.
