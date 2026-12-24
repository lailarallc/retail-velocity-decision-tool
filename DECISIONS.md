# Decisions

## 2026-05-13: Persistent Fly volume for cache instead of /tmp

**Decision:** Mount a 1GB Fly volume at `/cache` and point FileSystemCache there instead of `/tmp/dash-cache`.

**Why:** `/tmp` is wiped on every deploy and machine restart. With `auto_stop_machines` (now off) or any redeploy, the cache was lost and all ~60 queries had to re-run against Postgres. Weekly scan data doesn't change fast enough to justify re-querying on every boot.

**Tradeoff:** Volume costs ~$0.15/GB/month (negligible). Volume is pinned to one machine in one region — fine for a single-machine portfolio tool, would need rethinking for multi-region.

## 2026-05-13: Single gunicorn worker with 4 threads

**Decision:** Changed from 2 workers × 2 threads to 1 worker × 4 threads.

**Why:** Each worker independently ran `warm_cache()`, doubling the DB load (~120 concurrent queries). With FileSystemCache shared on disk, only one worker's warming is needed. Single worker eliminates the duplication while 4 threads maintain concurrency.

**Tradeoff:** No process-level isolation — a segfault kills the only worker. Acceptable for a portfolio tool.

## 2026-05-13: Machine always-on (auto_stop_machines = off)

**Decision:** Set `auto_stop_machines = 'off'` and `min_machines_running = 1` in fly.toml.

**Why:** With auto-stop, every idle timeout killed the machine, wiped `/tmp`, and forced a full cold-cache rebuild on the next visit. Even with the persistent volume, machine stop/start adds latency. Always-on keeps the process warm.

**Tradeoff:** ~$3-5/month for a shared-cpu-1x 1GB machine running continuously.

## 2026-05-14: Connection pool maxconn=10

**Decision:** Increased `ThreadedConnectionPool` maxconn from 4 to 10 in `app/db.py`.

**Why:** 4 gunicorn threads + 1 warm_cache background thread = 5 potential concurrent consumers. maxconn=4 caused "connection pool exhausted" errors on tab switching when warm_cache was running simultaneously.

**Tradeoff:** 10 connections to Fly Postgres is well within limits. Slight memory overhead per idle connection (~5MB each), negligible on the 1GB machine.

## 2026-05-14: Create fct_distribution directly on production DB

**Decision:** Created the `fct_distribution` table via direct SQL on the Fly Postgres instance rather than running dbt.

**Why:** The dbt model existed (Cinderhaven Data Platform `models/marts/fct_distribution.sql`) but was never materialized. The dbt profile points at localhost, not the remote Fly Postgres. Running `CREATE TABLE fct_distribution AS SELECT ...` directly was the fastest path to unblocking pruning, expansion, and Story mode — all of which depend on this table.

**Tradeoff:** Table won't auto-refresh when dbt runs. Acceptable for now — distribution data changes infrequently. Will need a proper dbt materialization path when the data platform CI pipeline runs against production.

## 2026-05-13: Side-by-side layout (grid left, chart right)

**Decision:** Restructured all 8 decision modes from vertical stacking to a viewport-fitting flex layout with data grid on the left and chart/narrative on the right.

**Why:** User feedback — charts and insights were below the fold, requiring scrolling. The tool's value is the insight paired with the data; both need to be visible simultaneously.

**Tradeoff:** Less vertical space for each panel. AG Grid now uses internal scrollbars (`domLayout: "normal"`) instead of expanding to show all rows.

## 2026-05-15: Replace Story mode with portfolio health dashboard

**Decision:** Deleted the 5-section Story mode entirely and replaced it with a portfolio health landing page that aggregates risk indicators across all decision areas. Decision modes became the narrative building blocks — each got a "so what" insight and (where applicable) trend charts.

**Why:** The Story mode was a guided walkthrough of one protagonist SKU. A cold-landing CEO doesn't want a tour — they want to see their portfolio's health instantly and drill into what matters. The decision modes already had the data; they just needed narrative framing.

**Tradeoff:** Lost the linear storytelling arc. Gained a tool that hooks within 30 seconds by surfacing what's interesting (at-risk clusters, production spikes, launch failures) and letting the user pull rather than push.

## 2026-05-17: Threshold recalibration — data-driven from live velocity distributions

**Decision:** Queried the rebuilt Cinderhaven dataset for velocity percentiles (p5–p90) per retailer and recalibrated all thresholds to produce ~10-20% at-risk classifications.

**Values changed:**
- Walmart: 2.0 → 5.0 (was p10 of distribution; 0% were at risk before)
- Costco: 5.0 → 27.0 (velocities ranged 24–68; old threshold was meaningless)
- Whole Foods: 1.5 → 2.5 (only 2.8% at risk before)
- Regional: 1.0 → 2.0 (proportional)
- Launch benchmark: 2.0 → 4.0
- Production trend: ±10% → ±15% (48% were "Accelerating" at ±10%)

**Why:** The dataset rebuild changed velocity distributions entirely. Original thresholds were calibrated for a different dataset and produced zero at-risk classifications for 2 of 4 retailers.

**Tradeoff:** These thresholds are tuned to the synthetic Cinderhaven data. A real client deployment would need its own calibration pass.

## 2026-05-17: fillna(0) instead of dropna for zero-velocity SKUs

**Decision:** Changed shelf defense, pruning, and rationalization queries from `dropna(subset=["current_v"])` to `df["current_v"] = df["current_v"].fillna(0)`.

**Why:** `dropna` silently removed SKUs with zero scan velocity. These are exactly the SKUs that should show as "At Risk" — dropping them hid the most important signal. `fillna(0)` keeps them visible and classified correctly.

**Tradeoff:** None meaningful. Zero velocity is a real data point, not missing data.

## 2026-05-17: Scale Fly Postgres from 256MB to 1GB

**Decision:** Scaled the Fly Postgres machine from shared-cpu-1x 256MB to 1GB.

**Why:** The calibration query (correlated subqueries on stg_scan_data) OOM'd the 256MB instance. Needed headroom for analytical queries against 4000+ row scan data.

**Tradeoff:** Cost increase ~$9/mo. Can downscale once one-time analytical queries are done.

## 2026-05-15: Trend charts use base_chart_layout with yaxis autorange override

**Decision:** Reused the existing `base_chart_layout()` helper for all 3 new trend charts but overrode `yaxis.autorange = True` in each.

**Why:** `base_chart_layout` defaults to `autorange="reversed"` because it was designed for horizontal bar charts (labels top-to-bottom). Time-series charts need standard ascending y-axis. Overriding one property is simpler than creating a second layout helper.

**Tradeoff:** Each trend chart needs a 1-line override. Acceptable until there are enough time-series charts to justify a `time_series_layout()` helper.

## 2026-05-16: Mobile sidebar starts collapsed

**Decision:** Changed `dbc.Collapse(is_open=False)` for the sidebar on mobile, with a CSS override forcing it always-visible on desktop (`min-width: 768px`).

**Why:** User tested on mobile and said "idk what the sidebar is" — the full filter panel rendered above the dashboard content, pushing the actual data below the fold. Starting collapsed lets users see the dashboard immediately; the "☰ Show Filters & Navigation" button is clear enough to find when needed.

**Tradeoff:** One extra tap to access filters on mobile. Worth it — the dashboard content is what hooks a prospect, not the filter dropdowns.

## 2026-05-16: Explicit y-axis range on trend charts instead of autorange

**Decision:** Replaced `yaxis.autorange = True` with computed explicit ranges that include data traces AND reference lines (threshold, category avg).

**Why:** Plotly's autorange only considers scatter trace data, not `add_hline` shapes. With data at ~2.5–3.0, autorange set the y-axis to ~2.3–3.2, cutting off the threshold (2.00) and category avg (7.19) reference lines entirely.

**Tradeoff:** Slightly more code per trend chart (5 lines to compute range). The alternative — adding invisible traces at reference values to influence autorange — felt hackier.

## 2026-05-22: Accept mobile breakpoint divergence from design system (#13)

**Decision:** Keep the CSS mobile breakpoint at 768px instead of the Lailara Design System's 640px.

**Why:** This tool is used by retail analysts on desktop. Mobile traffic is effectively zero. Changing the breakpoint would require visually verifying all 9 decision modes at the new width — real QA work for a use case that doesn't exist.

**Revisit when:** The tool needs to support mobile or tablet use (e.g., buyers pulling it up during in-store meetings). At that point, change `@media (max-width: 767.98px)` to `639.98px` in `app/assets/style.css` and verify all decision modes at the new breakpoint.

## 2026-06-03: Velocity tool reads from dbt mart layer, not staging tables

**Decision:** All SQL queries in data.py read from mart-layer tables (dim_stores, fct_scan_data, fct_promotions, dim_products) instead of staging tables (stg_stores, stg_scan_data, stg_promotions, stg_sku_costs). search_path is public_marts first.

**Why:** Staging tables are dbt's internal implementation. The mart layer is the contracted surface — column names, types, and semantics are documented in schema.yml with tests. Reading staging directly couples the tool to dbt internals and bypasses any mart-level transformations (e.g., retailer_id → retailer_name join).

**Scope:** All SQL in app/data.py, app/validation.py, app/seed_benchmarks.py. Does NOT apply to stg_category_benchmarks (Velocity-specific local seed, not a platform table).

**Do not:** Add new queries that read stg_* or raw.* tables for shared data. If a field is missing from the mart, add it to the dbt model — do not work around by reading staging.

## 2026-06-03: stg_category_benchmarks stays local — not migrated to dbt

**Decision:** Keep stg_category_benchmarks as a Velocity-specific table created by seed_benchmarks.py, not a dbt model.

**Why:** The table contains synthetic category benchmarks — Cinderhaven's own scan velocity multiplied by hardcoded factors to approximate category averages. This is Velocity-specific seed data, not a shared platform definition. The mart dim_category_benchmarks is a different model (product-line summary aggregates). Migrating synthetic multipliers into dbt would pollute the platform with tool-specific assumptions.

**Scope:** seed_benchmarks.py creates/populates the table. data.py reads it with graceful fallback (try/except). It lives in public_staging schema by default.

**Do not:** Load this table via reload_postgres.py (disabled) or any process that overwrites platform-managed tables.

## 2026-11-17: reload_postgres.py deleted (supersedes "do not delete" below)

**Decision:** Deleted `reload_postgres.py` and its prod-guard test. Its reference copy is the git history (last at `682c333`).

**Why:** It DROP/CREATEs platform tables (`dim_products`, `stg_*`) unqualified, so on any search path it writes into the platform's schemas. No consumer writes a platform schema (Cinderhaven spec DECISIONS#u19-start, owner, 2026-11-14). Naming a schema of this repo's own was the other option; it would keep a loader nothing runs, recreating platform-shaped tables under this repo's name. The platform's dbt build owns those tables.

**Scope:** `reload_postgres.py` and `tests/test_prod_guard_wiring.py::test_reload_postgres_refuses_fly_tunnel`. `app/seed_benchmarks.py` keeps its guard and test.

## 2026-06-03: reload_postgres.py disabled with hard guard

**Decision:** Added a _guard() function that exits with a clear message before any code runs. The file body is intact but unreachable.

**Why:** The script DROP/CREATEs 7 canonical tables (dim_products, stg_stores, stg_scan_data, etc.) from a local SQLite file. If run after Dagster/dbt has updated those tables, it overwrites authoritative data. No live process depends on it — it was a legacy manual loader.

**Scope:** reload_postgres.py only. Do not delete the file (kept for reference).

**Do not:** Remove the guard or bypass it. If data needs reloading, use the Dagster/dbt pipeline.

## 2026-05-22: Accept pool.getconn() having no timeout (#32)

**Decision:** Leave `psycopg2.pool.ThreadedConnectionPool.getconn()` without a timeout. If all 10 connections are in use, the 11th caller blocks indefinitely.

**Why:** With 1 gunicorn worker and synchronous Dash callbacks, exhausting 10 connections requires 10 simultaneous in-flight queries — effectively impossible. The `statement_timeout=30000` already bounds how long any single connection is held (30s max), so even a worst-case block is self-correcting.

**Revisit when:** Scaling to multiple gunicorn workers or adding async query patterns. Multiple workers sharing the same pool makes exhaustion realistic. Fix by wrapping `getconn()` in a `threading.Timer` or switching to SQLAlchemy's pool (which has native `pool_timeout`).

## 2026-07-18: fct_scan_data must be indexed for the promo_roi bake (don't just raise the timeout)

**Decision:** The durable fix for the timing-out `promo_roi`/`category_benchmark` bake is an index on `public_marts.fct_scan_data (sku, store_id, week_ending)`, not raising `statement_timeout`.

**Why:** The bake's per-promo correlated subqueries seq-scan the unindexed 1.3M-row table. An index makes them fast, fixes the bake and any live-DB fallback, and helps other apps on the shared cinderhaven-db. Merely lifting the 30s timeout leaves a 20-60 min bake that silently re-empties physical-retailer views as data grows.

**Scope:** Any re-bake of serving views; the shared cinderhaven-db `fct_scan_data` table.

**Do not:** Ship a "fix" that only bumps the bake's statement_timeout without adding the index — it masks the fragility and will regress at the next data-size increase.

## 2026-07-31: The "56% of SKUs at risk" headline is data-real — keep it, don't tune thresholds

**Decision:** Keep the portfolio "at-risk" figure (28 of 50 SKUs = 56% at the current data snapshot). Do NOT lower the per-retailer thresholds to force the headline back into the 10–20% band documented on 2026-05-17.

**Why:** Investigation (read-only, from the baked serving views) showed the per-retailer at-risk rates are healthy and mostly inside the target band — Walmart 28%, Costco 32%, Whole Foods 8%, Kroger 22%, Sprouts 6%, Regional 8% (avg ~17%). The 56% is a **cross-retailer union**: the portfolio "Shelf Risk" count is unique SKUs at risk at ≥1 of the 6 physical retailers over 50 total SKUs, so modest per-retailer rates compound. The number is a truthful read of the synthetic dataset, not a miscalibrated threshold. Postgres/the mart layer is the source of truth; the thresholds are honest, so the number stays.

**Context:** Cinderhaven Provisions is a fictional brand on a synthetic dataset built to demonstrate the tool's decision principles — the at-risk rate reflects that seeded data, not a real portfolio in distress.

**Revisit / superseded 2026-05-17 note:** The 2026-05-17 "~10–20% at-risk" target was calibrated per-retailer on the then-dataset and still roughly holds per-retailer. It was never a target for the cross-retailer union headline.

**Do not:** Tune per-retailer thresholds to make the aggregate headline look smaller. If the cross-retailer union reads as alarming, clarify the label ("flagged at ≥1 of 6 retailers"), don't move the thresholds.

## 2026-07-31: Fix baked-served numbers by recomputing on load, not only at the source

**Decision:** When a calculation bug affects a data function that serves a baked JSON snapshot (`_load_baked_df` / `_load_baked_json` short-circuit), the fix must make the *served* path correct — either recompute the affected columns on load from the baked raw inputs, or explicitly require a re-bake. A source-only SQL/calc fix that leaves the frozen snapshot untouched is not a fix; it's invisible in production.

**Why:** The app serves pre-computed baked views by default; live queries are only a filtered/cold-cache fallback. A snapshot computed with buggy logic stays buggy until re-baked, and re-baking currently times out without the fct_scan_data index (SSOT, out of scope). Recompute-on-load corrected the promo dollar totals and the portfolio at-risk revenue with no re-bake and no SSOT change (see the promo `duration_weeks` and `_shelf_risk_breakdown` commits, 2026-07-31).

**Scope:** Any bug fix to a data function whose result the UI displays and which has a baked short-circuit — promo_roi, portfolio_summary, shelf_defense, production, rationalization, pruning, pricing, launch, category benchmarks.

**Do not:** Ship a calc/SQL-only fix for a baked-served surface and call it done because the pure-calc test is green — the test proves nothing about the served snapshot. Verify against the live/deployed view or the baked JSON, not just the unit test.

## 2026-08-05: Kroger wholesale/trade gap → disclosed config proxy, NOT a platform schema change

**Decision (Shawn, ratified):** `dim_products` carries no Kroger-specific
wholesale/trade columns. Resolve this with the **disclosed-proxy convention**
already used by product-data-health-audit — never by changing the platform
schema.

- **Pattern to copy:** PDHA `R/02_build_frames.R` + `engagement.demo.yml`. A
  retailer with no per-SKU rate column falls back to a proxy retailer's rate,
  named in `engagement.yml`:
  ```yaml
  rates:
    trade_spend_proxy:
      Kroger: "Regional Group"   # item master carries no trade_spend_pct_kroger
  ```
  The proxy is **config-driven**, defaults to `"Regional Group"` (so the demo is
  unchanged), and is **disclosed on the output wherever the proxied number
  appears** — never silently substituted.

- **Why not change the schema:** adding Kroger wholesale/trade columns to
  `dim_products` is an A7 **platform** work item, not engagement-program scope.
  It would ripple into `canonical_values`, the drift-token set, and every golden
  across the portfolio. Out of scope here; do not relitigate.

- **Where it applies:** retail-velocity's current demo computes margin from
  per-SKU COGS (`dim_products.cogs_per_unit` / `margin_per_unit`), so **no
  current code path needs the proxy** — building one now would be a speculative
  abstraction. The proxy is to be wired into the **client-mode intake build**
  (the deferred pure-intake pass) at the point per-retailer trade rates enter,
  following the PDHA implementation above, with the disclosure line on any
  Kroger figure it drives.

## 2026-11-30 — The category benchmark is seeded by every deploy, not by hand

**Decision:** `fly.toml`'s `release_command` runs `app/seed_benchmarks.py` with the app's own `DATABASE_URL` secret. The seed is one idempotent transaction: rows that differ are written, rows that should not be there are deleted, and a second run changes nothing. If the platform's marts give no rows, it changes nothing. `ALLOW_PROD_DB=1` is set for that one process only, never in `[env]`.

**Why (owner, 2026-11-30):** A manual seed needs a production password the owner should not handle. The app already holds its database secret on Fly, so merging the branch restores the benchmark with no owner step. A failed seed fails the release, so the previous version keeps serving.

**Found while building it:** Production had no `stg_category_benchmarks` before the U19a move either (the platform reader's read of 2026-11-17), so the empty benchmark predates the move. The baked `data/baked_views/category_benchmark__*.json` files hold zero rows too. The seed restores the live, product-line-filtered paths (`production.py`, `shelf_defense.py`). The portfolio view (`portfolio_health.py`) reads the baked file and stays empty until the views are re-baked.

**Tests:** `tests/test_seed_on_deploy.py` (marker `db`, excluded from CI) runs fly.toml's exact `release_command` against a scratch database. It checks an empty schema → table owned by the app's login, a second deploy that rewrites no row (same xmin), a changed warehouse that updates only what changed, and an empty warehouse that wipes nothing. Dropping the "only if different" clause fails two of them.

## 2026-11-30 — An empty baked category benchmark falls through to the live table; the bake never reads its own output

**Decision:** `get_category_benchmark` serves a baked file only when it has rows. An empty one falls through to the live query, which reads the table every deploy now seeds. `scripts/bake_views.py` points `data._BAKED_DIR` at a missing folder before baking, so a rebake computes from the warehouse.

**Why:** All nine `category_benchmark__*.json` files were baked with zero rows and served ahead of the database. Their shape (`product_line`, `cinderhaven_avg` only) is the function's early return when Cinderhaven's own eight-week scan query is empty. And because `data.py` serves a baked file first when one exists, `bake_views.py` copied the empty files forward on every rebake. Rebaking in production needs a database credential. The deploy already holds one, so the fix ships with the deploy (owner, 2026-11-30: no manual step with a password). Rebaking from inside the app machine was refused by this session's permission check.

**Not fixed, found:** Seven other baked files are empty. `pricing__` and `promo_roi__` for DTC, KeHE and UNFI may be truly empty, since those channels run no store promotions. `launch_data.json` being empty is suspicious. All seven are left as they are.

**Tests:** `tests/test_category_benchmark_bake.py` covers four cases: an empty bake reaches the live query, a non-empty bake is served without the database, no bake reaches the live query, and the bake script bypasses the baked folder before it bakes. Dropping the emptiness check fails the first test.

## 2026-11-30 — `launch_data.json` is empty because nothing launched; no fix

**Decision:** The empty `launch_data.json` stays empty, and `get_launch_data` keeps serving it.

**Why:** The launch view lists SKUs whose first `authorized_date` falls within 364 days of the latest week (2025-12-27). The platform's canonical record says the whole distribution book was authorized at t0 in 2023, with none in 2024. The 49 authorizations in 2025 are Void Finder inserts for existing SKUs, not new ones (CINDERHAVEN_CANONICAL.md, Authorizations). So no SKU's first authorization falls in the window, and the live query would also return nothing. The page already says so: "No SKUs have launched in the last 52 weeks." Falling through to the live query would add a database round trip for the same answer. The category-benchmark fix was different, because there the bake was stale and the live table now has rows.

**Verified live, 2026-11-30, after `152d5d1` deployed:** the portfolio overview at velocity.lailarallc.com shows "vs. Category Avg −11.8%", and Launch Health shows "None to track".

## 2026-12-03: Headline, labels and caveats (owner)

**Decisions (owner):** The headline reads "28 of 50 SKUs are below a threshold at one or more retailers", with counts per retailer. The $11,864 stays at wholesale and the page states both windows (8-week count, 13-week dollars). Thresholds are our settings; commit 2a35da8 says "industry" but names no source, so none is cited. The "vs. Category Avg" figure is gone from every view. Retailer labels come from Void Finder main (`reference/retailer_display_labels.json`). Five results are described, not fixed: Promo ROI, Pricing Power, Rationalization, Production, zero-sale weeks.

**Calls made here, for review:**
- "vs. Category Avg" sat in Portfolio, Shelf Defense (card, sentence, two chart lines) and Production. All rest on the same made-up factors, so all were removed. The deploy still seeds the table.
- The same A/B/C key mistake was in the Data Quality tier check, so it was fixed with Expansion. Data Quality goes from 11 to 12 of 13.
- Expansion snapshots are rescored on load, not rebaked.

**Found, then fixed on the owner's word (2026-12-03):**
- The baked production forecast uses an older seasonal window: the page showed 20,931 cases. The seven production files and the portfolio figure were refreshed from the live database: 20,307. Only the forecast columns moved. The sum is exactly 20,306.5, so one rounding rule (`calcs.sum_cases`) now serves every page.
- Production with a product line picked fails: a "%" inside a SQL comment in `get_production_data` was read as a placeholder. Fixed, with a test that binds every product line in every filtered view.

## 2026-12-03: Phone layout, and no real retailer names in page data

- Real names were still sent to the browser as dropdown values, in a Promo store and in a Data Quality message. The browser now gets codes (`retailer_labels.code`); callbacks turn them back with `real`.
- Tests for this must load the real page and assert it did: the first Promo test passed on an error page and proved nothing.
- Phones: bar labels sit above bars (`assets/phone_charts.js`, display only). Other charts scroll sideways, per the design system.
- `dcc.Tabs` replaces `dbc.Tabs`, whose labels are blank on Dash 3.
- Do not return `pdf.output()` directly: fpdf2 gives a bytearray and `dcc.send_bytes` rejects it.

## 2026-12-03: How to prove no real name reaches a visitor

- **Why:** Text checks said 0 while 73 names sat in hidden data.
- **Scope:** Any check or test for real retailer or distributor names in this tool.
- **Do not:** call the site clean from page text alone. Search the raw `/_dash-layout` and `/_dash-update-component` responses for all ten views and every retailer choice, plus the text of the Excel and PDF files. Do not put a real name in a dropdown value, a `dcc.Store` or an error message; use `retailer_labels.code` or `scrub`.

## 2026-12-07: Errors go to the log; the page shows a fixed message

- **Why:** psycopg2 errors carry SQL, host, port, user and database names, and a crafted Dash POST can trigger one. 13 error cards and 9 Data Quality checks printed them.
- **Scope:** every `error_card` call (app/callbacks.py, all 11 app/decisions/*.py modes) and every check in app/validation.py.
- **Do not:** put `{exc}`, `{e}`, `str(exc)` or `str(e)` in page text anywhere in app/ (prod_guard.py is CLI-only and exempt). Pass `exc=exc` to `error_card`; use `_failed(exc)` in validation. `tests/test_errors_stay_in_the_log.py` bans the pattern.

## 2026-12-07: Third-party actions pin to a tagged release's commit, not a branch

- **Why:** fly-deploy ran `superfly/flyctl-actions/setup-flyctl@master` in the job holding the org-wide FLY_API_TOKEN, and master moved the day of the review. Pinned to tag 1.6's commit rather than master's tip: master was 3 commits ahead (CODEOWNERS/dependabot only) and hours old.
- **Scope:** `uses:` lines in .github/workflows/*.yml that are not `actions/*`. All four workflows set `permissions: contents: read`; none writes to the repo.
- **Do not:** use `@master`/`@main` for a third-party action. To upgrade, pin the new tag's full SHA with the tag in a comment.

## 2026-12-07: Weekly demand cards use sum_cases, like the 4-week card

- **Why:** `int()` dropped decimals (8,134.87 -> 8,134; Kroger 1,654.99 -> 1,654) while the card beside it rounded half up. Display only: no stored figure, baked file or headline changes.
- **Scope:** both weekly cards in app/decisions/production.py (units and cases).

## 2026-12-08: History scan findings are placeholders; `postgres:REDACTED@` removed from history anyway

- **Why:** the 2026-12-07 pass called a437fd2's `scripts/bake_views.py:24` a real password. It is the literal placeholder `REDACTED` (`postgres:REDACTED@localhost`), the same text that sits in 9 other public Cinderhaven repos. The owner's login test failed because it is not a password. A gitleaks scan of all 10 repos' full history (2026-12-08) found no real secret: 0 findings in 9, and 23 in product-data-health-audit that are reactable `dataKey` hashes, not keys.
- **Owner ruling, same day:** remove it from history anyway; a reader of public history should not see a credential-shaped string. `git filter-repo --replace-text` turned `postgres:REDACTED@` into `postgres@` in every commit of the 10 public repos, force-pushed with leases (this repo's main protection lifted for the push, then restored). Every changed line was the swap; this repo's tip tree did not change. Backup bundles: `~/history-rewrite-backups-2026-12-08`. GitHub keeps old commits reachable by SHA until GitHub Support purges them.
- **Scope:** the five remaining gitleaks findings here (defaults `postgres` and `user:pass`), listed by fingerprint in `.gitleaksignore` so a full-history scan is clean and a new finding stands out.
- **Do not:** call a scanner hit a real secret, or plan a rotation or history rewrite, before checking the matched value against placeholders (`REDACTED`, `password`, `changeme`, `<...>`) by comparison, never by printing it. Add a fingerprint to `.gitleaksignore` only once the value is proven a placeholder or dead.

## 2026-12-16: Batch improvement pass calls

- **Baked-view names are allowlisted** to `[A-Za-z0-9_-]`; anything else skips the bake and uses the parameterized SQL path. All 69 committed bake names match. Risk accepted: a future product line or SKU with `&`, `.` or an apostrophe would quietly lose its bake; add it to the pattern then.
- **Pitch-export Production rows use 2 decimals**, the same as the Production view's grid. Totals still go through `calcs.sum_cases` (DECISIONS 2026-12-07); only the per-row display changed. HANDOFF 2026-12-07 recommended 1 decimal; 2 was chosen to match the view.
- **Excel exports write strings as text** (`strings_to_formulas: False`) in both the pitch workbook and `components.excel_download_data`.
- **Headers:** nosniff and `Referrer-Policy: strict-origin-when-cross-origin` only. No X-Frame-Options or CSP until someone checks whether the page is framed anywhere and what Dash's inline scripts need.
- **Non-root Docker user deferred:** the Fly volume at `/cache` is root-owned and `data.py` writes the cache there; switching users without a deploy test could break caching.
- **Safe defaults taken for the owner (batch rule):** no change to DB roles or credentials; nothing pushed, merged or deployed; this repo deploys on push, so merging is the owner's call.

## 2026-12-18: The app keeps its one database login; a separate write login was declined

- **Decision (owner):** the live app stays on `retail_velocity_decision_tool` for both serving pages and the deploy-time seed. A read-only login for the app plus a separate write login for `release_command` was considered and declined.
- **Why:** the app was never on the superuser. Its login is a non-superuser that owns only its own schema; the one table it can write is `stg_category_benchmarks`, which every deploy re-seeds (checked live 2026-12-18). It reads the platform through `cinderhaven_reader`. A second login would add code and another secret, and would only guard against an app bug writing to its own sample-data table.
- **Scope:** the live app's `DATABASE_URL`. Closes the read-only-login item carried in HANDOFF since 2026-12-07.
- **Do not:** swap in a read-only login alone; `app/seed_benchmarks.py` would fail and stop the deploy. Reopen this if the login gains write access outside its own schema.
