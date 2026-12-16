"""The /health route in app/run.py: 200 when the database answers, 503 when not.

The old test built its own Flask app with a stand-in /health, so it passed
whatever run.py did. This one imports run.py with the startup work (cache
warm-up, data-contract check) stubbed out and calls the real route.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(scope="module")
def client():
    import data
    import validation

    sys.modules.pop("run", None)
    with (
        # run.py loads the repo .env and starts Sentry when SENTRY_DSN is set;
        # neither belongs in a test process.
        patch("dotenv.load_dotenv"),
        patch.dict("os.environ", {"SENTRY_DSN": ""}),
        patch.object(data, "warm_default_view"),
        patch.object(data, "warm_cache"),
        patch.object(validation, "validate_data_contract", return_value=[]),
        patch.object(validation, "log_validation_results"),
    ):
        import run
    yield run.server.test_client()
    sys.modules.pop("run", None)


def _db_with(get_conn):
    db = MagicMock()
    db.get_conn = get_conn
    return patch.dict(sys.modules, {"db": db})


def test_health_ok_when_database_answers(client):
    @contextmanager
    def ok_conn():
        yield MagicMock()

    with _db_with(ok_conn):
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_health_503_when_database_is_down(client):
    @contextmanager
    def down_conn():
        raise ConnectionError("no route to host")
        yield  # pragma: no cover

    with _db_with(down_conn):
        resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.get_json() == {"status": "db_unavailable"}


@pytest.mark.parametrize("path", ["/health", "/no-such-page"])
def test_responses_carry_security_headers(client, path):
    resp = client.get(path)
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
