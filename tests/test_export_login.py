"""scripts/export_from_postgres.py connects only as a login it is given, never as postgres by default."""

import importlib.util
import pathlib

import psycopg2
import pytest

SCRIPT = pathlib.Path(__file__).parent.parent / "scripts" / "export_from_postgres.py"
VARS = ("DATABASE_URL", "PGUSER", "POSTGRES_PASSWORD", "PGHOST", "PGPORT", "PGDATABASE")


class Connected(Exception):
    pass


@pytest.fixture
def run(monkeypatch):
    """Run the export with these variables only; returns what it would have connected with."""

    def _run(**env):
        real_is_file = pathlib.Path.is_file
        monkeypatch.setattr(pathlib.Path, "is_file", lambda p: p.name != ".env" and real_is_file(p))
        for var in VARS:
            monkeypatch.delenv(var, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)

        def _connect(*args, **kwargs):
            raise Connected(args, kwargs)

        monkeypatch.setattr(psycopg2, "connect", _connect)
        spec = importlib.util.spec_from_file_location("export_under_test", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with pytest.raises((Connected, SystemExit)) as stopped:
            mod.export()
        return stopped.value

    return _run


@pytest.mark.parametrize("env", [{}, {"DATABASE_URL": ""}, {"POSTGRES_PASSWORD": "x"}, {"PGUSER": "some_reader"}])
def test_stops_without_a_full_login(run, env, capsys):
    stopped = run(**env)
    assert isinstance(stopped, SystemExit) and stopped.code == 1
    assert "PGUSER" in capsys.readouterr().err


def test_connects_as_the_user_it_is_given(run):
    stopped = run(PGUSER="some_reader", POSTGRES_PASSWORD="x")
    assert isinstance(stopped, Connected) and stopped.args[1]["user"] == "some_reader"


def test_database_url_is_used_as_it_is(run):
    url = "postgresql://some_reader@invalid.invalid:1/db"
    stopped = run(DATABASE_URL=url)
    assert isinstance(stopped, Connected) and stopped.args[0] == (url,)
