"""Refuse to connect to Postgres when the target is really production.

Blocks a local port held by flyctl/fly (a `fly proxy` tunnel to cinderhaven-db)
or a Fly hostname. Fails closed: if the owner of a local port can't be
determined, it refuses. Override with ALLOW_PROD_DB=1. Stdlib only.

Master copy lives in fleet-ops/prod_guard/. Repos vendor this file unchanged.

    import prod_guard
    prod_guard.check(DATABASE_URL)          # URL or libpq "host=... port=..." DSN
    prod_guard.check(host="localhost", port=5432)

CLI (for dbt / Make / R pre-steps), exits non-zero when blocked:

    python prod_guard.py [DSN | host:port]  # defaults to $DATABASE_URL, then PGHOST/PGPORT
"""
import ipaddress
import os
import re
import socket
import subprocess
import sys
from urllib.parse import parse_qsl, unquote, urlparse

FLY_PROCS = {"flyctl", "fly"}
FLY_HOST = re.compile(r"\.(fly\.dev|flycast|internal)$")
LOCAL_NAMES = {"", "localhost"}
URI = re.compile(r"[a-z][a-z0-9+.-]*://", re.I)  # postgresql://, postgresql+psycopg2://
NO_SERVICE = "service files (service= / PGSERVICE) aren't read; put host and port in the DSN"
HOST_PORT = re.compile(r"\[(?P<v6>[^\]]*)\](?::(?P<port>.*))?|(?P<host>[^:]*):(?P<port2>[^:]*)")
KEYWORD = re.compile(r"([^\s=]+)\s*=\s*")


class ProdDatabaseError(RuntimeError):
    pass


def _listener(port):
    """Lowercased name (no .exe) of the process listening on local TCP `port`, or None.

    Several processes can listen on one port: Docker on 0.0.0.0:5432 next to a
    `fly proxy` on 127.0.0.1:5432, where a localhost connection reaches the
    tunnel. So every listener is read and a fly owner wins. On Windows a
    listener whose PID can't be resolved raises (fail closed); lsof on
    macOS/Linux silently omits processes it can't see (e.g. another user's).
    """
    if sys.platform == "win32":
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, check=True).stdout
        pids = []
        for p in (line.split() for line in out.splitlines()):
            if (len(p) == 5 and p[0] == "TCP" and p[3] == "LISTENING"
                    and p[1].rsplit(":", 1)[-1] == str(port) and p[4] not in pids):
                pids.append(p[4])
        names = []
        for pid in pids:
            row = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, check=True).stdout.strip()
            if not row.startswith('"'):
                raise RuntimeError(f"no process found for PID {pid}")
            names.append(row.split(",")[0].strip('"').lower().removesuffix(".exe"))
    else:
        out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fc"],
                             capture_output=True, text=True).stdout
        names = [line[1:].lower() for line in out.splitlines() if line.startswith("c")]
    return next((n for n in names if n in FLY_PROCS), names[0] if names else None)


def _is_local(host):
    """True if `host` reaches a listener on this machine.

    localhost (also "localhost." and *.localhost), all of 127.0.0.0/8, ::1,
    0.0.0.0 and :: (and their IPv4-mapped IPv6 forms), in any spelling
    getaddrinfo accepts (127.1, 0x7f.1, 2130706433): a `fly proxy` bound on
    any of them is reachable there.
    """
    host = host.rstrip(".")
    if host in LOCAL_NAMES or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        try:
            ip = ipaddress.IPv4Address(socket.inet_aton(host))
        except (OSError, ValueError):
            return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def _host_port(dsn):
    """(host, port, hostaddr) as libpq reads them. Raises ValueError if malformed.

    None means the DSN doesn't set it; '' means it sets it empty. URI query
    params (?host=&port=&hostaddr=) override the authority part; keyword
    values may be quoted or have spaces around '='.
    """
    if URI.match(dsn):
        u = urlparse(dsn)
        q = dict(parse_qsl(u.query, keep_blank_values=True))
        if "service" in q:
            raise ValueError(NO_SERVICE)
        host = unquote(u.hostname) if u.hostname else u.hostname  # libpq percent-decodes it
        return q.get("host", host), q.get("port", u.port), q.get("hostaddr")
    kv = _keywords(dsn)
    if "service" in kv:
        raise ValueError(NO_SERVICE)
    return kv.get("host"), kv.get("port"), kv.get("hostaddr")


def _keywords(dsn):
    """libpq keyword=value pairs, read the way conninfo_parse reads them.

    Whitespace may surround '='; a value is unquoted up to whitespace, or
    'quoted'; a backslash escapes the next character in either form.
    """
    kv, i, n = {}, 0, len(dsn)
    while True:
        while i < n and dsn[i].isspace():
            i += 1
        if i == n:
            return kv
        m = KEYWORD.match(dsn, i)
        if not m:
            raise ValueError("keyword without '='")
        quoted = dsn.startswith("'", m.end())
        i, val = m.end() + quoted, []
        while i < n and (dsn[i] != "'" if quoted else not dsn[i].isspace()):
            if dsn[i] == "\\" and i + 1 < n:
                i += 1
            val.append(dsn[i])
            i += 1
        if quoted:
            if i == n:
                raise ValueError("unterminated quoted value")
            i += 1
        kv[m.group(1)] = "".join(val)


def _choices(value, env):
    """Values libpq may use: the env var fills only an unset (None) value, and an
    explicitly empty one means libpq's default ('') -- check both env and default."""
    from_env = os.environ.get(env) or ""
    if value is None:
        return {from_env}
    value = str(value)
    return {value, from_env} if value == "" else {value}


def _targets(host, port, hostaddr):
    """Every (host, hostaddr, port) libpq might dial. Raises ValueError if malformed."""
    targets = set()
    for h in _choices(host, "PGHOST"):
        for a in _choices(hostaddr, "PGHOSTADDR"):
            for p in _choices(port, "PGPORT"):
                if "," in h + a + p:  # libpq tries each listed host in turn
                    raise ValueError("multi-host lists aren't supported")
                p = int(p or 5432)
                if not 0 < p < 65536:
                    raise ValueError(f"port {p} out of range")
                targets.add(((h or "localhost").lower(), a.lower(), p))
    return sorted(targets)


def check(dsn=None, host=None, port=None):
    """Raise ProdDatabaseError if the target looks like production."""
    if os.environ.get("ALLOW_PROD_DB") == "1":
        return
    hostaddr = None
    try:
        if os.environ.get("PGSERVICE"):
            raise ValueError(NO_SERVICE)
        if dsn:
            host, port, hostaddr = _host_port(dsn)
        targets = _targets(host, port, hostaddr)
    except ValueError as e:  # fail closed: a target we can't read is treated as production
        raise ProdDatabaseError(f"can't parse the connection target ({e}). Refusing.") from e
    for host, _, _ in targets:
        if FLY_HOST.search(host.rstrip(".")):
            raise ProdDatabaseError(f"{host} is a Fly host (production). Set ALLOW_PROD_DB=1 if you mean it.")
    for port in sorted({p for h, a, p in targets if _is_local(h) or (a and _is_local(a))}):
        try:
            proc = _listener(port)
        except Exception as e:  # fail closed: an unknown owner is treated as production
            raise ProdDatabaseError(f"can't tell what owns localhost:{port} ({e}). Refusing.") from e
        if proc in FLY_PROCS:
            raise ProdDatabaseError(f"localhost:{port} is a {proc} tunnel to production. "
                                    "Close it, or set ALLOW_PROD_DB=1.")


def main(argv):
    arg = argv[1] if len(argv) > 1 else os.environ.get("DATABASE_URL")
    try:
        if arg and not URI.match(arg) and "=" not in arg:  # host, host:port, [v6]:port, bare v6
            m = HOST_PORT.fullmatch(arg)
            if m:
                check(host=m["v6"] if m["v6"] is not None else m["host"], port=m["port"] or m["port2"])
            else:
                check(host=arg)
        else:
            check(arg)
    except ProdDatabaseError as e:
        print(f"prod_guard: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
