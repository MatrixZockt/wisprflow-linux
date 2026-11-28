"""Local transcription history (SQLite, stored under XDG_DATA_HOME)."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS transcripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    text TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    app TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    elapsed REAL NOT NULL DEFAULT 0,
    backend TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    audio_path TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_transcripts_created ON transcripts(created_at DESC);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    duration REAL NOT NULL DEFAULT 0,
    meeting_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT ''
);
"""

MIGRATIONS = {
    "transcripts": {
        "remote_id": "TEXT NOT NULL DEFAULT ''",
        "shared": "INTEGER NOT NULL DEFAULT 0",
    },
    "notes": {
        "meeting_id": "TEXT NOT NULL DEFAULT ''",
        "summary": "TEXT NOT NULL DEFAULT ''",
        "status": "TEXT NOT NULL DEFAULT ''",
        # JSON of refined-speaker id -> name, so a note keeps the names the
        # account had when it was transcribed and can be re-rendered later.
        "speaker_map": "TEXT NOT NULL DEFAULT '{}'",
        # JSON list of turns ({key, name, stamp, text}) behind the transcript,
        # so the meeting view can group by speaker instead of re-parsing text.
        "turns": "TEXT NOT NULL DEFAULT '[]'",
    },
}


@dataclass
class Entry:
    id: int
    created_at: float
    text: str
    app: str
    duration: float
    elapsed: float
    backend: str
    model: str
    audio_path: str = ""
    raw_text: str = ""
    remote_id: str = ""

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.created_at))

    @property
    def latency_label(self) -> str:
        if self.elapsed <= 0:
            return "-"
        return f"{self.elapsed * 1000:.0f}ms"


@dataclass
class Note:
    id: int
    created_at: float
    title: str
    text: str
    duration: float = 0.0
    meeting_id: str = ""
    summary: str = ""
    status: str = ""
    speaker_map: str = "{}"
    turns: str = "[]"

    @property
    def when(self) -> str:
        return time.strftime("%b %-d, %H:%M", time.localtime(self.created_at))

    @property
    def duration_label(self) -> str:
        seconds = int(self.duration)
        return f"{seconds // 60}:{seconds % 60:02d}"


class History:
    def __init__(self, path: Path | None = None):
        self.path = path or config.db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        for table, columns in MIGRATIONS.items():
            existing = {
                str(row["name"])
                for row in self._conn.execute(f"PRAGMA table_info({table})")
            }
            for name, ddl in columns.items():
                if name not in existing:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    def add(
        self,
        text: str,
        raw_text: str = "",
        app: str = "",
        duration: float = 0.0,
        elapsed: float = 0.0,
        backend: str = "",
        model: str = "",
        audio_path: str = "",
        remote_id: str = "",
        shared: bool = False,
    ) -> int:
        cursor = self._conn.execute(
            "INSERT INTO transcripts (created_at, text, raw_text, app, duration, elapsed,"
            " backend, model, audio_path, remote_id, shared)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                time.time(),
                text,
                raw_text,
                app,
                duration,
                elapsed,
                backend,
                model,
                audio_path,
                remote_id,
                1 if shared else 0,
            ),
        )
        self._conn.commit()
        return int(cursor.lastrowid or 0)

    def mark_shared(self, entry_id: int, remote_id: str) -> None:
        self._conn.execute(
            "UPDATE transcripts SET shared = 1, remote_id = ? WHERE id = ?",
            (remote_id, int(entry_id)),
        )
        self._conn.commit()

    def unsynced(self, limit: int = 20) -> list[Entry]:
        """Dictations the account has not accepted yet (oldest first)."""
        rows = self._conn.execute(
            "SELECT * FROM transcripts WHERE shared = 0 AND TRIM(text) != ''"
            " ORDER BY id ASC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [self._row(row) for row in rows]

    def recent(self, limit: int = 10) -> list[Entry]:
        rows = self._conn.execute(
            "SELECT * FROM transcripts ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [self._row(row) for row in rows]

    def get(self, entry_id: int) -> Entry | None:
        row = self._conn.execute("SELECT * FROM transcripts WHERE id = ?", (entry_id,)).fetchone()
        return self._row(row) if row else None

    def search(self, query: str, limit: int = 20) -> list[Entry]:
        rows = self._conn.execute(
            "SELECT * FROM transcripts WHERE text LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{query}%", int(limit)),
        ).fetchall()
        return [self._row(row) for row in rows]

    def stats(self) -> dict[str, float]:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(duration),0) AS secs,"
            " COALESCE(AVG(elapsed),0) AS avg FROM transcripts"
        ).fetchone()
        words = self._conn.execute(
            "SELECT COALESCE(SUM(LENGTH(text) - LENGTH(REPLACE(text, ' ', '')) + 1), 0) AS w"
            " FROM transcripts"
        ).fetchone()
        return {
            "count": float(row["n"] or 0),
            "seconds": float(row["secs"] or 0),
            "avg_latency": float(row["avg"] or 0),
            "words": float(words["w"] or 0),
        }

    def daily_counts(self, days: int = 120) -> dict[str, int]:
        """Dictations per local calendar day, e.g. {"2026-11-27": 4}."""
        rows = self._conn.execute(
            "SELECT date(created_at, 'unixepoch', 'localtime') AS day, COUNT(*) AS n"
            " FROM transcripts GROUP BY day ORDER BY day DESC LIMIT ?",
            (int(days),),
        ).fetchall()
        return {str(row["day"]): int(row["n"]) for row in rows if row["day"]}

    def by_app(self, limit: int = 5) -> list[tuple[str, int]]:
        rows = self._conn.execute(
            "SELECT CASE WHEN app = '' THEN 'Other' ELSE app END AS name, COUNT(*) AS n"
            " FROM transcripts GROUP BY name ORDER BY n DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [(str(row["name"]), int(row["n"])) for row in rows]

    def words_since(self, since: float) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(LENGTH(TRIM(text)) - LENGTH(REPLACE(TRIM(text), ' ', '')) + 1), 0)"
            " AS w FROM transcripts WHERE created_at >= ? AND TRIM(text) != ''",
            (float(since),),
        ).fetchone()
        return int(row["w"] or 0)

    def count_since(self, since: float) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM transcripts WHERE created_at >= ?", (float(since),)
        ).fetchone()
        return int(row["n"] or 0)

    def streak(self) -> int:
        """Consecutive days with at least one dictation, counting today."""
        days = set(self.daily_counts(400))
        if not days:
            return 0
        count = 0
        probe = time.time()
        if time.strftime("%Y-%m-%d", time.localtime(probe)) not in days:
            probe -= 86400
        while time.strftime("%Y-%m-%d", time.localtime(probe)) in days:
            count += 1
            probe -= 86400
        return count

    # -- notes (Notetaker) -------------------------------------------------- #

    def add_note(
        self,
        text: str,
        title: str = "",
        duration: float = 0.0,
        meeting_id: str = "",
        summary: str = "",
        status: str = "",
        speaker_map: str = "{}",
        turns: str = "[]",
        created_at: float | None = None,
    ) -> int:
        cursor = self._conn.execute(
            "INSERT INTO notes (created_at, title, text, duration, meeting_id, summary,"
            " status, speaker_map, turns) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                float(created_at) if created_at else time.time(),
                title,
                text,
                float(duration),
                meeting_id,
                summary,
                status,
                speaker_map,
                turns,
            ),
        )
        self._conn.commit()
        return int(cursor.lastrowid or 0)

    def update_note(
        self,
        note_id: int,
        *,
        text: str | None = None,
        summary: str | None = None,
        status: str | None = None,
        title: str | None = None,
    ) -> None:
        fields, values = [], []
        for name, value in (("text", text), ("summary", summary), ("status", status), ("title", title)):
            if value is not None:
                fields.append(f"{name} = ?")
                values.append(value)
        if not fields:
            return
        values.append(int(note_id))
        self._conn.execute(f"UPDATE notes SET {', '.join(fields)} WHERE id = ?", values)
        self._conn.commit()

    def recent_notes(self, limit: int = 40) -> list[Note]:
        # By the time the note was recorded, not by insert order: notes synced
        # down from the account arrive in whatever order the server sends them.
        rows = self._conn.execute(
            "SELECT * FROM notes ORDER BY created_at DESC, id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [
            Note(
                id=int(row["id"]),
                created_at=float(row["created_at"]),
                title=str(row["title"] or ""),
                text=str(row["text"] or ""),
                duration=float(row["duration"] or 0),
                meeting_id=str(row["meeting_id"] or ""),
                summary=str(row["summary"] or ""),
                status=str(row["status"] or ""),
                speaker_map=str(row["speaker_map"] or "{}"),
                turns=str(row["turns"] or "[]"),
            )
            for row in rows
        ]

    def delete_note_by_meeting(self, meeting_id: str) -> None:
        """Drop the local copy of a meeting the account has deleted."""
        if not meeting_id:
            return
        self._conn.execute("DELETE FROM notes WHERE meeting_id = ?", (meeting_id,))
        self._conn.commit()

    def delete_note(self, note_id: int) -> None:
        self._conn.execute("DELETE FROM notes WHERE id = ?", (int(note_id),))
        self._conn.commit()

    def prune(self, keep: int) -> None:
        if keep <= 0:
            return
        self._conn.execute(
            "DELETE FROM transcripts WHERE id NOT IN "
            "(SELECT id FROM transcripts ORDER BY id DESC LIMIT ?)",
            (int(keep),),
        )
        self._conn.commit()

    def clear(self) -> None:
        self._conn.execute("DELETE FROM transcripts")
        self._conn.commit()

    @staticmethod
    def _row(row: sqlite3.Row) -> Entry:
        return Entry(
            id=int(row["id"]),
            created_at=float(row["created_at"]),
            text=str(row["text"]),
            app=str(row["app"] or ""),
            duration=float(row["duration"] or 0),
            elapsed=float(row["elapsed"] or 0),
            backend=str(row["backend"] or ""),
            model=str(row["model"] or ""),
            audio_path=str(row["audio_path"] or ""),
            raw_text=str(row["raw_text"] or ""),
            remote_id=str(row["remote_id"] or ""),
        )
