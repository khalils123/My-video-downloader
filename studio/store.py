"""Separate WAL database: never migrates or modifies the downloader library."""

import json
import sqlite3
import time
from contextlib import contextmanager
from .config import root


@contextmanager
def db():
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(root() / "studio.sqlite3", timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, hash TEXT NOT NULL, updated REAL NOT NULL, data TEXT NOT NULL)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS content_hash ON projects(hash)")
        conn.execute("CREATE INDEX IF NOT EXISTS project_updated ON projects(updated DESC)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS project_status "
            "ON projects(json_extract(data, '$.status'))"
        )
        with conn:
            yield conn
    finally:
        conn.close()


def save(project):
    project["updated"] = time.time()
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO projects VALUES (?,?,?,?)",
            (project["id"], project["hash"], project["updated"], json.dumps(project)),
        )
    return project


def get(pid):
    with db() as c:
        row = c.execute("SELECT data FROM projects WHERE id=?", (pid,)).fetchone()
    return json.loads(row["data"]) if row else None


def history(limit=100):
    with db() as c:
        rows = c.execute(
            "SELECT data FROM projects ORDER BY updated DESC LIMIT ?", (limit,)
        ).fetchall()
    return [json.loads(row["data"]) for row in rows]


def count_with_statuses(statuses):
    if not statuses:
        return 0
    parameters = tuple(statuses)
    placeholders = ",".join("?" for _ in parameters)
    with db() as c:
        return c.execute(
            f"SELECT count(*) FROM projects WHERE json_extract(data, '$.status') IN ({placeholders})",
            parameters,
        ).fetchone()[0]


def duplicate(digest):
    with db() as c:
        rows = c.execute(
            "SELECT data FROM projects WHERE hash=? ORDER BY updated DESC", (digest,)
        ).fetchall()
    from .config import project_dir

    for row in rows:
        p = json.loads(row["data"])
        if p["status"] != "expired" and (project_dir(p["id"]) / "source").is_file():
            return p
    return None


def summaries(limit=100):
    keys = ("id", "name", "status", "progress", "created", "updated", "error")
    select = ", ".join("json_extract(data, '$." + k + "') AS " + k for k in keys)
    with db() as c:
        return [
            dict(r)
            for r in c.execute(
                "SELECT " + select + " FROM projects ORDER BY updated DESC LIMIT ?", (limit,)
            )
        ]
