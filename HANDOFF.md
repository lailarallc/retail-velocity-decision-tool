# Handoff — Retail Velocity Decision Tool

## OPS — Fly deploy-flake recovery (525 / "no machines")

**Signature:** live site returns HTTP **525** (Cloudflare can't reach origin) AND `fly machines list` shows **"No machines are available"** AND `fly releases` shows the latest as **failed**. This is a Fly *infra* deploy flake — the rolling replace tears down the single machine and the replacement fails to come up, leaving zero machines despite `min_machines_running = 1`. It is NOT an app crash: the failed deploy's logs stop at "Configuring firecracker" with no Python traceback.

**Recover:** re-run the deploy to recreate the machine —
`fly deploy -a retail-velocity-decision-tool --remote-only` (or `fly scale count 1`). Confirm with `curl -so /dev/null -w "%{http_code}" https://velocity.lailarallc.com/health` (want 200) and `fly machines list` (want 1 machine `started`, checks 1/1). Happened 2026-07-31 (v172 failed → recovered on v173).

## 2026-07-31 — /improve + /ce review + /ui review

**Started from:** User asked to run /improve, /ce code review, /ui review. Mid-session goal clarified: make it trustworthy for a cold CEO/CFO who grasps the purpose in <30s; Claude wrote all of this (verify, don't assume); DO NOT touch the Postgres SSOT.

**Did:** 4-agent ce review + ui-review-skill (live site) + 30s comprehension read. Fixed 16 commits, all with regression tests, 172→183 tests green, ruff clean, pre-commit secret scan clean. Confirmed the 2026-07-18 hardcoded-DB-password concern is already resolved (bake_views.py reads DATABASE_URL from env). Theme of the fixes: the tool leads with dollar figures and several were wrong (overstated at-risk headline; promo totals ~25% low; single-week promos $0; pricing mislabeling recent promos as failures). Also: Expansion crash on tied scores, pitch-export margin mislabel, seasonal double-count, pruning mislabel, UI AA contrast + on-brand dropdowns, demo-dataset labeling, and unified the duplicated at-risk classification into data._shelf_risk_breakdown.

**56% at-risk:** Investigated read-only from baked views — it's a truthful cross-retailer union (per-retailer rates 6-32%, avg ~17%). Per user: kept the number, did NOT tune thresholds, documented in DECISIONS 2026-07-31.

**State:** DEPLOYED and verified live. Pushed to main; Fly auto-deploy succeeded (33s). Live site (velocity.lailarallc.com) now matches HEAD — headline corrected $82,924→$11,864 (cross-retailer overstatement was ~7×), demo label, "cases", reconciled counts, Launch Health empty state all confirmed live. 183 tests green, tree clean.

**Next:**
1. Audit the other 3 pitch-export display mappers (`_display_shelf/_production/_launch`) for label/data mismatches — sibling of the `_display_rationalization` "Margin/Unit" fix, NOT checked this session.
2. Optional: re-run `/ui review` against live to confirm AA contrast + dropdown warnings clear.
3. Deferred perf (own decisions): Launch Health N+1 seq-scans (bites when launches exist — data.get_launch_velocity_curve), get_pricing_data correlated-EXISTS on filtered path, fct_scan_data index (SSOT — out of scope).
4. Baked promo/portfolio views recompute duration+revenue on load (no re-bake needed); seasonal boundary fix is live-path only.

---

## 2026-06-03 22:20 (wrapped)

**Started from:** Tool reading staging tables directly; reload_postgres.py could overwrite canonical platform tables.

**Did:** Disabled reload_postgres.py with hard guard. Repointed all SQL reads from stg_* to dbt mart equivalents (dim_stores, fct_scan_data, fct_promotions, dim_products). Added margin_per_unit/margin_pct to dim_products mart. Removed stg_sku_costs JOINs and Python margin re-derivation. Verified via 929 SQL comparisons against live Postgres — zero drifts.

**State:** All reads use mart layer. 164 tests passing (6 pre-existing portfolio test failures from baked-data bypass — not caused by this session). reload_postgres.py guarded. stg_category_benchmarks kept local. Baked views are empty DataFrames (scan data query windows return no rows). Pre-existing unstaged: README.md, pitch_export.py, test_canonical_regression.py.

**Next:** Investigate why baked views return empty DataFrames (scan data date coverage vs query windows). Re-bake with populated data, redeploy to Fly.io. Fix the 6 portfolio test failures (mock _load_baked_json to return None). Review unstaged README.md/pitch_export.py changes.

---

## Session ended: 2026-05-22 (wrapped)

### Status: `/improve` pass complete + `/ce:compound` documented + deployed

### What shipped this session
- **Deployed prior code review fixes** to Fly.io
- **`/improve` pass** — 3-agent deep audit focused on data reconciliation with Postgres and calculation/assumption correctness
- **17 fixes across 10 files:**
  - 5 CRITICAL: forecast rounding, promo baseline guard, pricing elasticity guard, seasonal factor hardcoding, production trend status
  - 8 IMPORTANT: promo exclusion UI transparency, pricing "Insufficient data" verdict, shelf defense null detection, regional benchmark fallback, rationalization null guard, launch classifier cleanup, 2 new validation checks
  - 4 NICE TO HAVE: portfolio health label, threshold constants, expansion "All equivalent" tier, unused import cleanup
- **3 new tests** added (163 total, all passing)
- **Return type changes:** `apply_promo_calcs` → `tuple[DataFrame, int]`, production status → row-based function

### Files changed
- `app/calcs.py` — forecast rounding, trend status, promo return type, elasticity guard, seasonal clip, launch classifier, expansion tier
- `app/constants.py` — 6 new threshold constants
- `app/data.py` — promo return type, shelf defense, regional fallback, rationalization guard, validation friendly names, removed unused import
- `app/validation.py` — 2 new data contract checks (scan grain, cost completeness)
- `app/decisions/production.py` — display rounding fix
- `app/decisions/promo_roi.py` — exclusion transparency
- `app/decisions/pricing_power.py` — "Insufficient data" verdict + styling
- `app/decisions/expansion.py` — "All equivalent" tier
- `app/decisions/portfolio_health.py` — label clarity
- `tests/` — 4 test files updated for new behavior + 3 new tests

### Tests
- 163 tests passing. No regressions.

### Known risks (carried forward)
- `fct_distribution` created via direct SQL, not dbt. Won't auto-refresh.
- Cache TTL is 24h. Persistent volume survives deploys but not TTL expiry.
- Fly machine occasionally stops unexpectedly despite `auto_stop_machines = 'off'`.

### Commits this session
- `ca7ce07` — Fix 17 data integrity and calculation correctness issues from /improve audit
- `60f1bd2` — Add Dockerfile and fly.toml for reproducible deploys
- `aa946ef` — Add solution doc for calculation correctness fixes and CLAUDE.md

### Next concrete action
1. Next `/improve` due: 2026-06-22
2. Next dep audit due: 2026-07-22
3. Threshold recalibration deferred (prior session analysis showed all thresholds below p10)

### Architecture notes
- Cache: `flask-caching` FileSystemCache at `/cache/dash` (Fly volume, 1GB)
- DB: Postgres via psycopg2, PID-aware ThreadedConnectionPool (maxconn=10)
- Deploy: `fly deploy` from local, Dockerfile builds from `app/` directory
- Tests: 163 tests across 7+ modules, CI via GitHub Actions (ruff + pytest)
- Live: https://velocity.lailarallc.com/

---

## Session ended: 2026-05-20 (prior session)

### Status: Post-Lailara DS v2 QA — 13 review findings fixed + deployed

### What shipped
- 13 bugs fixed from multi-agent code review (scoped to DS v2 migration diff)
- Key fixes: AG Grid autoHeight, pitch_export hex parsing, promo NaN guards, chart margins

### Commits
- `acd5228` — Fix 13 bugs from multi-agent code review

## 2026-07-18 22:35

**Started from:** Reported empty promo/velocity data despite ~123 reseeded promos; hypothesis was fct_/dim_ layer not rebuilt from stg_. Diagnose → fix → deploy.

**Did:** Connected to cinderhaven-db via flyctl proxy; ran diagnostics. Disproved the hypothesis — fct_promotions=123, fct_scan_data=1.3M rows, promo dates sit inside scan coverage, Regional→Regional Group mapping is correct. Found the app serves baked JSON (data/baked_views/), not the live DB. Discovered fct_scan_data has ZERO indexes → promo_roi's per-promo correlated subqueries seq-scan 97MB, exceeding the pool's 30s statement_timeout, so a fresh re-bake times out on the 5 physical retailers. Then discovered HEAD already contains the fix (commits 40c6e21 "rebake serving views" + a7f4e58 "ship baked_views into image"): populated promo_roi (walmart=22 rows etc.), latest_week=2025-12-27. The working tree I read at start was STALE (old CHP-0001 keys, empty promos, 2027-01-02); it was restored to HEAD mid-session.

**State:** Repo clean, working tree == HEAD (4754238). HEAD baked views correct/populated. DB healthy but still unindexed. Proxy stopped; temp credential file deleted. My discarded re-bake backed up in scratchpad only. SECURITY: scripts/bake_views.py:24 still has the live DB password hardcoded + committed (untouched this session). Prod-vs-HEAD deploy status NOT verified.

**Next:**
1. VERIFY DEPLOY FIRST — curl velocity.lailarallc.com / check `fly releases`. If prod lags 40c6e21/a7f4e58, the empty-data symptom is a deploy gap → `fly deploy`, not a data bug.
2. Remove hardcoded DB password from scripts/bake_views.py:24 (read DATABASE_URL from env only), rotate the Fly credential, then purge git history (filter-repo/BFG — destructive, confirm before running).
3. Optional durable fix: CREATE INDEX CONCURRENTLY ON public_marts.fct_scan_data (sku, store_id, week_ending) so future re-bakes don't time out.

## 2026-12-03 14:20 (wrapped)

**Started from:** A labels, wording and docs cleanup. It grew into fixing a crash, the saved forecast, the PDF button, the phone layout and hidden retailer names.

**Did:**
- Deployed `3b4b317` (headline, labels, caveats, Expansion factor, Production crash, forecast 20,931 to 20,307) and `424fa39` (PDF button, phone layout, no real names in page data). Each deploy changed 0 benchmark rows.
- Live text check after `424fa39`: 0 real names in all ten views for every retailer choice; forecast 20,307; the server returned real Excel and PDF files; the Promo detail chart loads.
- Tests: 288 passed, 12 skipped, 4 database tests not run.

**State:** Both commits are live. Nobody has seen the final phone layout: the last chart changes came after the last pictures reviewed. The download buttons were not clicked in a browser on the live site; the files were requested directly.

**Next:**
1. Look at Promo, Pricing and Pruning on a phone (375 wide).
2. Blog post `2026-06-26-retail-velocity-decision-tool`: still says 20,931, "nine views", the 11.8% category figure, the old headline, and that thresholds came from the data. Owner's call to edit.
3. Pruning headline reads "in 37 SKUs. across 173 stores." Fix the join.
4. Unchecked: on desktop, the Pruning and Rationalization tables sit in a box with `overflow: hidden` (`.tab-col`), so rows below the box may be out of reach.
5. Unchecked: the PDF cuts off long product names, and its text is tiny on a phone.
6. The local `retail-velocity-decision-tool` checkout is still at `5faf7bc`; pull before working there. `CLAUDE.md` says Dash 4.x but `app/requirements.txt` pins Dash 3.x.

## 2026-12-07 — Improvement pass (security + correctness), test run

**Started from:** Owner asked for one fleet improvement pass as a test. This repo was the most overdue (review due 2026-10-21). Local checkout was 8 behind origin; worked in worktree `../retail-velocity-decision-tool-improve`, branch `claude/improve-2026-12-07` from origin/main 6333ff9.

**Did:** 6 commits, 294 -> 299 tests, ruff clean, gitleaks clean on new commits. See PLAN Improvement History 2026-12-07 and DECISIONS 2026-12-07.

**State:** NOT pushed, NOT merged, NOT deployed (merging deploys to Fly; held for owner review of the test). Live site matches origin/main 6333ff9.

**Next:**
1. DONE 2026-12-08: no leaked password. a437fd2's value is the placeholder `REDACTED`; a full-history gitleaks scan of this and 9 other public repos found no real secret. No rotation. Owner had `postgres:REDACTED@` removed from history in all 10 repos anyway (force-pushed 2026-12-08; commit SHAs from 2026-06-02 on changed). See DECISIONS 2026-12-08.
2. Owner ruling: give the web app a read-only DB role, keep the write role for release_command only (credentials).
3. Pitch export Production sheet: SKUs under 0.5 cases show "0"; rows don't add to the Summary (20,301 vs 20,307); NaN case pack prints 0. Recommend 1 decimal and blank for NaN. app/pitch_export.py:102-103.
4. tests/test_health.py tests a stand-in Flask app, not run.py's /health.
5. Security, lower: allowlist retailer/product_line/SKU inputs before data calls (DoS + path hardening, app/data.py:61,72,102,150,828); security headers (after_request); non-root USER in Dockerfile; xlsxwriter strings_to_formulas=False.
6. Ruff errors outside CI scope (26: bake_views.py, reload_postgres.py, client_mode.py, export_from_postgres.py). 12 remote branches to triage. PLAN 2026-12-03 arc sits under "Out of Scope" — move it.

## 2026-12-12 — NEEDS-YOU batch

- 2026-12-12 #67: README "Quick start" no longer sends readers to the archived refactor-older-cinderhaven-projects repo for a Docker Postgres. The repo documents no other local DB setup, so the pointer and its code block are gone; one line now says the app reads the Cinderhaven Data Platform marts through `DATABASE_URL`. Branch `claude/improve-2026-12-11` (worktree `retail-velocity-decision-tool-improve-2026-12-11`), local only. Note: `.env.example` still defaults `DATABASE_URL` to localhost:5432, which on this machine can be the prod fly proxy; not changed here.

## 2026-12-16 — Batch /improve pass

**Branch / worktree:** `claude/improve-2026-12-16` at `C:\Users\mssha\projects\published\retail-velocity-decision-tool-improve-2026-12-16`. Local only: not pushed, merged or deployed.

**Did:** 8 commits. Baked-view name guard; pitch-export Production cases to 2 decimals with blank for a missing case pack; Excel formula injection off in both exporters; real /health test; nosniff + Referrer-Policy; `.env.example` DATABASE_URL blank. Tests 299 -> 307 passed (CI filter `-m "not db"`), ruff clean, gitleaks clean in history.

**Needs you:**
1. Merge `claude/improve-2026-12-16`: main deploys to Fly on push, so this needs your "merge it".
2. Read-only DB role for the web app (carried from 2026-12-07; credentials).
3. The due tracker listed this repo as overdue since May-June; PLAN already had a 2026-12-07 pass with next review 2027-01-04. Tracker row is stale.

**Next:** X-Frame-Options/CSP after checking embedding; non-root image with a deploy test; filter allowlist; 2026-12-03 open items (phone layout look, PDF long names). Local tests ran on Dash 4.2 (app pins <4); CI uses the pinned version.

## 2026-12-17 19:12

**What changed:** `app/seed_benchmarks.py` and `scripts/export_from_postgres.py` now load secrets from this repo's gitignored `.env` (PR #28).

**Why:** Secrets come from the repo's own `.env`, never from Windows variables (global CLAUDE.md, 2026-12-17). CI and live apps keep their own secrets.

**State:** This repo uses its own database login, so today's superuser rotation did not touch it; one script was proven to connect from `.env` alone.

**Next:** Nothing open from this change.

---

## 2026-12-17 23:04

**What changed:** prod_guard re-vendored to the current fleet-ops master (sha256 d0e34af6431a), PR #30.

**Why:** The old copy misread some connection forms, so a target pointing at a production tunnel could pass.

**State:** 2 copies match the master byte for byte; CI on main is green. No other file changed.

**Next:** Nothing open from this change.

---

## 2026-12-18 11:27

**What changed:** Recorded the owner's decision to keep the app's one non-superuser database login; a separate write login was declined.

**Why:** The login can write only its own benchmark table, so a second one adds code and a secret for little gain.

**State:** Docs only; no code, role or secret changed. This closes the read-only DB role item in the 2026-12-07 and 2026-12-16 entries.

**Next:** Nothing open from this change.

---

## 2026-12-20 10:43

**What changed:** Fly deploys wait for the full test suite, and setup-flyctl is pinned to 1.6

**Why:** A failing test could still reach the live app, and the deploy tool was an unpinned master (NEEDS-YOU #144).

**State:** Workflow files only; no app code or figure changed. The suite runs on this PR and again before every deploy.

**Next:** Nothing open from this change.

---

## 2026-12-22 12:05

**What changed:** dead database connections are replaced on checkout, and a failed read is never cached (PR #35, 10defad)

**Why:** The app sleeps when idle and its open database connections die. The first visit after that could show empty views, and some failed reads (category benchmarks, at-risk revenue, data-quality checks) were then cached. Same bug as production-demand-forecast.

**State:** Deployed. New tests: 10 of 10 failed on the old code; full suite 317 passed, 11 skipped. All 10 views unchanged at 1440 and 375. Wake test: suspended 61 minutes, then every view matched, and the log shows one dead connection discarded and no failed read. The app's own database login, and how it is read, are unchanged.

**Next:** Nothing open from this change.

---
