"""
FlowTrack Unified Database Layer
Supports Cloud PostgreSQL (via DATABASE_URL env var on Render/cloud)
with automatic fallback to Local SQLite (flowtrack.db).
"""

import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'flowtrack.db')

_raw_db_url = os.environ.get('DATABASE_URL', '').strip()
if _raw_db_url.startswith('postgres://'):
    _raw_db_url = 'postgresql://' + _raw_db_url[len('postgres://'):]

DATABASE_URL = _raw_db_url
IS_POSTGRES = bool(DATABASE_URL)
DB_BACKEND = 'PostgreSQL' if IS_POSTGRES else 'SQLite 3'
DB_FILE_LABEL = 'Cloud PostgreSQL' if IS_POSTGRES else 'flowtrack.db'

if IS_POSTGRES:
    import psycopg2
    import psycopg2.extras
    IntegrityError = (sqlite3.IntegrityError, psycopg2.IntegrityError)
else:
    psycopg2 = None
    IntegrityError = (sqlite3.IntegrityError,)


class UnifiedCursor:
    """Wraps sqlite3 or psycopg2 cursor so both accept '?' placeholders."""

    def __init__(self, raw_cursor, is_postgres: bool):
        self._cur = raw_cursor
        self._pg = is_postgres

    def _adapt_sql(self, sql: str) -> str:
        if self._pg:
            return sql.replace('?', '%s')
        return sql

    def execute(self, sql: str, params=()):
        adapted = self._adapt_sql(sql)
        self._cur.execute(adapted, params or ())
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def lastrowid(self):
        return getattr(self._cur, 'lastrowid', None)

    @property
    def rowcount(self):
        return self._cur.rowcount


class UnifiedConnection:
    """Unified connection wrapper for SQLite and PostgreSQL."""

    def __init__(self, raw_conn, is_postgres: bool):
        self._conn = raw_conn
        self._pg = is_postgres

    def cursor(self) -> UnifiedCursor:
        if self._pg:
            return UnifiedCursor(
                self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor),
                True
            )
        return UnifiedCursor(self._conn.cursor(), False)

    def execute(self, sql: str, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def get_connection() -> UnifiedConnection:
    """Return a database connection (PostgreSQL if DATABASE_URL is set, else SQLite)."""
    if IS_POSTGRES:
        # Ensure SSL if connecting to remote managed Postgres without explicit sslmode
        dsn = DATABASE_URL
        if 'sslmode=' not in dsn and 'localhost' not in dsn and '127.0.0.1' not in dsn:
            sep = '&' if '?' in dsn else '?'
            dsn = f"{dsn}{sep}sslmode=require"
        conn = psycopg2.connect(dsn)
        return UnifiedConnection(conn, True)

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return UnifiedConnection(conn, False)


def insert_returning_id(cur: UnifiedCursor, sql: str, params=()):
    """Execute an INSERT statement and return the generated integer primary key."""
    if IS_POSTGRES:
        cur.execute(f"{sql.rstrip().rstrip(';')} RETURNING id", params)
        row = cur.fetchone()
        return row['id'] if row else None
    cur.execute(sql, params)
    return cur.lastrowid
