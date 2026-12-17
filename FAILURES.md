# Failures

## 2026-05-13: Cache warming strategy — runtime warming doesn't work at scale

**What happened:** Added a background `warm_cache()` thread that runs ~60 sequential Postgres queries on worker boot. With 2 workers, this doubled to ~120 queries. The thread consumed DB connections from the same pool user requests need, causing "connection pool exhausted" errors on tab switches.

**Why it failed:** The connection pool (maxconn=4) was too small for 4 request threads + 1 warming thread. More fundamentally, runtime cache warming races against user requests — the cache isn't useful until warming finishes, but warming competes with the requests it's supposed to speed up.

**Lesson:** For a read-heavy analytics tool with infrequently-changing data, cache warming should happen BEFORE the app serves traffic (build-time or deploy-time pre-computation), not alongside it. The persistent volume was the right call; the warming strategy needs rethinking.

## 2026-05-14: Pruning query GROUP BY missing columns

**What happened:** `get_pruning_data` SELECT included `rs.retailer, rs.region, rs.state, rs.volume_tier, pm.product_name, pm.product_line, sc.wholesale_price` but the GROUP BY only had `a.sku, a.store_id`. Postgres rejected every pruning query with `GroupingError`, causing all pruning tab loads and warm_cache pruning entries to fail silently. The machine crashed repeatedly during warm_cache as a result.

**Why it failed:** When writing the SQL, the GROUP BY clause was copied from a simpler version of the query before the join columns were added to the SELECT. Postgres requires all non-aggregated SELECT columns in GROUP BY (unlike MySQL's permissive mode).

**Fix:** Added all non-aggregated columns to GROUP BY: `rs.retailer, rs.region, rs.state, rs.volume_tier, pm.product_name, pm.product_line, sc.wholesale_price`.

**Lesson:** After adding columns to a SELECT that has a GROUP BY, always verify the GROUP BY includes them. The error only surfaces at runtime against Postgres — no local lint catches it.

## 2026-05-13: Dockerfile COPY . . put modules at wrong path

**What happened:** First Fly deploy returned 502 — `ModuleNotFoundError: No module named 'callbacks'`. The Dockerfile used `COPY . .` which placed the repo root at `/app/`, so `app/run.py` was at `/app/app/run.py`. Gunicorn's `app.run:server` found the module, but bare imports like `from callbacks import ...` resolved against `/app/` (repo root) not `/app/app/` (where the Python modules live).

**Fix:** Changed to `COPY app/ .` and gunicorn module path from `app.run:server` to `run:server`.

**Lesson:** When the Dockerfile WORKDIR is `/app` and the Python code lives in `app/`, use `COPY app/ .` to flatten the contents. Don't assume `COPY . .` preserves the import paths you expect.

## 2026-05-15: SQLite-to-Postgres type mismatches (boolean and date columns)

**What happened:** After loading Cinderhaven data into Postgres via COPY, multiple queries failed. `is_aggregated_channel` loaded as BIGINT (0/1) but SQL used `= false`. Date columns (week_ending, authorized_date, etc.) loaded as TEXT, so comparisons like `text <= date` failed with type errors.

**Why it failed:** The CSV loader inferred types from the data rather than the schema. SQLite doesn't enforce column types, so the original data had no type metadata. Postgres is strict about type comparisons.

**Fix:** ALTER COLUMN TYPE for booleans (`USING col::int::boolean`) and dates (`USING col::date`) on all 6 affected columns.

**Lesson:** When migrating from SQLite to Postgres, audit every column type before running queries. SQLite's dynamic typing masks type mismatches that Postgres enforces.

## 2026-05-17: Fly Postgres OOM on analytical queries at 256MB

**What happened:** Running a calibration script with correlated subqueries (`SELECT ... WHERE (SELECT MAX(week_ending) FROM stg_scan_data)::date - week_ending::date < 28`) against ~4200 rows OOM'd the 256MB shared-cpu Postgres instance. The server closed the connection mid-query, the connection pool was corrupted, and subsequent queries also failed.

**Why it failed:** Correlated subqueries materialize intermediate results that don't fit in 256MB. The Fly shared-cpu tier has tight memory limits with no swap.

**Fix:** Scaled DB to 1GB (`fly machines update --vm-memory 1024`). Required stop/start cycle and role recovery (error → primary).

**Lesson:** Don't run ad-hoc analytical queries against the production DB at minimum memory. For one-time analysis, scale up first, run the query, then optionally scale back down.

## 2026-05-17: Mock cursor shared-index bug in validation tests

**What happened:** `test_validation.py` used separate `MagicMock(side_effect=...)` for `fetchone` and `fetchall`, each with its own internal counter through the response list. Three tests failed because the methods consumed responses out of order — `fetchone` grabbed a response meant for `fetchall` and vice versa.

**Why it failed:** The validation function interleaves `fetchone` and `fetchall` calls on the same cursor. Two independent side_effect iterators meant each method had its own position, but they needed to share one position through a single ordered response list.

**Fix:** Used a single `it = iter(responses)` shared by both methods: `cur.fetchone = MagicMock(side_effect=lambda: next(it))`.

**Lesson:** When mocking a cursor that interleaves fetchone/fetchall, use a shared iterator, not separate counters.

## 2026-05-15: Expansion mode empty state on initial load

**What happened:** Navigating to the Expansion decision mode shows an empty state ("Select a product line and focus SKU") even though "Artisan Sauces" is pre-selected as the product line. The focus SKU dropdown stays empty.

**Why it failed:** The `update_expansion_skus` callback has `prevent_initial_call=True`, so it only fires when the product line value changes. On initial load, the default value is already set but the callback never fires to populate the dependent SKU dropdown.

**Fixed:** Pre-populated SKU options server-side in `_filters_expansion()` by calling `get_skus_for_line(product_lines[0])` at layout build time (PR #9).

## 2026-05-16: Plotly autorange ignores hline/vline reference lines

**What happened:** Trend charts in Shelf Defense and Launch Health had reference lines (threshold, category avg) added via `add_hline()`, but they were invisible — the chart appeared "zoomed in too much."

**Why it failed:** `yaxis.autorange = True` only considers scatter trace data points when computing the axis range. `add_hline` draws shapes/annotations that don't participate in Plotly's autorange calculation. With data at ~2.5–3.0, the y-axis was set to ~2.3–3.2, putting the threshold (2.00) below the viewport and category avg (7.19) way above it.

**Fix:** Computed explicit y-axis range that collects all data values plus reference line values, adds 10% padding, and sets `yaxis.range` + `autorange=False`.

**Lesson:** Never rely on Plotly autorange when you have reference lines via `add_hline`/`add_vline`. Always compute the range explicitly to include them.

## 2026-06-03: Baked-view diff produced empty DataFrames — had to supplement with SQL verification

**What happened:** During the mart migration verification, both baseline and refactored bake_views.py runs produced 67 files but all DataFrame-based views were empty (0 rows). The diff script reported "18 fields compared" across 67 files — only the flat dicts (portfolio_summary) and lists (product_lines, SKU lists) had data.

**Why it failed:** The scan data in the live database has `latest_week = 2027-01-02` (synthetic future date), and the query windows (`latest_week - N days`) don't overlap with the actual scan data date range. Every velocity/margin query returns an empty result set.

**Fix:** Supplemented with direct SQL verification — compared mart columns against staging equivalents for all 50 SKUs, 640 stores, 138 promos, and 1.4M scan rows. This proved column-level parity without depending on the query windows.

**Lesson:** When verifying a refactor with a baseline diff, check that the baseline actually contains data before trusting the diff result. Empty-vs-empty always passes. Direct SQL comparisons (mart column = staging column) are more robust than end-to-end bake comparisons when the data state is sparse.

## 2026-07-18: Diagnosed the DB layer before verifying HEAD already had the fix

**What happened:** Reported symptom was empty promo/velocity data in the live app. I spent the session connecting to Postgres and re-baking views, when HEAD already contained the fix — commits `40c6e21` (rebake serving views; fix empty promo_roi) and `a7f4e58` (ship baked_views into image), with populated `promo_roi__*` (walmart=22 rows) and `latest_week`=2025-12-27. The local working tree I read at the start was STALE (old `CHP-0001` keys, empty promos, `latest_week`=2027-01-02), not HEAD.

**Why it failed:** I trusted the working-tree files as ground truth and jumped to DB diagnosis without first running `git status` / comparing the tree to HEAD, and without checking whether the live deployment matched HEAD. The global CLAUDE.md rule "verify deployment matches HEAD before debugging UI issues" is exactly this case: a symptom that HEAD's code can't produce (empty promos) is the tell for a stale tree or an undeployed prod.

**Lesson:** For any "live app shows wrong/stale data" report, FIRST: (1) `git status` + diff working tree vs HEAD, (2) check `fly releases` / curl the live asset vs HEAD. Only diagnose the data/DB layer after confirming HEAD doesn't already fix it and prod is actually on HEAD.

## 2026-07-18: Re-baking promo_roi times out — fct_scan_data has no indexes

**What happened:** Re-running `scripts/bake_views.py` from an emptied `baked_views/` produced empty views for the 5 physical retailers (Walmart, Costco, Kroger, Sprouts, Whole Foods): `canceling statement due to statement timeout`. The distributor/regional retailers (small/no promo data) baked fine.

**Why it failed:** `public_marts.fct_scan_data` (1.3M rows, 97MB) has ZERO indexes. `get_promo_roi_data` runs three correlated subqueries per promo, each joining `fct_scan_data` on `(sku, store_id)` + a `week_ending` range — with no index every subquery seq-scans the whole table. One physical retailer didn't finish in 2 minutes, far past the pool's hardcoded 30s `statement_timeout` (`app/db.py:66`).

**Lesson:** The committed baked views hide this fragility — they were baked successfully at some earlier point, but a fresh re-bake against current data volume fails. Add `CREATE INDEX CONCURRENTLY ON public_marts.fct_scan_data (sku, store_id, week_ending)` before relying on re-baking. Raising the bake timeout alone works but leaves a 20-60 min fragile bake.

## 2026-07-31: A calc-layer fix does NOT reach the CFO — the app serves baked JSON

**What happened:** Fixing the promo `duration_weeks` off-by-one, my first instinct was a one-character SQL change (`/7` → `/7 + 1`). That would have been a *no-op for what the user actually sees*: `get_promo_roi_data` (and `get_portfolio_summary`, shelf/production/etc.) short-circuit to a baked JSON snapshot (`data/baked_views/*.json`) that already contains the *post-calc* numbers. A SQL/calc fix only affects the live-query fallback (specific-SKU filters, cold cache), not the default served view.

**Why it's a trap:** The baked snapshot was computed once with the old (buggy) logic and frozen. The correct served fix requires either a re-bake (which times out without the fct_scan_data index — an SSOT change, see 2026-07-18) or **recompute-on-load**: correct the input in the baked branch and re-run the pure calc from the baked raw columns. The promo fix stores raw velocities + start/end weeks in the bake, so `apply_promo_calcs` could be re-run on load; the portfolio summary derives its new key on load when absent.

**Lesson:** Before "fixing" any number the UI shows, check whether that surface serves a baked view (`_load_baked_df` / `_load_baked_json` short-circuit at the top of the data function). If it does, a calc/SQL fix alone is invisible in production. Fix it so the served path recomputes on load from baked raw inputs, or flag that a re-bake is required. A green test on the pure calc proves nothing about what the CFO sees.

## 2026-12-03: A rename clash broke the whole Production page while tests passed

**What happened:** The first fix for the Production crash imported a helper called `total_cases` into a file that already used that name for a number. Every Production page then failed with "'int' object is not callable". All tests passed.

**Why it failed:** The tests ran the query and the math. None of them built the page.

**Lesson:** When a page changes, a test must build that page. `test_production_page_renders` now does this for every product line and All.

## 2026-12-03: A "no real names" test passed on an error page

**What happened:** The first Promo test passed even with real names put back. With no app running, the saved-results decorator raised an error, the page caught it and showed an error card, and an error card has no names in it.

**Why it failed:** The test checked that something was absent without checking that the real page had loaded.

**Lesson:** A test for absence must first assert something that only the real page contains. Then put the defect back once and watch the test fail.

## 2026-12-03: Checking only visible text missed real names in the page data

**What happened:** The first live check found 0 real names in page text and HTML and was reported as clean. Names were still in `/_dash-layout` (50, dropdown values), the Promo store (22) and a Data Quality message (1).

**Why it failed:** Dash sends most of its data in separate JSON responses, not in the page text.

**Lesson:** For "is this visible to a visitor", search the raw `/_dash-layout` and `/_dash-update-component` responses for every view and every filter choice.

## 2026-12-03: Local screenshots used the wrong Dash version

**What happened:** The first phone pictures showed blank tabs that the live site did not have. The local Python had Dash 4.2; `app/requirements.txt` pins 3.x.

**Lesson:** Build a throwaway environment from `app/requirements.txt` before taking pictures. Also check which process owns the port: an old app was still answering on 8059 and gave pictures of old code.

## 2026-12-03: Long screenshot runs looked hung

**What happened:** Full picture runs over every view took many minutes each and were repeated until the owner stopped them.

**Lesson:** Check figures as text first. Take pictures once, at the end, of the views that changed.

## 2026-12-16: Nothing failed in the batch pass

**Note:** all planned fixes landed. One near-miss: the first `/health` test rewrite imported `run.py` without patching `load_dotenv`, so a checkout with a `.env` would have loaded it into the test process. Code review caught it; fixed in the same branch.
