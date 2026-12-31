# Data archive and model-training protection

## Non-negotiable rules

1. Market observations and scanner decisions are data assets, not caches. Never apply TTL, rolling retention, truncation, compaction, or destructive schema migration to canonical archive files.
2. Code deployments and source ZIP generation must not overwrite, truncate, or package operational archive data.
3. Every observation is point-in-time: preserve capture time, provider fetch time, provider quote timestamp (including an explicit unknown value), source URL, instrument identity, units, and raw parsed provider fields.
4. Never backfill missing BNP timestamps or historical prices from Yahoo/Stooq and label them as BNP. Keep provider and horizon fields separate.
5. Schema changes are additive and versioned. Migrations must be copy-forward, tested, and reversible; the original rows remain readable.
6. Archive writes are idempotent, append-only, flushed to disk, and integrity-checked. BNP rows carry a SHA-256 hash chain; a failed integrity check must be visible and must not trigger automatic repair or deletion.

## Current archive layers

- `data/bnp_intraday_observations.jsonl`: BNP indicative snapshots. GitHub Actions commits each successful capture to repository history. The 90-day Actions artifact is only a convenience copy; it is not the retention policy.
- `data/market_observations.jsonl`: daily cross-source context, with BNP and delayed/intraday vendor horizons stored separately.
- Scanner decisions and forward outcomes are a separate dataset to build. Do not mix them into quote observations or overwrite the quote archive.

## Training protocol

- Freeze raw observation and scanner-decision rows before computing outcomes.
- Keep original signal timestamp, scanner/version identifiers, source-family votes, score components, entry reference, stop, target, and explicit exclusion reason.
- Calculate outcomes only after the relevant 1/3/5/10-session horizon has elapsed. Store outcome-calculation version and price source used.
- Evaluate with chronological walk-forward splits. Never randomly mix future observations into training and never use future prices in features available at decision time.
- Keep model weights/configuration versioned separately from observations. A new model creates a new version; it never rewrites old signals or labels.
- Report coverage and missingness. A missing outcome is not a loss, and an unavailable feed is not a zero return.

## Backup boundary

Repository commits protect archive rows from ordinary code changes and the rolling 90-day workflow artifact is not the long-term backup. A second, independent off-repository copy is still required before calling the archive disaster-proof; it needs a separately configured storage destination and credentials. Never claim that the repository alone is a complete backup strategy.


## TOP decision registry and aggregate query observatory

- Each `/TOP` cycle writes an immutable JSON decision snapshot under `data/top_registry/decisions/YYYY/MM/DD/`, including selected and rejected ticker/side candidates, scanner evidence, frozen scores, reference/entry, stop, target, R/R, and explicit rejection reason.
- `evaluate_top_registry.py` runs from GitHub Actions every 30 minutes and appends matured forward outcomes to `data/top_registry/outcomes.jsonl`. It evaluates 1h, 4h, 24h, 3-session, 5-session and 10-session horizons for both included and excluded candidates. Missing price history is not recorded as a loss. Same-bar stop/target collisions are marked ambiguous.
- Decision snapshots and outcomes are separate from BNP raw observations. Outcomes use Yahoo Finance historical OHLCV and preserve the source label; they are not represented as BNP data.
- Render must have `TOP_REGISTRY_TOKEN`: a fine-grained GitHub token restricted to this repository with Contents read/write. Never place it in source code or chat. The repository is public, so do not store secrets or user-level data in these files.
- Optional `TOP_REGISTRY_REPO` defaults to `GIPO1980/simulazionario-bot`; `TOP_REGISTRY_BRANCH` defaults to `main`.
- The hidden `/radar` command is authorized only for numeric IDs listed in `TELEGRAM_ADMIN_IDS` and only in private chats. `/mioid` displays the caller's own Telegram ID privately for setup.
- Query observatory stores daily aggregate counts keyed only by command and normalized ticker. It deliberately does not collect Telegram IDs, usernames, chat IDs, message text, or per-user histories. Users are informed in `/start` and `/help`. Ticker rankings require at least five query occurrences.

- The hidden admin-only \`/topstats\` command compares measured included/excluded results and 5-session scanner cohorts; it reports sample sizes and does not present small samples as success probabilities.
