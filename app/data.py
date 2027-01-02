"""Cinderhaven Velocity Tool -- data layer.

Serves pre-baked JSON artifacts from data/baked_views/ by default.
Postgres is only queried as a fallback when a baked view is missing
(development) or when the bake script refreshes data at deploy time.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from io import StringIO
from pathlib import Path

import pandas as pd
import psycopg2
from flask_caching import Cache

from calcs import (
    apply_pricing_calcs,
    apply_production_calcs,
    apply_promo_calcs,
    classify_launch,
    classify_shelf_status,
    promo_duration_weeks,
    sum_cases,
)
from constants import (
    ALL_PHYSICAL_OR_AGG,
    CATEGORY_MAP,
    LAUNCH_BENCHMARK,
    PHYSICAL_RETAILERS,
    REGIONAL_CHAINS,
    RETAILER_THRESHOLDS,
    VOLUME_TIER_MULT,
)
from db import get_conn

log = logging.getLogger("warm_cache")

# ============================================================
# Baked-data layer — reads from data/baked_views/ JSON artifacts
# ============================================================

_BAKED_DIR = Path(__file__).resolve().parent.parent / "data" / "baked_views"


def _baked_key(prefix: str, *args: str) -> str:
    """Build a baked-view filename from a prefix and optional arguments."""
    parts = [prefix]
    for a in args:
        if a is not None:
            parts.append(str(a).lower().replace(" ", "_"))
    return "__".join(parts)


_BAKED_NAME = re.compile(r"[A-Za-z0-9_-]+")


def _baked_path(name: str) -> Path | None:
    """Path of a baked view, or None when the name could leave _BAKED_DIR.

    Names are built from filter values a visitor can post (product line,
    retailer, SKU), so anything outside [A-Za-z0-9_-] skips the bake and
    falls through to the parameterized SQL path.
    """
    if not _BAKED_NAME.fullmatch(name):
        return None
    return _BAKED_DIR / f"{name}.json"


def _load_baked_df(name: str) -> pd.DataFrame | None:
    """Load a baked DataFrame (split-orient JSON). Returns None if missing."""
    path = _baked_path(name)
    if path is None or not path.exists():
        return None
    try:
        return pd.read_json(StringIO(path.read_text(encoding="utf-8")), orient="split")
    except Exception:
        return None


def _load_baked_json(name: str):
    """Load a baked dict/list. Returns None if missing."""
    path = _baked_path(name)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

# ============================================================
# Cache setup (FileSystemCache, 24-hour default)
# ============================================================

_CACHE_DIR = "/cache/dash" if os.path.isdir("/cache") else "/tmp/dash-cache"

cache = Cache(config={
    "CACHE_TYPE": "FileSystemCache",
    "CACHE_DIR": _CACHE_DIR,
    "CACHE_DEFAULT_TIMEOUT": 86400,
})


def init_cache(app) -> None:
    """Bind the cache to a Flask/Dash server instance."""
    cache.init_app(app)


# Cache filters. Caching a failed read would serve it for the whole TTL, so
# each one refuses it and the next call retries.

def _has_data(result) -> bool:
    """False for an empty result, or a frame whose read partly failed."""
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, pd.DataFrame):
        return not result.empty and not result.attrs.get("read_failed")
    return bool(result)


def _has_risk_revenue(summary: dict) -> bool:
    """False when the at-risk revenue is 0: unavailable, or a cheap true zero."""
    return bool(summary["shelf_at_risk_revenue"])


def _has_risk_share(risk: dict) -> bool:
    return risk["share_pct"] is not None


def _checks_ran(summary: dict) -> bool:
    """False when a table count or contract check could not run. A check that
    ran and found bad data is a real answer."""
    from validation import COULD_NOT_RUN

    return (
        all(t["rows"] and t["status"] == "Pass" for t in summary["table_stats"])
        and all(c["detail"] != COULD_NOT_RUN for c in summary["check_details"])
    )


# ============================================================
# Helpers
# ============================================================

def retailer_clause(retailer: str) -> tuple[str, list]:
    """Return (sql_clause, params) for a stores-table filter on retailer."""
    if retailer == "All Retailers":
        return ("1=1", [])
    if retailer == "Regional":
        ph = ",".join("%s" for _ in REGIONAL_CHAINS)
        return (f"s.retailer IN ({ph})", list(REGIONAL_CHAINS))
    return ("s.retailer = %s", [retailer])


def promo_retailer_clause(retailer: str, column: str = "retailer") -> tuple[str, list]:
    """Return (sql_clause, params) for an fct_promotions retailer filter.

    Mirrors ``retailer_clause``: the UI label "Regional" maps to the
    underlying chain names in ``REGIONAL_CHAINS`` (e.g. "Regional Group").
    Without this mapping a literal ``retailer = 'Regional'`` matches nothing
    and Regional promotions are silently dropped from Promo ROI, Pricing
    Power, and the promo SKU list.
    """
    if retailer == "All Retailers":
        return ("1=1", [])
    if retailer == "Regional":
        ph = ",".join("%s" for _ in REGIONAL_CHAINS)
        return (f"{column} IN ({ph})", list(REGIONAL_CHAINS))
    return (f"{column} = %s", [retailer])


# ============================================================
# Utility lookups
# ============================================================

@cache.memoize(timeout=3600, response_filter=_has_data)
def get_product_lines() -> list[str]:
    baked = _load_baked_json("product_lines")
    if baked is not None:
        return baked
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT product_line FROM dim_products ORDER BY product_line"
        )
        return [r[0] for r in cur.fetchall()]


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_skus_for_line(product_line: str) -> list[tuple[str, str]]:
    """Return [(sku, product_name), ...] for one product line."""
    safe = product_line.lower().replace(" ", "_")
    baked = _load_baked_json(f"skus__{safe}")
    if baked is not None:
        return [tuple(r) for r in baked]
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT sku, product_name FROM dim_products "
            "WHERE product_line = %s ORDER BY sku",
            (product_line,),
        )
        return cur.fetchall()


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_sku_meta(sku: str) -> tuple[str, str] | None:
    """Return (product_name, product_line) for a SKU, or None."""
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT product_name, product_line FROM dim_products WHERE sku = %s",
            (sku,),
        )
        return cur.fetchone()


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_latest_week() -> str:
    baked = _load_baked_json("latest_week")
    if baked is not None:
        return baked
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(week_ending) FROM fct_scan_data")
        result = cur.fetchone()[0]
        if result is None:
            raise RuntimeError("fct_scan_data is empty — no week_ending data")
        return result


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_promo_skus(retailer: str) -> list[str]:
    promo_sql, promo_params = promo_retailer_clause(retailer)
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT DISTINCT sku FROM fct_promotions WHERE {promo_sql} ORDER BY sku",  # noqa: S608
            tuple(promo_params),
        )
        return [r[0] for r in cur.fetchall()]


# ============================================================
# Portfolio-level aggregation
# ============================================================

def _shelf_risk_breakdown() -> tuple[set[str], set[str], float, bool]:
    """At-risk SKUs, warning SKUs, weekly wholesale revenue at risk, and
    whether that revenue figure is complete.

    Single source for both the portfolio-summary counts and the dollarized
    landing-page headline, so the headline SKU count and the risk card can't
    drift apart. Revenue is scoped to the retailer where each SKU is at risk
    (a SKU below threshold only at a small retailer contributes only that
    retailer's revenue, not its cross-retailer total).

    ``revenue_complete`` is False when a retailer had at-risk SKUs but its
    rationalization view was unavailable — the count is still right, but the
    dollar figure is an undercount and must not be presented as a headline.
    (An at-risk SKU merely absent from a *loaded* rationalization view is not
    an undercount: no scans in the 13-week window means its weekly revenue at
    that retailer genuinely rounds to zero.)
    """
    at_risk: set[str] = set()
    warning: set[str] = set()
    revenue = 0.0
    revenue_complete = True
    for ret in PHYSICAL_RETAILERS:
        shelf = get_shelf_defense_data(ret, None)
        if shelf.empty:
            continue
        shelf = classify_shelf_status(shelf, RETAILER_THRESHOLDS.get(ret, 2.0))
        ret_at_risk = set(shelf.loc[shelf["status"] == "At Risk", "sku"])
        warning |= set(shelf.loc[shelf["status"] == "Warning", "sku"])
        if not ret_at_risk:
            continue
        at_risk |= ret_at_risk
        rat = get_rationalization_data(ret, None)
        if rat.empty or not {"revenue_per_sw", "doors"}.issubset(rat.columns):
            log.warning(
                "shelf-risk breakdown: no rationalization data for %s "
                "(%d at-risk SKUs); revenue is incomplete and the dollarized "
                "headline will be suppressed",
                ret, len(ret_at_risk),
            )
            revenue_complete = False
            continue
        rows = rat[rat["sku"].isin(ret_at_risk)]
        revenue += float((rows["revenue_per_sw"] * rows["doors"]).sum())
    warning -= at_risk
    return at_risk, warning, revenue, revenue_complete


@cache.memoize(timeout=3600, response_filter=_has_risk_share)
def get_shelf_risk_by_retailer() -> dict:
    """What the headline adds up: SKUs below threshold at each retailer, and
    their share of weekly wholesale sales across the physical retailers.

    ``share_pct`` is None when a retailer's sales are unavailable.
    """
    counts: list[tuple[str, int, int]] = []
    below = total = 0.0
    complete = True
    for ret in PHYSICAL_RETAILERS:
        shelf = get_shelf_defense_data(ret, None)
        if shelf.empty:
            complete = False
            continue
        shelf = classify_shelf_status(shelf, RETAILER_THRESHOLDS.get(ret, 2.0))
        risk = set(shelf.loc[shelf["status"] == "At Risk", "sku"])
        counts.append((ret, len(risk), len(shelf)))
        rat = get_rationalization_data(ret, None)
        if rat.empty or not {"revenue_per_sw", "doors"}.issubset(rat.columns):
            complete = False
            continue
        weekly = rat["revenue_per_sw"] * rat["doors"]
        total += float(weekly.sum())
        below += float(weekly[rat["sku"].isin(risk)].sum())
    return {
        "counts": counts,
        "share_pct": below / total * 100 if complete and total else None,
    }


@cache.memoize(timeout=3600, response_filter=_has_risk_revenue)
def get_portfolio_summary() -> dict:
    """Aggregate portfolio-wide metrics by composing decision-mode queries.

    Returns a flat dict with counts, totals, and status distributions
    suitable for the portfolio health landing page.

    Serves from baked JSON if available.
    """
    baked = _load_baked_json("portfolio_summary")
    if baked is not None and "shelf_at_risk_revenue" not in baked:
        # Older snapshot predates the dollarized headline; derive the revenue
        # without a re-bake so the landing page has one consistent source.
        # Serve 0 when the figure is incomplete — the landing page then falls
        # back to the count-only headline instead of showing an undercount.
        try:
            _, _, _rev, _rev_complete = _shelf_risk_breakdown()
            baked["shelf_at_risk_revenue"] = int(round(_rev)) if _rev_complete else 0
        except Exception:
            baked["shelf_at_risk_revenue"] = 0
    if baked is not None:
        return baked
    latest = get_latest_week()

    # -- Total physical doors across all retailers --
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM dim_stores")
        total_doors = cur.fetchone()[0]

    # -- Production: active SKUs + trend distribution --
    prod = get_production_data("All Retailers", None)
    total_skus = len(prod)
    prod_accel = int((prod["status"] == "Accelerating").sum())
    prod_decel = int((prod["status"] == "Decelerating").sum())
    prod_stable = total_skus - prod_accel - prod_decel
    weekly_units = int(prod["weekly_units"].sum())
    forecast_4w_cases = sum_cases(prod["forecast_4w_cases"])

    # -- Shelf risk: per-retailer classification, count unique at-risk SKUs,
    #    and the weekly revenue at risk (single source for the headline too) --
    at_risk_skus, warning_skus, shelf_at_risk_revenue, revenue_complete = (
        _shelf_risk_breakdown()
    )

    # -- Launch health --
    launches = get_launch_data()
    n_launches = len(launches)
    launch_on_track = 0
    launch_failing = 0
    launch_attention = 0
    if not launches.empty:
        launch_thr = LAUNCH_BENCHMARK
        launches["_status"] = launches.apply(
            lambda r: classify_launch(r, launch_thr), axis=1,
        )
        launch_on_track = int((launches["_status"] == "On Track").sum())
        launch_failing = int((launches["_status"] == "Failing").sum())
        launch_attention = int((launches["_status"] == "Needs Attention").sum())

    # -- Rationalization: total weekly margin --
    rat = get_rationalization_data("All Retailers", None)
    total_weekly_margin = (
        int(rat["weekly_total_margin"].sum()) if not rat.empty else 0
    )

    return {
        "latest_week": latest,
        "total_skus": total_skus,
        "total_retailers": len(PHYSICAL_RETAILERS),
        "total_doors": total_doors,
        "total_product_lines": len(get_product_lines()),
        "weekly_units": weekly_units,
        "forecast_4w_cases": forecast_4w_cases,
        "shelf_at_risk": len(at_risk_skus),
        "shelf_warning": len(warning_skus),
        # 0 when incomplete: the landing page falls back to the count-only
        # headline rather than presenting an undercounted dollar figure.
        "shelf_at_risk_revenue": (
            int(round(shelf_at_risk_revenue)) if revenue_complete else 0
        ),
        "prod_accelerating": prod_accel,
        "prod_decelerating": prod_decel,
        "prod_stable": prod_stable,
        "launches_total": n_launches,
        "launches_on_track": launch_on_track,
        "launches_failing": launch_failing,
        "launches_attention": launch_attention,
        "total_weekly_margin": total_weekly_margin,
    }


# ============================================================
# Time-series data for trend charts
# ============================================================

@cache.memoize(timeout=3600, response_filter=_has_data)
def get_weekly_velocity_trend(
    retailer: str, skus: list[str], weeks: int = 12,
) -> pd.DataFrame:
    """Weekly avg velocity per SKU over the last *weeks* weeks.

    Returns columns: sku, product_name, week_ending, avg_velocity.
    """
    if not skus:
        return pd.DataFrame()
    skus = sorted(skus)
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()
    ph = ",".join(["%s"] * len(skus))
    sql = f"""
        WITH ret_stores AS (
            SELECT store_id FROM dim_stores s
            WHERE {ret_sql}
        )
        SELECT d.sku, pm.product_name, d.week_ending,
               AVG(d.units_sold) AS avg_velocity
        FROM fct_scan_data d
        JOIN ret_stores rs ON d.store_id = rs.store_id
        JOIN dim_products pm ON d.sku = pm.sku
        WHERE d.sku IN ({ph})
          AND d.week_ending > (%s::date - interval '{int(weeks * 7)} days')::date
        GROUP BY d.sku, pm.product_name, d.week_ending
        ORDER BY d.week_ending, d.sku
    """
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=ret_params + skus + [latest])


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_weekly_total_units(retailer: str, weeks: int = 12) -> pd.DataFrame:
    """Total units per week across all SKUs for a retailer scope.

    Returns columns: week_ending, total_units.
    """
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()
    sql = f"""
        WITH ret_stores AS (
            SELECT store_id FROM dim_stores s
            WHERE {ret_sql}
        )
        SELECT d.week_ending, SUM(d.units_sold) AS total_units
        FROM fct_scan_data d
        JOIN ret_stores rs ON d.store_id = rs.store_id
        WHERE d.week_ending > (%s::date - interval '{int(weeks * 7)} days')::date
        GROUP BY d.week_ending
        ORDER BY d.week_ending
    """
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=ret_params + [latest])


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_launch_velocity_curve(sku: str) -> pd.DataFrame:
    """Weekly avg velocity since launch for a single SKU (physical stores).

    Returns columns: week_ending, avg_velocity, weeks_since_launch.
    """
    sql = """
        WITH launch AS (
            SELECT MIN(authorized_date) AS launch_date
            FROM fct_distribution WHERE sku = %s
        ),
        phys_stores AS (
            SELECT store_id FROM dim_stores
        )
        SELECT sd.week_ending,
               AVG(sd.units_sold) AS avg_velocity,
               (sd.week_ending::date
                - (SELECT launch_date FROM launch)::date) / 7 AS weeks_since_launch
        FROM fct_scan_data sd
        JOIN phys_stores ps ON sd.store_id = ps.store_id
        WHERE sd.sku = %s
          AND sd.week_ending >= (SELECT launch_date FROM launch)
        GROUP BY sd.week_ending
        ORDER BY sd.week_ending
    """
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=[sku, sku])


# ============================================================
# Data quality summary
# ============================================================

@cache.memoize(timeout=3600, response_filter=_checks_ran)
def get_data_quality_summary() -> dict:
    """Run validation checks and gather data quality metrics.

    Returns a dict with validation results, table stats, and
    coverage metrics for the Data Quality Dashboard.
    """
    from validation import validate_data_contract

    checks = validate_data_contract()
    passed = sum(1 for ok, _ in checks.values() if ok)
    total = len(checks)

    table_stats = []
    with get_conn() as conn:
        cur = conn.cursor()

        tables = [
            ("fct_scan_data", "Scan Data", "Weekly velocity scans"),
            ("dim_stores", "Stores", "Store dimension"),
            ("dim_products", "Products", "Product + cost dimension"),
            ("fct_promotions", "Promotions", "Promotion events"),
            ("fct_distribution", "Distribution", "Store-SKU authorization"),
        ]
        for tbl, label, desc in tables:
            try:
                cur.execute(f"SELECT COUNT(*) FROM {tbl}")  # noqa: S608
                count = cur.fetchone()[0]
            except psycopg2.Error:
                count = 0
            check_key = f"table_{tbl}"
            ok = checks.get(check_key, (False, ""))[0]
            table_stats.append({
                "table": label,
                "description": desc,
                "rows": count,
                "status": "Pass" if ok else "Fail",
            })

        cur.execute(
            "SELECT MIN(week_ending)::text, MAX(week_ending)::text,"
            " COUNT(DISTINCT week_ending),"
            " COUNT(DISTINCT sku)"
            " FROM fct_scan_data"
        )
        row = cur.fetchone()
        min_date, max_date, n_weeks, n_skus = row

        cur.execute(
            "SELECT COUNT(DISTINCT store_id),"
            " COUNT(DISTINCT retailer)"
            " FROM dim_stores"
        )
        n_stores, n_retailers = cur.fetchone()

        cur.execute(
            "SELECT COUNT(*) FROM fct_scan_data WHERE units_sold IS NULL"
        )
        null_scans = cur.fetchone()[0]

        cur.execute(
            "SELECT COUNT(*) FROM fct_scan_data WHERE units_sold = 0"
        )
        zero_scans = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM fct_scan_data")
        total_scans = cur.fetchone()[0]

    check_details = []
    friendly = {
        "date_coverage": "Date Coverage",
        "case_pack_qty": "Case Pack Qty",
        "volume_tiers": "Volume Tiers",
        "retailer_names": "Retailer Names",
        "sku_cost_coverage": "SKU Cost Coverage",
        "scan_data_grain": "Scan Data Grain",
        "cost_completeness": "Cost Completeness",
        "distribution_dates": "Distribution Dates",
    }
    for name, (ok, detail) in checks.items():
        if name.startswith("table_"):
            continue
        check_details.append({
            "check": friendly.get(name, name),
            "status": "Pass" if ok else "Fail",
            "detail": detail,
        })

    return {
        "checks_passed": passed,
        "checks_total": total,
        "table_stats": table_stats,
        "check_details": check_details,
        "min_date": min_date,
        "max_date": max_date,
        "n_weeks": n_weeks,
        "n_skus": n_skus,
        "n_stores": n_stores,
        "n_retailers": n_retailers,
        "null_scans": null_scans,
        "zero_scans": zero_scans,
        "total_scans": total_scans,
    }


# ============================================================
# Decision data functions
# ============================================================

@cache.memoize(timeout=3600, response_filter=_has_data)
def get_shelf_defense_data(retailer: str, product_line: str | None) -> pd.DataFrame:
    if product_line is None:
        baked = _load_baked_df(_baked_key("shelf_defense", retailer))
        if baked is not None:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        ),
        agg AS (
            SELECT
              d.sku,
              AVG(CASE WHEN (%s::date - d.week_ending::date) < 56
                       THEN d.units_sold END) AS current_v,
              AVG(CASE WHEN (%s::date - d.week_ending::date) >= 56
                        AND (%s::date - d.week_ending::date) < 112
                       THEN d.units_sold END) AS trailing_v
            FROM fct_scan_data d
            JOIN ret_stores rs ON d.store_id = rs.store_id
            WHERE (%s::date - d.week_ending::date) < 112
            GROUP BY d.sku
        )
        SELECT pm.sku, pm.product_name, pm.product_line,
               agg.current_v, agg.trailing_v
        FROM agg JOIN dim_products pm ON agg.sku = pm.sku
        ORDER BY pm.sku
    """
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=ret_params + [latest, latest, latest, latest])
    if product_line:
        df = df[df["product_line"] == product_line]
    df["has_current_data"] = df["current_v"].notna()
    df["current_v"] = df["current_v"].fillna(0)
    return df.reset_index(drop=True)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_production_data(retailer: str, product_line: str | None) -> pd.DataFrame:
    if product_line is None:
        baked = _load_baked_df(_baked_key("production", retailer))
        if baked is not None:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        ),
        physical AS (
            SELECT d.sku,
              AVG(CASE WHEN (%s::date - d.week_ending::date) < 28
                       THEN d.units_sold END) AS phys_v_recent,
              AVG(CASE WHEN (%s::date - d.week_ending::date) >= 28
                        AND (%s::date - d.week_ending::date) < 56
                       THEN d.units_sold END) AS phys_v_prior,
              COUNT(DISTINCT CASE WHEN (%s::date - d.week_ending::date) < 28
                                   THEN d.store_id END) AS doors
            FROM fct_scan_data d
            JOIN ret_stores rs ON d.store_id = rs.store_id
            WHERE (%s::date - d.week_ending::date) < 56
            GROUP BY d.sku
        ),
        all_chan AS (
            SELECT d.sku,
              SUM(CASE WHEN (%s::date - d.week_ending::date) < 28
                       THEN d.units_sold END) AS sum_recent,
              -- Exact 52-week (364-day) aliases of the windows they scale:
              --   recent 4 weeks = days 0-27  -> year-ago alias days 364-391
              --   next 4 weeks   = days -28..-1 -> year-ago alias days 336-363
              -- Non-overlapping, 28 days each, so each catches exactly 4 weekly
              -- scans. The earlier 365-392/337-364 pair fixed the day-364
              -- double-count but sat one week too old: it pushed the year-ago
              -- peak week (w/e 2024-12-28 when latest is 2025-12-27) out of
              -- ly_current and into ly_forward, inflating the seasonal factor
              -- (about 4 pct on the portfolio forecast). No percent signs
              -- in this SQL: the driver reads one as a placeholder.
              SUM(CASE WHEN (%s::date - d.week_ending::date) BETWEEN 364 AND 391
                       THEN d.units_sold END) AS sum_ly_current,
              SUM(CASE WHEN (%s::date - d.week_ending::date) BETWEEN 336 AND 363
                       THEN d.units_sold END) AS sum_ly_forward
            FROM fct_scan_data d
            JOIN ret_stores rs ON d.store_id = rs.store_id
            WHERE (%s::date - d.week_ending::date) < 392
            GROUP BY d.sku
        )
        SELECT pm.sku, pm.product_name, pm.product_line, pm.case_pack_qty,
               COALESCE(p.doors, 0) AS doors,
               p.phys_v_recent, p.phys_v_prior,
               a.sum_recent, a.sum_ly_current, a.sum_ly_forward
        FROM all_chan a
        JOIN dim_products pm ON a.sku = pm.sku
        LEFT JOIN physical p ON a.sku = p.sku
        WHERE a.sum_recent > 0
        ORDER BY a.sum_recent DESC
    """
    params = ret_params + [latest] * 9
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=params)

    if product_line:
        df = df[df["product_line"] == product_line].reset_index(drop=True)

    df, n_defaulted = apply_production_calcs(df)
    if n_defaulted > len(df) // 2:
        logging.getLogger("data").warning(
            "Seasonal adjustment inactive for %d/%d SKUs — "
            "dataset may not span a full year",
            n_defaulted, len(df),
        )
    return df


PROMOTIONS_NOT_IN_DATA = (
    "Not in this data: what the promotions cost, the prices they cut to, and how much they lifted sales. "
    "The calendar lists each promotion and its planned discount, but no sale in this data was made at a promotion price, "
    "so a return or a price response worked out from it would be made up."
)


@cache.memoize(timeout=3600)
def promotions_are_priced() -> bool:
    """Whether any promotion in the data has a cost. Costs, price cuts and lift are in the data together or not at all
    (owner, 2027-01-01), so without one the two promotion pages say so and calculate nothing."""
    baked = _load_baked_json("promotions_priced")
    if baked is not None:
        return bool(baked)
    with get_conn() as conn:
        return bool(pd.read_sql("SELECT COUNT(promo_cost) AS n FROM fct_promotions", conn)["n"].iloc[0])


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_promo_roi_data(retailer: str, sku_filter: str | None) -> tuple[pd.DataFrame, int]:
    if sku_filter is None:
        baked = _load_baked_df(_baked_key("promo_roi", retailer))
        if baked is not None:
            # Baked snapshots were computed with the old off-by-one
            # duration_weeks (undercounted the inclusive promo window by a
            # week). Correct the duration and recompute the duration-scaled
            # dollar columns from the baked raw velocities, so served numbers
            # are right without needing a re-bake.
            if {"start_week", "end_week"}.issubset(baked.columns):
                baked = baked.copy()
                baked["duration_weeks"] = promo_duration_weeks(
                    baked["start_week"], baked["end_week"]
                )
                return apply_promo_calcs(baked)
            return baked, 0
    ret_sql, ret_params = retailer_clause(retailer)

    sku_clause = ""
    sku_params: list = []
    if sku_filter:
        sku_clause = "AND p.sku = %s"
        sku_params = [sku_filter]

    promo_where, promo_params = promo_retailer_clause(retailer, column="p.retailer")

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        ),
        promo_list AS (
            SELECT promo_id, sku,
                   p.retailer,
                   start_week, end_week,
                   -- inclusive of both endpoints: the promo-window velocity
                   -- averages week_ending BETWEEN start AND end, i.e. N+1 weeks.
                   (((end_week::date - start_week::date) / 7) + 1) AS duration_weeks,
                   discount_depth_pct, promo_type,
                   'All Stores' AS store_scope
            FROM fct_promotions p
            WHERE {promo_where} {sku_clause}
        ),
        sku_store_first_scan AS (
            SELECT sku, store_id, MIN(week_ending) AS first_scan
            FROM fct_scan_data
            GROUP BY sku, store_id
        ),
        qualified_pairs AS (
            SELECT p.promo_id, p.sku, sf.store_id
            FROM promo_list p
            JOIN sku_store_first_scan sf ON sf.sku = p.sku
            JOIN ret_stores rs ON sf.store_id = rs.store_id
            WHERE sf.first_scan <= (p.start_week::date - interval '28 days')::date
        )
        SELECT
            p.promo_id, p.sku, p.retailer, p.start_week, p.end_week,
            p.duration_weeks, p.discount_depth_pct, p.promo_type, p.store_scope,
            pm.product_name, pm.product_line, pm.wholesale_price,
            pm.cogs_per_unit, pm.margin_per_unit,
            (SELECT AVG(d.units_sold) FROM fct_scan_data d
             JOIN qualified_pairs qp ON qp.sku = d.sku AND qp.store_id = d.store_id
             WHERE qp.promo_id = p.promo_id
               AND d.week_ending BETWEEN (p.start_week::date - interval '28 days')::date
                                     AND (p.start_week::date - interval '1 days')::date
            ) AS baseline_v,
            (SELECT AVG(d.units_sold) FROM fct_scan_data d
             JOIN qualified_pairs qp ON qp.sku = d.sku AND qp.store_id = d.store_id
             WHERE qp.promo_id = p.promo_id
               AND d.week_ending BETWEEN p.start_week AND p.end_week
            ) AS promo_v,
            (SELECT AVG(d.units_sold) FROM fct_scan_data d
             JOIN qualified_pairs qp ON qp.sku = d.sku AND qp.store_id = d.store_id
             WHERE qp.promo_id = p.promo_id
               AND d.week_ending BETWEEN (p.end_week::date + interval '7 days')::date
                                     AND (p.end_week::date + interval '21 days')::date
            ) AS post_v,
            (SELECT COUNT(DISTINCT qp.store_id) FROM qualified_pairs qp
             WHERE qp.promo_id = p.promo_id
            ) AS doors
        FROM promo_list p
        JOIN dim_products pm ON p.sku = pm.sku
        ORDER BY p.start_week DESC
    """
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=ret_params + promo_params + sku_params)
    if df.empty:
        return df, 0

    return apply_promo_calcs(df)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_promo_weekly_velocity(promo_id: str, sku: str, retailer: str) -> pd.DataFrame:
    ret_sql, ret_params = retailer_clause(retailer)

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        ),
        prom AS (
            SELECT start_week, end_week FROM fct_promotions
            WHERE promo_id = %s AND sku = %s
            LIMIT 1
        )
        SELECT d.week_ending, AVG(d.units_sold) AS velocity
        FROM fct_scan_data d, prom
        WHERE d.sku = %s
          AND d.store_id IN (SELECT store_id FROM ret_stores)
          AND d.week_ending BETWEEN (prom.start_week::date - interval '28 days')::date
                                AND (prom.end_week::date + interval '28 days')::date
        GROUP BY d.week_ending ORDER BY d.week_ending
    """
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=ret_params + [promo_id, sku, sku])


def _score_expansion(df: pd.DataFrame) -> pd.DataFrame:
    """Score = peer velocity x store-volume factor, best first."""
    df = df.copy()
    df["tier_mult"] = df["volume_tier"].map(VOLUME_TIER_MULT).fillna(1.0)
    df["score"] = (df["avg_velocity"] * df["tier_mult"]).round(2)
    return df.sort_values("score", ascending=False).reset_index(drop=True)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_expansion_data(focus_sku: str, retailer: str | None) -> pd.DataFrame:
    """Stores where focus_sku is NOT authorized but same-line SKUs perform well."""
    safe_ret = (retailer or "all").lower().replace(" ", "_")
    baked = _load_baked_df(f"expansion__{safe_ret}__{focus_sku}")
    if baked is not None:
        # The committed snapshots were scored with the factor stuck at 1.0.
        # Rescore from the baked raw velocity so no re-bake is needed.
        return baked if baked.empty else _score_expansion(baked)
    latest = get_latest_week()

    ret_sql, ret_params = retailer_clause(retailer or "All Retailers")

    sql = f"""
        WITH focus AS (SELECT product_line FROM dim_products WHERE sku = %s),
        target_stores AS (
            SELECT s.store_id, s.retailer, s.region, s.state, s.volume_tier
            FROM dim_stores s
            WHERE ({ret_sql})
              AND s.store_id NOT IN (
                  SELECT store_id FROM fct_distribution
                  WHERE sku = %s
                    AND (deauthorized_date IS NULL OR deauthorized_date > %s)
              )
        ),
        peer_perf AS (
            SELECT d.store_id,
                   COUNT(DISTINCT d.sku) AS n_similar,
                   AVG(sd.units_sold) AS avg_velocity
            FROM fct_distribution d
            JOIN dim_products pm ON d.sku = pm.sku
            JOIN fct_scan_data sd ON sd.sku = d.sku AND sd.store_id = d.store_id
            WHERE pm.product_line = (SELECT product_line FROM focus)
              AND d.sku != %s
              AND (d.deauthorized_date IS NULL OR d.deauthorized_date > %s)
              AND (%s::date - sd.week_ending::date) < 56
            GROUP BY d.store_id
        )
        SELECT ts.store_id, ts.retailer, ts.region, ts.state, ts.volume_tier,
               p.n_similar, p.avg_velocity
        FROM target_stores ts
        JOIN peer_perf p ON ts.store_id = p.store_id
        ORDER BY p.avg_velocity DESC
    """
    params = [focus_sku] + ret_params + [focus_sku, latest, focus_sku, latest, latest]
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=params)
    if df.empty:
        return df

    return _score_expansion(df)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_pruning_data(retailer: str, product_line: str | None) -> pd.DataFrame:
    """Per (sku, store) currently authorized at retailer: 13-week avg velocity."""
    if product_line is None:
        baked = _load_baked_df(_baked_key("pruning", retailer))
        if baked is not None:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()

    pl_clause = "AND pm.product_line = %s" if product_line else ""
    pl_params = [product_line] if product_line else []

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id, s.retailer, s.region, s.state, s.volume_tier
            FROM dim_stores s
            WHERE {ret_sql}
        ),
        active AS (
            SELECT d.sku, d.store_id
            FROM fct_distribution d
            WHERE d.store_id IN (SELECT store_id FROM ret_stores)
              AND (d.deauthorized_date IS NULL OR d.deauthorized_date > %s)
        )
        SELECT
            a.sku, a.store_id,
            rs.retailer, rs.region, rs.state, rs.volume_tier,
            pm.product_name, pm.product_line,
            pm.wholesale_price,
            AVG(sd.units_sold) AS velocity
        FROM active a
        JOIN ret_stores rs ON a.store_id = rs.store_id
        JOIN dim_products pm ON a.sku = pm.sku
        LEFT JOIN fct_scan_data sd ON sd.sku = a.sku AND sd.store_id = a.store_id
                              AND (%s::date - sd.week_ending::date) < 91
        WHERE 1=1 {pl_clause}
        GROUP BY a.sku, a.store_id,
                 rs.retailer, rs.region, rs.state, rs.volume_tier,
                 pm.product_name, pm.product_line,
                 pm.wholesale_price
    """
    params = ret_params + [latest, latest] + pl_params
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=params)
    df["velocity"] = df["velocity"].fillna(0)
    return df.reset_index(drop=True)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_rationalization_data(retailer: str, product_line: str | None) -> pd.DataFrame:
    """Per-SKU 13-week velocity, margin, and door count at the chosen retailer."""
    if product_line is None:
        baked = _load_baked_df(_baked_key("rationalization", retailer))
        if baked is not None:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        )
        SELECT pm.sku, pm.product_name, pm.product_line,
               pm.wholesale_price, pm.cogs_per_unit, pm.margin_per_unit,
               AVG(sd.units_sold) AS velocity,
               COUNT(DISTINCT sd.store_id) AS doors
        FROM fct_scan_data sd
        JOIN ret_stores rs ON sd.store_id = rs.store_id
        JOIN dim_products pm ON sd.sku = pm.sku
        WHERE (%s::date - sd.week_ending::date) < 91
        GROUP BY pm.sku, pm.product_name, pm.product_line,
                 pm.wholesale_price, pm.cogs_per_unit, pm.margin_per_unit
    """
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=ret_params + [latest])

    if product_line:
        df = df[df["product_line"] == product_line]
    df["velocity"] = df["velocity"].fillna(0)
    df = df.reset_index(drop=True)
    if df.empty:
        return df

    df["wholesale_price"] = pd.to_numeric(df["wholesale_price"], errors="coerce")
    df["cogs_per_unit"] = pd.to_numeric(df["cogs_per_unit"], errors="coerce")
    df["margin_per_unit"] = pd.to_numeric(df["margin_per_unit"], errors="coerce")
    df["margin_per_sw"] = (df["velocity"] * df["margin_per_unit"]).round(2)
    df["revenue_per_sw"] = (df["velocity"] * df["wholesale_price"]).round(2)
    df["weekly_total_margin"] = (df["margin_per_sw"] * df["doors"]).round(0)
    return df


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_launch_data() -> pd.DataFrame:
    """One row per SKU launched in the last 52 weeks, with window averages."""
    baked = _load_baked_df("launch_data")
    if baked is not None:
        return baked
    latest = get_latest_week()

    sql = """
        WITH launches AS (
            SELECT sku, MIN(authorized_date) AS launch_date
            FROM fct_distribution
            GROUP BY sku
            HAVING MIN(authorized_date) >= (%s::date - interval '364 days')::date
        ),
        phys_stores AS (
            SELECT store_id FROM dim_stores
        )
        SELECT pm.sku, pm.product_name, pm.product_line, l.launch_date,
            AVG(CASE WHEN (sd.week_ending::date - l.launch_date::date) BETWEEN 0 AND 27
                     THEN sd.units_sold END) AS v_w14,
            AVG(CASE WHEN (sd.week_ending::date - l.launch_date::date) BETWEEN 28 AND 55
                     THEN sd.units_sold END) AS v_w58,
            AVG(CASE WHEN (sd.week_ending::date - l.launch_date::date) BETWEEN 56 AND 90
                     THEN sd.units_sold END) AS v_w913,
            AVG(CASE WHEN (sd.week_ending::date - l.launch_date::date) >= 91
                     THEN sd.units_sold END) AS v_w14plus,
            AVG(CASE WHEN (%s::date - sd.week_ending::date) < 28
                     THEN sd.units_sold END) AS v_current
        FROM fct_scan_data sd
        JOIN launches l ON sd.sku = l.sku
        JOIN phys_stores ps ON sd.store_id = ps.store_id
        JOIN dim_products pm ON sd.sku = pm.sku
        GROUP BY pm.sku, pm.product_name, pm.product_line, l.launch_date
        ORDER BY l.launch_date DESC
    """
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=[latest, latest])
    if df.empty:
        return df

    latest_d = pd.to_datetime(latest)
    launch_d = pd.to_datetime(df["launch_date"])
    df["weeks_since_launch"] = ((latest_d - launch_d).dt.days // 7).astype(int)
    return df


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_launch_weekly(sku: str) -> pd.DataFrame:
    sql = """
        WITH phys_stores AS (
            SELECT store_id FROM dim_stores
        ),
        launch AS (
            SELECT MIN(authorized_date) AS launch_date
            FROM fct_distribution WHERE sku = %s
        )
        SELECT sd.week_ending, AVG(sd.units_sold) AS velocity,
               (SELECT launch_date FROM launch) AS launch_date
        FROM fct_scan_data sd
        JOIN phys_stores ps ON sd.store_id = ps.store_id
        WHERE sd.sku = %s
          AND sd.week_ending >= (SELECT launch_date FROM launch)
        GROUP BY sd.week_ending
        ORDER BY sd.week_ending
    """
    with get_conn() as conn:
        return pd.read_sql(sql, conn, params=[sku, sku])


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_pricing_data(retailer: str, sku_filter: str | None,
                     product_line_filter: str | None) -> pd.DataFrame:
    """Per-SKU baseline / promo / post-promo velocity at one retailer."""
    if sku_filter is None and product_line_filter is None:
        baked = _load_baked_df(_baked_key("pricing", retailer))
        if baked is not None:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)

    sku_clause = ""
    sku_params: list = []
    if sku_filter:
        sku_clause = "AND sd.sku = %s"
        sku_params = [sku_filter]

    pricing_promo_where, pricing_promo_params = promo_retailer_clause(retailer)

    sql = f"""
        WITH ret_stores AS (
            SELECT s.store_id FROM dim_stores s
            WHERE {ret_sql}
        ),
        sku_promos AS (
            SELECT sku, start_week, end_week, discount_depth_pct
            FROM fct_promotions WHERE {pricing_promo_where}
        ),
        promo_window AS (
            SELECT DISTINCT sp.sku, sd.week_ending
            FROM sku_promos sp
            JOIN fct_scan_data sd ON sd.sku = sp.sku
            JOIN ret_stores rs ON sd.store_id = rs.store_id
            WHERE sd.week_ending BETWEEN sp.start_week AND sp.end_week
        ),
        post_window AS (
            SELECT DISTINCT sp.sku, sd.week_ending
            FROM sku_promos sp
            JOIN fct_scan_data sd ON sd.sku = sp.sku
            JOIN ret_stores rs ON sd.store_id = rs.store_id
            WHERE sd.week_ending BETWEEN (sp.end_week::date + interval '7 days')::date
                                     AND (sp.end_week::date + interval '28 days')::date
        ),
        metrics AS (
            SELECT sd.sku,
                AVG(CASE WHEN EXISTS (SELECT 1 FROM promo_window pw
                                       WHERE pw.sku = sd.sku AND pw.week_ending = sd.week_ending)
                         THEN sd.units_sold END) AS promo_v,
                AVG(CASE WHEN EXISTS (SELECT 1 FROM post_window pow
                                       WHERE pow.sku = sd.sku AND pow.week_ending = sd.week_ending)
                         THEN sd.units_sold END) AS post_v,
                AVG(CASE WHEN NOT EXISTS (SELECT 1 FROM promo_window pw
                                           WHERE pw.sku = sd.sku AND pw.week_ending = sd.week_ending)
                          AND NOT EXISTS (SELECT 1 FROM post_window pow
                                           WHERE pow.sku = sd.sku AND pow.week_ending = sd.week_ending)
                         THEN sd.units_sold END) AS baseline_v
            FROM fct_scan_data sd
            JOIN ret_stores rs ON sd.store_id = rs.store_id
            WHERE sd.sku IN (SELECT DISTINCT sku FROM sku_promos)
              {sku_clause}
            GROUP BY sd.sku
        ),
        discount_avg AS (
            SELECT sku, AVG(discount_depth_pct) AS avg_discount, COUNT(*) AS n_promos
            FROM sku_promos GROUP BY sku
        )
        SELECT pm.sku, pm.product_name, pm.product_line,
               m.baseline_v, m.promo_v, m.post_v,
               d.avg_discount, d.n_promos
        FROM metrics m
        JOIN dim_products pm ON m.sku = pm.sku
        JOIN discount_avg d ON m.sku = d.sku
        ORDER BY pm.sku
    """
    with get_conn() as conn:
        df = pd.read_sql(sql, conn, params=ret_params + pricing_promo_params + sku_params)
    if df.empty:
        return df
    if product_line_filter:
        df = df[df["product_line"] == product_line_filter].reset_index(drop=True)

    df = apply_pricing_calcs(df)
    if df.empty:
        return df
    df = df.sort_values("elasticity", ascending=False).reset_index(drop=True)
    return df


# ============================================================
# Category benchmark data
# ============================================================

@cache.memoize(timeout=3600, response_filter=_has_data)
def get_category_benchmark(retailer: str, product_line: str | None = None) -> pd.DataFrame:
    """Category avg velocity per product line at a retailer (last 8 weeks)."""
    if product_line is None:
        baked = _load_baked_df(_baked_key("category_benchmark", retailer))
        # An empty bake is not an answer: it was baked before the benchmark existed and would
        # hide the live table the deploy now seeds (DECISIONS 2026-11-30).
        if baked is not None and not baked.empty:
            return baked
    ret_sql, ret_params = retailer_clause(retailer)
    latest = get_latest_week()

    # Cinderhaven's 8-week avg by product line
    ch_sql = f"""
        WITH ret_stores AS (
            SELECT store_id FROM dim_stores s
            WHERE {ret_sql}
        )
        SELECT pm.product_line,
               AVG(d.units_sold) AS cinderhaven_avg
        FROM fct_scan_data d
        JOIN ret_stores rs ON d.store_id = rs.store_id
        JOIN dim_products pm ON d.sku = pm.sku
        WHERE (%s::date - d.week_ending::date) < 56
        GROUP BY pm.product_line
    """
    with get_conn() as conn:
        ch_df = pd.read_sql(ch_sql, conn, params=ret_params + [latest])

        if ch_df.empty:
            return ch_df

        # Map product_line to category
        ch_df["category"] = ch_df["product_line"].map(CATEGORY_MAP)

        # Category benchmarks (8-week avg, same connection)
        cat_sql = """
            SELECT category,
                   AVG(avg_velocity) AS category_avg
            FROM stg_category_benchmarks
            WHERE retailer = %s
              AND (%s::date - week_ending::date) < 56
            GROUP BY category
        """
        try:
            cat_df = pd.read_sql(cat_sql, conn, params=[retailer, latest])
            if cat_df.empty and retailer == "Regional":
                logging.getLogger("data").info(
                    "No Regional-specific category benchmarks; "
                    "falling back to cross-retailer average"
                )
                cat_df = pd.read_sql(
                    """
                    SELECT category,
                           AVG(avg_velocity) AS category_avg
                    FROM stg_category_benchmarks
                    WHERE (%s::date - week_ending::date) < 56
                    GROUP BY category
                    """,
                    conn,
                    params=[latest],
                )
                if not cat_df.empty:
                    cat_df["_is_global_fallback"] = True
        except psycopg2.Error:
            logging.getLogger("data").debug("stg_category_benchmarks unavailable", exc_info=True)
            cat_df = pd.DataFrame()
            ch_df.attrs["read_failed"] = True

    if cat_df.empty:
        return ch_df.assign(category_avg=pd.NA, vs_category_pct=pd.NA)

    result = ch_df.merge(cat_df, on="category", how="left")
    result["vs_category_pct"] = (
        (result["cinderhaven_avg"] - result["category_avg"])
        / result["category_avg"].replace(0, pd.NA) * 100
    ).round(1)

    if product_line:
        result = result[result["product_line"] == product_line]

    return result.reset_index(drop=True)


@cache.memoize(timeout=3600, response_filter=_has_data)
def get_category_benchmark_weekly(
    retailer: str, category: str, weeks: int = 12,
) -> pd.DataFrame:
    """Weekly category avg velocity for the trend chart overlay.

    Returns columns: week_ending, category_avg.
    """
    latest = get_latest_week()
    sql = """
        SELECT week_ending, avg_velocity AS category_avg
        FROM stg_category_benchmarks
        WHERE retailer = %s AND category = %s
          AND week_ending > (%s::date - %s * interval '1 day')::date
        ORDER BY week_ending
    """
    try:
        with get_conn() as conn:
            return pd.read_sql(sql, conn, params=[retailer, category, latest, weeks * 7])
    except psycopg2.Error:
        logging.getLogger("data").debug("category benchmark weekly unavailable", exc_info=True)
        return pd.DataFrame()


# ============================================================
# Cache warming
# ============================================================

def warm_default_view() -> None:
    """Synchronously warm the default view so the first page load has data
    immediately.  Called before the background thread."""
    try:
        get_product_lines()
        get_latest_week()
        get_shelf_defense_data("Walmart", None)
        get_portfolio_summary()
        log.info("default view warmed")
    except Exception as exc:
        log.warning("warm_default_view failed (%s) — app will serve with cold cache", type(exc).__name__)


def warm_cache() -> None:
    """Pre-call every retailer x mode combination so dropdown switches
    never hit a cold cache.  Runs in a background thread after the default
    view is already warm."""
    time.sleep(2)

    calls: list[tuple[str, object]] = [
        ("launch_data", lambda: get_launch_data()),
    ]

    for ret in PHYSICAL_RETAILERS:
        if ret != "Walmart":
            calls.append((f"shelf_defense({ret})", lambda r=ret: get_shelf_defense_data(r, None)))
        calls.append((f"pruning({ret})", lambda r=ret: get_pruning_data(r, None)))

    for ret in ["All Retailers"] + PHYSICAL_RETAILERS:
        calls.append((f"production({ret})",      lambda r=ret: get_production_data(r, None)))
        calls.append((f"rationalization({ret})", lambda r=ret: get_rationalization_data(r, None)))

    for ret in ALL_PHYSICAL_OR_AGG:
        calls.append((f"promo_roi({ret})", lambda r=ret: get_promo_roi_data(r, None)))
        calls.append((f"pricing({ret})",   lambda r=ret: get_pricing_data(r, None, None)))

    lines = get_product_lines()
    if lines:
        pairs = get_skus_for_line(lines[0])
        if pairs:
            first_sku = pairs[0][0]
            for ret in [None] + PHYSICAL_RETAILERS:
                label = ret or "All"
                calls.append((f"expansion({label})", lambda r=ret, sku=first_sku: get_expansion_data(sku, r)))

    for name, fn in calls:
        try:
            fn()
            log.info("warmed %s", name)
        except Exception:
            log.warning("warm_cache: %s failed", name, exc_info=True)

    log.info("cache fully warmed (%d entries)", len(calls))
