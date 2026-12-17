"""Seed category benchmarking data into the Cinderhaven database.

Runs on every deploy as Fly's release_command (fly.toml), with the app's own
DATABASE_URL secret, so merging this branch restores the benchmark with no owner
step. Idempotent: one transaction computes the rows it wants, deletes rows that
should not be there, and inserts or updates only rows that differ, so a second run
changes nothing. If the platform's marts yield no rows it changes nothing and exits
0, so a transient empty warehouse never wipes the table. Locally:
python seed_benchmarks.py

Creates, in this repo's own schema retail_velocity_decision_tool (U19a: no
consumer writes a platform schema):
  - stg_category_benchmarks table with synthetic category-level velocity
    averages per retailer × week

It reads the platform's marts and writes nothing there: each product line's
market category comes from constants.CATEGORY_MAP, joined in the query, not
from a column added to public_marts.dim_products. In production the schema is
created by the platform's owner-run scripts/move_writer_tables.ps1.

The benchmark data simulates what a category management platform would
provide: the average velocity across ALL brands in a market category,
not just Cinderhaven. This gives the tool the "how do I compare?" context
that every paid retail analytics platform charges for.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg2

import prod_guard

from constants import CATEGORY_MAP


def _load_dotenv(path=Path(__file__).resolve().parent.parent / ".env"):
    """Load the repo's gitignored .env; variables already set (CI, Fly) win."""
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, val = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), val.strip().strip("'\""))


_load_dotenv()

SCHEMA = "retail_velocity_decision_tool"
TABLE = f"{SCHEMA}.stg_category_benchmarks"
# Benchmark multipliers: category average velocity relative to Cinderhaven.
# > 1.0 means the category average is higher (Cinderhaven underperforms).
# < 1.0 means Cinderhaven outperforms the category.
#
# Most mid-size brands sit below category averages because category leaders
# (Heinz, Hellmann's, etc.) pull the mean up. One category where Cinderhaven
# excels — Sauces — reflects its artisan positioning in a premium niche.

BENCHMARK_MULTIPLIERS = {
    "Sauces & Marinades":       0.92,   # Cinderhaven outperforms (niche leader)
    "Condiments & Dressings":   1.22,   # below category avg (crowded shelf)
    "Dry Grocery & Baking":     1.35,   # well below (dominated by large brands)
}

# Per-retailer adjustment: category dynamics differ by retailer.
RETAILER_ADJUSTMENTS = {
    "Walmart":     1.0,     # baseline
    "Costco":      0.85,    # club-pack velocity higher; narrows the gap
    "Whole Foods": 1.10,    # premium channel; bigger brands have less edge
    "Kroger":      1.0,     # conventional grocery, similar to Walmart
    "Sprouts":     1.08,    # specialty natural, similar to Whole Foods
}


def main() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("ERROR: DATABASE_URL not set. Export it or add to .env.")
        sys.exit(1)

    prod_guard.check(url)  # refuses a fly tunnel to production
    lines_by_category: dict[str, list[str]] = {}
    for product_line, category in CATEGORY_MAP.items():
        lines_by_category.setdefault(category, []).append(product_line)

    conn = psycopg2.connect(url, options="-c search_path=public_marts,public_staging,raw,public")
    try:
        with conn, conn.cursor() as cur:  # one transaction: committed on success, rolled back on any error
            cur.execute("SELECT current_user")
            print(f"Seeding {TABLE} as {cur.fetchone()[0]}")  # the login name only
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (SCHEMA,))
            if cur.fetchone() is None:
                # Only a missing schema is made here: Postgres tests the
                # database privilege before IF NOT EXISTS.
                cur.execute(f"CREATE SCHEMA {SCHEMA}")
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {TABLE} (
                    category     TEXT    NOT NULL,
                    retailer     TEXT    NOT NULL,
                    week_ending  DATE    NOT NULL,
                    avg_velocity NUMERIC(10, 4) NOT NULL,
                    PRIMARY KEY (category, retailer, week_ending)
                )
            """)
            cur.execute(f"CREATE TEMP TABLE want (LIKE {TABLE} INCLUDING ALL) ON COMMIT DROP")

            cur.execute("SELECT DISTINCT s.retailer FROM dim_stores s")
            retailers = [r[0] for r in cur.fetchall()]
            for category, mult in BENCHMARK_MULTIPLIERS.items():
                for retailer in retailers:
                    final_mult = mult * RETAILER_ADJUSTMENTS.get(retailer, 1.05)
                    cur.execute("""
                        INSERT INTO want (category, retailer, week_ending, avg_velocity)
                        SELECT %s, %s, d.week_ending, AVG(d.units_sold) * %s
                        FROM fct_scan_data d
                        JOIN dim_stores s ON d.store_id = s.store_id
                        JOIN dim_products pm ON d.sku = pm.sku
                        WHERE pm.product_line = ANY(%s)
                          AND s.retailer = %s
                        GROUP BY d.week_ending
                    """, (category, retailer, final_mult, lines_by_category.get(category, []), retailer))

            cur.execute("SELECT count(*) FROM want")
            wanted = cur.fetchone()[0]
            if wanted == 0:
                print(f"WARNING: the platform's marts gave no benchmark rows; {TABLE} left as it was.")
                return
            cur.execute(f"""
                DELETE FROM {TABLE} t WHERE NOT EXISTS (
                    SELECT 1 FROM want w WHERE (w.category, w.retailer, w.week_ending)
                                             = (t.category, t.retailer, t.week_ending))
            """)
            deleted = cur.rowcount
            cur.execute(f"""
                INSERT INTO {TABLE} AS t SELECT * FROM want
                ON CONFLICT (category, retailer, week_ending) DO UPDATE
                    SET avg_velocity = EXCLUDED.avg_velocity
                    WHERE t.avg_velocity IS DISTINCT FROM EXCLUDED.avg_velocity
            """)
            written = cur.rowcount
        print(f"Done. {wanted} benchmark rows wanted; {written} inserted or updated, {deleted} deleted.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
