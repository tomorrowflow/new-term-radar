"""state/news.db: the stories the briefing reported, so a later day can tell a story that goes on.

`days` is the number of days a story was in the briefing. `top_on` is the last day it held
a top-5 place. A run repeated on the same day ends in the same state: `days` grows only when
`last_seen` is before today.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
  id TEXT PRIMARY KEY, region TEXT, title TEXT, summary TEXT, first_seen DATE, last_seen DATE,
  days INT, outlets INT, links TEXT, top_on DATE
);
"""


@dataclass(frozen=True)
class Stored:
    id: str
    title: str
    last_seen: str
    days: int
    top_on: str | None

    def earlier_days(self, today: date) -> int:
        """Days in the briefing before today, the same before and after today's run."""
        return self.days - (self.last_seen >= today.isoformat())


@dataclass(frozen=True)
class Row:
    id: str
    region: str
    title: str
    summary: str
    outlets: int
    links: list[tuple[str, str]]
    top: bool


def connect(state: Path) -> sqlite3.Connection:
    state.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(state / "news.db")
    conn.executescript(SCHEMA)
    return conn


def new_id(today: date, title: str) -> str:
    return hashlib.sha1(f"{today.isoformat()} {title}".encode()).hexdigest()[:10]


def recent(conn: sqlite3.Connection, today: date, keep_days: int) -> dict[str, Stored]:
    since = (today - timedelta(days=keep_days)).isoformat()
    rows = conn.execute("SELECT id, title, last_seen, days, top_on FROM stories WHERE last_seen >= ? ORDER BY last_seen DESC, id",
                        (since,)).fetchall()
    return {r[0]: Stored(*r) for r in rows}


def remember(conn: sqlite3.Connection, today: date, rows: list[Row], keep_days: int) -> None:
    day = today.isoformat()
    for r in rows:
        conn.execute(
            "INSERT INTO stories (id, region, title, summary, first_seen, last_seen, days, outlets, links, top_on) "
            "VALUES (?,?,?,?,?,?,1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "days = days + (last_seen < excluded.last_seen), last_seen = excluded.last_seen, region = excluded.region, "
            "title = excluded.title, summary = excluded.summary, outlets = excluded.outlets, links = excluded.links, "
            "top_on = COALESCE(excluded.top_on, top_on)",
            (r.id, r.region, r.title, r.summary, day, day, r.outlets, json.dumps(r.links, ensure_ascii=False), day if r.top else None))
    conn.execute("DELETE FROM stories WHERE last_seen < ?", ((today - timedelta(days=keep_days)).isoformat(),))
    conn.commit()
