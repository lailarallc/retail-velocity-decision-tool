"""A failed read must not blank a view, and must never be cached.

Fly suspends the app while it is idle and the server drops its pooled
connections. The first query after a wake then fails (seen on
production-demand-forecast, 2026-12-22). Most reads here raise, but four
swallow the error and return a degraded answer that was cached for an hour.
"""

import importlib.util
import inspect
import re
from contextlib import contextmanager
from pathlib import Path

import data
import pandas as pd
import psycopg2
import pytest
from flask import Flask

# conftest stubs the "db" module; load the real one under another name.
_DB = Path(__file__).resolve().parent.parent / "app" / "db.py"
_spec = importlib.util.spec_from_file_location("real_db", _DB)
db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db)


class FakeConn:
    def __init__(self, dead=False):
        self.dead = dead
        self.autocommit = False

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, sql, params=None):
        if self.dead:
            raise psycopg2.OperationalError("server closed the connection unexpectedly")

    def fetchone(self):
        return (1,)


class FakePool:
    """Hands out idle connections first, then opens live ones, like psycopg2's."""

    def __init__(self, idle):
        self.idle, self.closed = list(idle), []

    def getconn(self):
        return self.idle.pop() if self.idle else FakeConn()

    def putconn(self, conn, close=False):
        (self.closed if close else self.idle).append(conn)


def test_get_conn_discards_dead_connections_when_the_whole_pool_is_stale(monkeypatch):
    pool = FakePool([FakeConn(dead=True) for _ in range(10)])
    monkeypatch.setattr(db, "get_pool", lambda: pool)
    with db.get_conn() as conn:
        conn.execute("SELECT 1")  # raises if a dead connection got through
    assert len(pool.closed) == 10
    assert pool.idle == [conn]


def test_get_conn_raises_when_every_new_connection_is_dead(monkeypatch):
    pool = FakePool([FakeConn(dead=True) for _ in range(50)])
    monkeypatch.setattr(db, "get_pool", lambda: pool)
    with pytest.raises(psycopg2.OperationalError):
        with db.get_conn():
            pytest.fail("yielded a dead connection")


@pytest.fixture
def cached_app():
    app = Flask(__name__)
    data.cache.init_app(app, config={"CACHE_TYPE": "SimpleCache"})
    with app.app_context():
        data.cache.clear()
        yield
        data.cache.clear()


def test_every_cached_function_has_a_filter_that_refuses_a_failed_read():
    decorators = re.findall(r"^@cache\.memoize\(.*\)$", inspect.getsource(data), re.M)
    assert decorators
    assert [d for d in decorators if "response_filter=" not in d] == []


@contextmanager
def _conn():
    yield None


def _calls_until_cached(fn, *args):
    """Call three times: a failure, then two good calls. Return the results."""
    return fn(*args), fn(*args), fn(*args)


def test_failed_weekly_benchmark_is_retried(cached_app, monkeypatch):
    good = pd.DataFrame({"week_ending": ["2025-12-27"], "category_avg": [4.0]})
    results = [psycopg2.OperationalError("gone"), good]

    def read_sql(*args, **kwargs):
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(data, "get_latest_week", lambda: "2025-12-27")
    monkeypatch.setattr(data, "get_conn", _conn)
    monkeypatch.setattr(pd, "read_sql", read_sql)
    failed, retried, cached = _calls_until_cached(
        data.get_category_benchmark_weekly, "Walmart", "Sauces")
    assert failed.empty
    assert len(retried) == len(cached) == 1


def test_failed_benchmark_join_is_retried(cached_app, monkeypatch):
    line, category = next(iter(data.CATEGORY_MAP.items()))
    ours = pd.DataFrame({"product_line": [line], "cinderhaven_avg": [5.0]})
    theirs = pd.DataFrame({"category": [category], "category_avg": [4.0]})
    results = [ours.copy(), psycopg2.OperationalError("gone"), ours.copy(), theirs]

    def read_sql(*args, **kwargs):
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(data, "get_latest_week", lambda: "2025-12-27")
    monkeypatch.setattr(data, "get_conn", _conn)
    monkeypatch.setattr(pd, "read_sql", read_sql)
    # A product line skips the baked view.
    failed, retried, cached = _calls_until_cached(data.get_category_benchmark, "Walmart", line)
    assert failed["category_avg"].isna().all()
    assert retried["category_avg"].tolist() == cached["category_avg"].tolist() == [4.0]


def test_missing_at_risk_revenue_is_retried(cached_app, monkeypatch):
    results = [psycopg2.OperationalError("gone"), (set(), set(), 1200.0, True)]

    def breakdown():
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(data, "_load_baked_json", lambda name: {"total_skus": 50})
    monkeypatch.setattr(data, "_shelf_risk_breakdown", breakdown)
    failed, retried, cached = _calls_until_cached(data.get_portfolio_summary)
    assert failed["shelf_at_risk_revenue"] == 0
    assert retried["shelf_at_risk_revenue"] == cached["shelf_at_risk_revenue"] == 1200


def test_unknown_risk_share_is_retried(cached_app, monkeypatch):
    calls = []
    shelf = pd.DataFrame({"sku": ["a", "b"], "status": ["At Risk", "Healthy"]})
    rat = pd.DataFrame({"sku": ["a", "b"], "revenue_per_sw": [1.0, 3.0], "doors": [1, 1]})

    def get_shelf(ret, line):
        calls.append(ret)
        return pd.DataFrame() if len(calls) == 1 else shelf

    monkeypatch.setattr(data, "get_shelf_defense_data", get_shelf)
    monkeypatch.setattr(data, "get_rationalization_data", lambda ret, line: rat)
    monkeypatch.setattr(data, "classify_shelf_status", lambda df, threshold: df)
    failed, retried, cached = _calls_until_cached(data.get_shelf_risk_by_retailer)
    assert failed["share_pct"] is None
    assert retried["share_pct"] == cached["share_pct"] == 25.0
    assert len(calls) == 2 * len(data.PHYSICAL_RETAILERS)


class QualityConn:
    """Answers every data-quality query; fails table counts when `dead`."""

    def __init__(self, dead):
        self.dead = dead

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.sql = sql
        if self.dead and re.fullmatch(r"SELECT COUNT\(\*\) FROM dim_stores", sql):
            raise psycopg2.OperationalError("gone")

    def fetchone(self):
        if "MIN(week_ending)" in self.sql:
            return ("2023-01-07", "2025-12-27", 156, 50)
        return (10, 10)


@pytest.mark.parametrize("failure", ["table count", "contract check"])
def test_quality_checks_that_could_not_run_are_retried(cached_app, monkeypatch, failure):
    import validation

    tables = ["fct_scan_data", "dim_stores", "dim_products", "fct_promotions", "fct_distribution"]
    runs = []

    def checks():
        runs.append(1)
        first = len(runs) == 1
        out = {f"table_{t}": (True, "10 rows") for t in tables}
        out["case_pack_qty"] = (False, "3 products with null/zero case_pack_qty")
        if first and failure == "contract check":
            out["case_pack_qty"] = (
                False, validation._failed(psycopg2.OperationalError("gone")))
        return out

    @contextmanager
    def conn():
        yield QualityConn(dead=len(runs) == 1 and failure == "table count")

    monkeypatch.setattr(validation, "validate_data_contract", checks)
    monkeypatch.setattr(data, "get_conn", conn)
    _, retried, cached = _calls_until_cached(data.get_data_quality_summary)
    # A check that ran and found bad data is a real answer, so it is cached.
    assert len(runs) == 2
    assert retried == cached
    assert all(t["rows"] == 10 for t in retried["table_stats"])


def test_empty_results_are_not_cached():
    assert not data._has_data(pd.DataFrame())
    assert not data._has_data((pd.DataFrame(), 0))
    assert not data._has_data([])
    assert not data._has_data(None)
    assert data._has_data((pd.DataFrame({"a": [1]}), 0))
    assert data._has_data("2025-12-27")
