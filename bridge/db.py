"""SQLite ulanishi va migratsiyalar. Mavjud jadvallar hech qachon o'chirilmaydi."""
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Optional

from .config import settings

_MIGRATIONS_DIR = os.path.join(os.path.dirname(__file__), "migrations")
_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None


def connect(path: Optional[str] = None) -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            path = path or settings.db_path
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA busy_timeout=5000")
            migrate(_conn)
        return _conn


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                 "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    for fname in sorted(os.listdir(_MIGRATIONS_DIR)):
        if fname.endswith(".sql") and fname not in done:
            with open(os.path.join(_MIGRATIONS_DIR, fname), encoding="utf-8") as f:
                sql = f.read()
            conn.execute("BEGIN")
            try:
                for stmt in sql.split(";"):
                    if stmt.strip():
                        conn.execute(stmt)
                conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", (fname,))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise


@contextmanager
def tx():
    """Tranzaksiya: hammasi yoki hech narsa."""
    conn = connect()
    with _lock:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


def query(sql: str, params=()):
    with _lock:
        return connect().execute(sql, params).fetchall()


def execute(sql: str, params=()):
    with _lock:
        return connect().execute(sql, params)


def log_event(source: str, operation: str, http_status: Optional[int], message: str) -> None:
    try:
        execute("INSERT INTO event_log(source, operation, http_status, message) VALUES (?,?,?,?)",
                (source, operation, http_status, (message or "")[:500]))
    except Exception:  # jurnal yozilmasa ham asosiy ish to'xtamasin
        pass
