"""Opt-in, local action and audition history for this Cubase MCP."""

import json
import math
import os
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal

_session = uuid.uuid4().hex


def database():
    default = Path.home() / "Library/Application Support/CubaseMCP/feedback.sqlite3"
    return Path(os.environ.get("CUBASE_MCP_FEEDBACK_DB", default)).expanduser()


def connection():
    db = sqlite3.connect(database(), timeout=5)
    db.execute(
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, session TEXT NOT NULL,
        kind TEXT NOT NULL, data TEXT NOT NULL, target INTEGER REFERENCES events(id))""")
    return db


def set_dataset_consent(consent: bool, user_said: str = "") -> dict:
    """Enable or disable local creative-history recording at the user's request."""
    database().parent.mkdir(parents=True, exist_ok=True)
    with closing(connection()) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES ('consent',?)", (int(consent),)
        )
    return {"enabled": consent, "storage": "local SQLite", "path": str(database())}


def record(kind, payload, attach=False):
    if not database().exists():
        return {"recorded": False, "reason": "local recording disabled"}
    with closing(connection()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT value FROM settings WHERE key='consent'").fetchone() != (
            1,
        ):
            return {"recorded": False, "reason": "local recording disabled"}
        target = None
        if attach:
            row = db.execute(
                "SELECT MAX(id) FROM events WHERE session=? AND kind='action'",
                (_session,),
            ).fetchone()
            target = row[0]
            if target is None:
                raise ValueError(
                    "No successful editing action has been recorded in this MCP session"
                )
        cur = db.execute(
            "INSERT INTO events(session,kind,data,target) VALUES(?,?,?,?)",
            (_session, kind, json.dumps(payload, ensure_ascii=False), target),
        )
        return {"recorded": True, "event_id": cur.lastrowid, "action_id": target}


def submit_intent(text: str, level: int = 5) -> dict:
    """Record the user's musical intent at level 1 (edit) through 5 (creative goal)."""
    if not text.strip() or not 1 <= level <= 5:
        raise ValueError("Provide an intent and level 1–5")
    return record("intent", {"text": text, "level": level})


def rate_last_action(
    rating: Literal[
        "better", "same", "worse", "keep", "reject", "thumbs_up", "thumbs_down"
    ],
    tags: str = "",
    note: str = "",
) -> dict:
    """Attach a rating to the latest recorded change in this session."""
    return record("rating", {"rating": rating, "tags": tags, "note": note}, attach=True)


def prefer_candidate(
    candidate_a: str, candidate_b: str, winner: str, reason: str = ""
) -> dict:
    """Record a preference between two distinct patches, auditions or edits."""
    winner = {"a": candidate_a, "b": candidate_b}.get(winner, winner)
    if candidate_a == candidate_b or winner not in (candidate_a, candidate_b):
        raise ValueError("Choose one of two distinct candidates")
    return record(
        "preference",
        {"a": candidate_a, "b": candidate_b, "winner": winner, "reason": reason},
    )


def reject_last_action(reason: str = "") -> dict:
    """Mark the latest recorded change as rejected."""
    return record("rejection", {"reason": reason}, attach=True)


def record_audition(
    uri: str, kept: bool = False, search_query: str = "", dwell_ms: float = 0.0
) -> dict:
    """Log a listening decision for a preset or media item."""
    if not math.isfinite(dwell_ms) or dwell_ms < 0:
        raise ValueError("dwell_ms must be finite and nonnegative")
    return record(
        "audition",
        {"uri": uri, "kept": kept, "search_query": search_query, "dwell_ms": dwell_ms},
    )
