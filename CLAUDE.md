# Working on this project

A personal, standalone Lake Okeechobee bass-tournament tool: Python 3.10+ standard library
and SQLite, run with `python -m okee <command>`. Tests: `python -m unittest discover tests`.
It is not part of any other project; keep it separate.

## Data rules (do not break these)

- Never fabricate missing data, observations, citations or coordinates. Unknown values stay null
  and print as "unknown".
- Keep provenance on every value. Never silently overwrite a conflicting result: record a conflict.
- Validate imports and remove duplicates.
- Never pool one-day with multi-day results, or team with individual results.
- No causal claims from small samples; correct for many tests (Benjamini-Hochberg, `holdup.bh`).
- Keep confirmed tournament evidence, angler reports, personal observations and AI
  recommendations separate.
- Do not use a forecast for historical weather.
- Use authorized public sources only. Honor robots.txt and do not bypass access controls.
- Do not claim a scheduler is set up unless one actually is.

## What is not in the repository

`data/` (database, seed file, snapshots), `inbox/`, `reports/`, `exports/`, `offline/` and the
built `web/` folder stay on the owner's computer (see `.gitignore`). Tests that import the seed
file need `data/seed/okeechobee_intelligence.json`. Never commit personal logs, other anglers'
data or copied articles.
