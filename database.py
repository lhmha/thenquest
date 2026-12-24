"""Database access for ThenQuest. PostgreSQL in production, SQLite for local demos."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from collections.abc import Mapping
import json
import os
import sqlite3
from urllib.parse import urlsplit, parse_qs

VN_TZ = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class DatabaseConfig:
    url: str = field(default="", repr=False)
    sqlite_path: str = "thenquest.db"
    require_postgres: bool = False

    def __post_init__(self):
        if self.url and not self.url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Invalid PostgreSQL URL")
        if self.require_postgres and not self.url:
            raise ValueError("PostgreSQL is required but not configured")
        if self.require_postgres and self.url:
            try:
                modes = parse_qs(urlsplit(self.url).query).get("sslmode", [])
            except ValueError:
                raise ValueError("Invalid PostgreSQL URL") from None
            if modes and any(mode not in ("require", "verify-ca", "verify-full") for mode in modes):
                raise ValueError("Production PostgreSQL requires encrypted TLS connections")

    @property
    def postgres(self):
        return bool(self.url)


def config_from(secrets, default_path):
    """Environment variables override Streamlit secrets. Never silently fall back on error."""
    require = os.getenv("THEN_REQUIRE_POSTGRES", "")
    required = require.lower() in ("1", "true", "yes") if require else bool(secrets.get("required", False))
    url = os.getenv("THEN_DATABASE_URL", str(secrets.get("url", ""))).strip()
    return DatabaseConfig(url=url, sqlite_path=os.getenv("THEN_DB", str(default_path)),
                          require_postgres=required)


class Row(dict):
    """psycopg dict_row also supports the numeric indexing used by the old app."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def _row(self, row):
        if row is None or isinstance(row, sqlite3.Row):
            return row
        return Row(row)

    def fetchone(self):
        return self._row(self.cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self.cursor.fetchall()]

    def __iter__(self):
        for row in self.cursor:
            yield self._row(row)


class Connection:
    def __init__(self, raw, postgres):
        self.raw = raw
        self.postgres = postgres
        # Only these fixed identifiers are interpolated into application SQL.
        self.order_column = "seq" if postgres else "rowid"

    def execute(self, sql, params=()):
        if self.postgres and params:
            # All SQL here is trusted application text. Protect literal LIKE percent signs.
            sql = sql.replace("%", "%%").replace("?", "%s")
        cursor = self.raw.execute(sql, params) if params else self.raw.execute(sql)
        return Cursor(cursor)

    def read_many(self, statements):
        """Send independent queries together over PostgreSQL's pipeline protocol."""
        if self.postgres:
            with self.raw.pipeline():
                cursors = [self.execute(sql, params) for sql, params in statements]
            return cursors
        return [self.execute(sql, params) for sql, params in statements]

    def lock_user(self, uid):
        # SQLite transactions are serialized by BEGIN IMMEDIATE. In PostgreSQL,
        # lock the user's row before computing an incremental best-score reward.
        suffix = " FOR UPDATE" if self.postgres else ""
        if self.execute("SELECT uid FROM users WHERE uid=?" + suffix, (uid,)).fetchone() is None:
            raise ValueError("Unknown user")


_pools = {}
_pool_lock = Lock()


def _pool(config):
    """One bounded, thread-safe connection pool per database and TLS policy."""
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    key = (config.url, config.require_postgres)
    with _pool_lock:
        pool = _pools.get(key)
        if pool is None:
            kwargs = {"row_factory": dict_row, "connect_timeout": 15}
            if config.require_postgres and "sslmode" not in parse_qs(urlsplit(config.url).query):
                kwargs["sslmode"] = "require"
            # Supabase Session pooler: reuse sessions, cap concurrent server connections.
            pool = ConnectionPool(conninfo=config.url, kwargs=kwargs, min_size=1,
                                  max_size=5, timeout=15, max_idle=90,
                                  max_lifetime=600, open=True)
            _pools[key] = pool
        return pool


@contextmanager
def _transaction(config):
    if config.postgres:
        # The pool commits or rolls back each checkout and returns it for reuse.
        with _pool(config).connection() as raw:
            conn = Connection(raw, True)
            conn.execute("SET LOCAL search_path TO thenquest, pg_catalog")
            yield conn
        return

    raw = sqlite3.connect(config.sqlite_path, timeout=20)
    raw.row_factory = sqlite3.Row
    conn = Connection(raw, False)
    try:
        raw.execute("BEGIN IMMEDIATE")
        yield conn
        raw.commit()
    except BaseException:
        raw.rollback()
        raise
    finally:
        raw.close()


_initialized = set()
_init_lock = Lock()


def _ensure_columns(conn):
    if conn.postgres:
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS phone TEXT DEFAULT ''")
        conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS email TEXT DEFAULT ''")
        conn.execute("ALTER TABLE attempts ADD COLUMN IF NOT EXISTS completed_at TEXT")
    else:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        for col in ("phone", "email"):
            if col not in cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")
        if "completed_at" not in {r[1] for r in conn.execute("PRAGMA table_info(attempts)")}:
            conn.execute("ALTER TABLE attempts ADD COLUMN completed_at TEXT")


def initialize(config):
    """Initialize once per process; cross-process PostgreSQL migrations are serialized."""
    with _init_lock:
        if config in _initialized:
            return
        with _transaction(config) as c:
            if c.postgres:
                c.execute("SELECT pg_advisory_xact_lock(843972102)")
                c.execute("CREATE SCHEMA IF NOT EXISTS thenquest")
                c.execute("REVOKE ALL ON SCHEMA thenquest FROM PUBLIC")
                c.execute("SET LOCAL search_path TO thenquest, pg_catalog")

            # Keep legacy columns and add identity ordering on PostgreSQL only.
            seq = ", seq BIGINT GENERATED ALWAYS AS IDENTITY" if c.postgres else ""
            for sql in (
                "CREATE TABLE IF NOT EXISTS users(uid TEXT PRIMARY KEY,name TEXT NOT NULL,class TEXT DEFAULT '',phone TEXT DEFAULT '',email TEXT DEFAULT '')",
                f"CREATE TABLE IF NOT EXISTS attempts(token TEXT PRIMARY KEY, uid TEXT NOT NULL, round INTEGER NOT NULL, score INTEGER NOT NULL, seconds INTEGER NOT NULL, ids TEXT NOT NULL, completed_at TEXT{seq})",
                f"CREATE TABLE IF NOT EXISTS ledger(uid TEXT NOT NULL,event TEXT NOT NULL,points INTEGER NOT NULL{seq},PRIMARY KEY(uid,event))",
                f"CREATE TABLE IF NOT EXISTS gifts(token TEXT PRIMARY KEY,uid TEXT NOT NULL,gift TEXT NOT NULL,cost INTEGER NOT NULL,stamp TEXT{seq})",
                "CREATE TABLE IF NOT EXISTS migrations(name TEXT PRIMARY KEY)",
                "CREATE TABLE IF NOT EXISTS video_history(uid TEXT,video_id INTEGER,stamp TEXT,PRIMARY KEY(uid,video_id))",
                "CREATE TABLE IF NOT EXISTS sample_results(person INTEGER,name TEXT,class TEXT,round INTEGER,score INTEGER,PRIMARY KEY(person,round))",
            ):
                c.execute(sql)
            _ensure_columns(c)
            # This is the existing scoring migration. It runs only once for an old SQLite file.
            if c.execute("INSERT INTO migrations(name) VALUES('scoring_v2') ON CONFLICT DO NOTHING").rowcount:
                c.execute("UPDATE attempts SET score=score/2")
                c.execute("UPDATE ledger SET points=100 WHERE event IN ('video:media1','video:media2','video:media3','video:media4','video:media5','video:crv') AND points=50")
            c.execute("INSERT INTO migrations(name) VALUES('profile_fields_v1') ON CONFLICT DO NOTHING")
            if c.execute("INSERT INTO migrations(name) VALUES('sample_leaderboard_v1') ON CONFLICT DO NOTHING").rowcount:
                # These are synthetic demo records; excluded from administrative reports.
                names = [("Phan Hoàng Long", "9A"), ("Phan Hoàng Lâm", "9B"), ("Mỹ Hạ", "9C")]
                scores = [[100,95,75],[85,90,100],[95,75,85],[70,100,90],[90,85,95],[100,80,65],[75,65,100],[85,95,80],[95,90,85],[90,85,95]]
                for n, sc in enumerate(scores, 1):
                    for j, (name, cls) in enumerate(names):
                        c.execute("INSERT INTO sample_results(person,name,class,round,score) VALUES(?,?,?,?,?) ON CONFLICT(person,round) DO UPDATE SET name=excluded.name,class=excluded.class,score=excluded.score", (j,name,cls,n,sc[j]))
            for sql in (
                "CREATE INDEX IF NOT EXISTS attempts_uid_round_idx ON attempts(uid,round,score)",
                "CREATE INDEX IF NOT EXISTS attempts_completed_idx ON attempts(completed_at)",
                "CREATE INDEX IF NOT EXISTS gifts_uid_idx ON gifts(uid)",
            ):
                c.execute(sql)
        _initialized.add(config)


@contextmanager
def db(config):
    initialize(config)
    with _transaction(config) as c:
        yield c


def record_attempt(c, uid, token, round_no, score, seconds, ids, completed_at=None):
    """Record once and award only improvement over the prior best score in a round."""
    c.lock_user(uid)
    best = c.execute("SELECT COALESCE(MAX(score),0) FROM attempts WHERE uid=? AND round=?", (uid, round_no)).fetchone()[0]
    delta = max(0, score - best)
    stamp = completed_at or datetime.now(VN_TZ).isoformat(timespec="seconds")
    inserted = c.execute("INSERT INTO attempts(token,uid,round,score,seconds,ids,completed_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(token) DO NOTHING",
                         (token,uid,round_no,score,seconds,json.dumps(ids),stamp)).rowcount
    if not inserted:
        return 0
    c.execute("INSERT INTO ledger(uid,event,points) VALUES(?,?,?)", (uid,"attempt:"+token,delta))
    return delta


def award_video(c, uid, video_id):
    inserted = c.execute("INSERT INTO ledger(uid,event,points) VALUES(?,?,?) ON CONFLICT(uid,event) DO NOTHING",
                         (uid,f"video:media{video_id}",100)).rowcount
    if inserted:
        stamp = datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        c.execute("INSERT INTO video_history(uid,video_id,stamp) VALUES(?,?,?) ON CONFLICT(uid,video_id) DO NOTHING", (uid,video_id,stamp))
    return inserted


def rankings(c, uid):
    result = []
    for r in c.execute("""SELECT u.uid,u.name,u.class,SUM(b.score) score,COUNT(*) count
      FROM users u JOIN (SELECT uid,round,MAX(score) score FROM attempts GROUP BY uid,round) b ON b.uid=u.uid
      WHERE u.uid LIKE 'google:%' OR u.uid=? GROUP BY u.uid,u.name,u.class""", (uid,)):
        result.append(dict(name=r["name"],class_=r["class"],score=r["score"],count=r["count"],round=0,seconds=0,mine=r["uid"]==uid))
    for r in c.execute("""SELECT u.uid,u.name,u.class,a.round,a.score,MIN(a.seconds) seconds
      FROM attempts a JOIN users u ON a.uid=u.uid
      JOIN (SELECT uid,round,MAX(score) best FROM attempts GROUP BY uid,round) b ON b.uid=a.uid AND b.round=a.round AND b.best=a.score
      WHERE u.uid LIKE 'google:%' OR u.uid=? GROUP BY u.uid,u.name,u.class,a.round,a.score""", (uid,)):
        result.append(dict(name=r["name"],class_=r["class"],score=r["score"],round=r["round"],seconds=r["seconds"],mine=r["uid"]==uid))
    return result
