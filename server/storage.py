"""
SQLite database storage for transcripts, comic strips, story arcs, and system state.
"""
import hmac
import sqlite3
import json
import threading
import time
from contextlib import closing, contextmanager
from typing import List, Dict, Any, Iterator, Optional
from pathlib import Path
from server.config import DATA_DIR

DB_PATH = DATA_DIR / "comack.db"

# The auto device every tokenless connection binds to and every pre-feature row
# is backfilled to (spec D1/D4). Its token_hash is '' — it has no token by
# definition: identity is *presented* to reach any other device, never for this one.
DEFAULT_DEVICE_ID = "default"
DEFAULT_DEVICE_NAME = "Default"

# How long a writer waits on a lock held by another connection before failing.
BUSY_TIMEOUT_MS = 5000

# (name, table, columns): each one backs a query the scheduler or reader runs
# on every tick — held/displayed comic per device, an arc's issues, a device's
# unconsumed lines, a device's active arc.
INDICES = (
    ("idx_comics_device_status_displayed", "comics", "device_id, status, displayed_at"),
    ("idx_comics_arc_issue", "comics", "arc_id, issue_number"),
    ("idx_transcripts_device_used_timestamp", "transcripts", "device_id, used_in_comic_id, timestamp"),
    ("idx_story_arcs_device_status", "story_arcs", "device_id, status"),
)


def get_connection(path: Optional[Path] = None, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """A new open connection to `path` (default: the module-level DB_PATH, read
    at call time). The caller closes it; Database methods reuse theirs instead."""
    conn = sqlite3.connect(path if path is not None else DB_PATH, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def _connect(path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    """One unit of work on a connection of its own: commit on success, roll
    back on error, always close."""
    with closing(get_connection(path)) as conn:
        with conn:
            yield conn


class ThreadConnections:
    """At most one open connection per live thread, reused from call to call.

    Opening a connection costs several times a query (and, under WAL, creates
    and checkpoints the -wal/-shm files on every open/close), so each thread
    keeps the one it opened. A thread asking for a different file than it holds
    gets a new connection and the old one is closed. Connections of threads
    that have ended are closed the next time any connection is opened.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._held: Dict[int, tuple[Path, sqlite3.Connection]] = {}

    def get(self, path: Path) -> sqlite3.Connection:
        """The calling thread's connection to `path`, opened if need be."""
        me = threading.get_ident()
        with self._lock:
            held = self._held.get(me)
            if held is not None and held[0] == path:
                return held[1]
            self._close(self._unusable_threads(me))
            # Only its own thread ever uses it; close() may run on another one.
            conn = get_connection(path, check_same_thread=False)
            self._held[me] = (path, conn)
            return conn

    def close(self) -> None:
        """Close every connection, whichever thread opened it. A later get()
        opens a fresh one, so this must not run while another thread is in the
        middle of a call: it is for shutdown and test teardown."""
        with self._lock:
            self._close(list(self._held))

    def _unusable_threads(self, me: int) -> list[int]:
        """The caller (about to be given another file) and threads that ended."""
        alive = {thread.ident for thread in threading.enumerate()}
        return [ident for ident in self._held if ident == me or ident not in alive]

    def _close(self, idents: list[int]) -> None:
        for ident in idents:
            self._held.pop(ident)[1].close()


def init_db(path: Optional[Path] = None):
    """Create or migrate the schema. Idempotent: runs on every startup."""
    with _connect(path) as conn:
        # WAL is a property of the database file: set once, it persists.
        conn.execute("PRAGMA journal_mode = WAL")
        _create_schema(conn)


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
    CREATE TABLE IF NOT EXISTS story_arcs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        genre TEXT NOT NULL,
        premise TEXT NOT NULL,
        started_at REAL NOT NULL,
        target_panels INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'ACTIVE', -- 'ACTIVE', 'CONCLUDED'
        climax_stage INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT DEFAULT '{}',
        device_id TEXT DEFAULT NULL -- owning device; NULL = pre-attribution row (backfilled)
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS transcripts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp REAL NOT NULL,
        duration_seconds REAL NOT NULL,
        scrambled_text TEXT NOT NULL,
        used_in_comic_id INTEGER DEFAULT NULL,
        device_id TEXT DEFAULT NULL, -- owning device; NULL = pre-attribution row (backfilled)
        FOREIGN KEY (used_in_comic_id) REFERENCES comics(id)
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS comics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issue_number INTEGER NOT NULL UNIQUE,
        arc_id INTEGER,
        title TEXT NOT NULL,
        layout_type TEXT NOT NULL, -- a comic_compositor.LAYOUTS name
        panel_count INTEGER NOT NULL,
        created_at REAL NOT NULL,
        displayed_at REAL DEFAULT NULL,
        status TEXT NOT NULL DEFAULT 'STEALTH_HOLD', -- 'STEALTH_HOLD', 'DISPLAYED'
        silence_seconds_when_displayed REAL DEFAULT NULL,
        script_json TEXT NOT NULL,
        image_path TEXT NOT NULL,
        bin_path TEXT NOT NULL,
        device_id TEXT DEFAULT NULL, -- owning device; NULL = pre-attribution row (backfilled)
        FOREIGN KEY (arc_id) REFERENCES story_arcs(id)
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS key_value (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS devices (
        id TEXT PRIMARY KEY, -- short server-issued id, e.g. "living-room"
        name TEXT NOT NULL, -- user-visible label, renamable
        token_hash TEXT NOT NULL, -- SHA-256; compared constant-time (like WEB_TOKEN)
        created_at REAL NOT NULL,
        last_seen_at REAL DEFAULT NULL
    )
    """)

    # Databases created before the multi-device feature have no device_id columns
    # (CREATE TABLE above only helps fresh files). ALTER is guarded so re-running
    # init_db stays idempotent; SQLite adds a nullable column cheaply, no rewrite.
    for table in ("story_arcs", "transcripts", "comics"):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "device_id" not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN device_id TEXT")

    # Backfill (spec D4): the auto 'default' device owns every row that predates
    # per-device attribution, so a tokenless client on an upgraded database
    # behaves exactly as before. Runs every startup; a no-op once attributed.
    conn.execute(
        "INSERT OR IGNORE INTO devices (id, name, token_hash, created_at) VALUES (?, ?, '', ?)",
        (DEFAULT_DEVICE_ID, DEFAULT_DEVICE_NAME, time.time()),
    )
    for table in ("story_arcs", "transcripts", "comics"):
        conn.execute(f"UPDATE {table} SET device_id = ? WHERE device_id IS NULL", (DEFAULT_DEVICE_ID,))

    for name, table, columns in INDICES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


# issue_number is the global id (files, URLs); each arc is its own series numbered from #1.
COMIC_COLS = ("*, (SELECT COUNT(*) FROM comics c2 WHERE c2.arc_id IS comics.arc_id "
              "AND c2.issue_number <= comics.issue_number) AS series_issue")


class Database:
    def __init__(self, path: Optional[Path] = None):
        """`path` pins this instance to one file. None (the module-level `db`)
        follows the module global DB_PATH on every call, so DB_PATH can be
        re-pointed after construction."""
        self._path = path
        self._connections = ThreadConnections()
        init_db(path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One unit of work on the calling thread's reused connection: commit
        on success, roll back on error, leave it open for the next call."""
        conn = self._connections.get(self._path if self._path is not None else DB_PATH)
        with conn:
            yield conn

    def close(self) -> None:
        """Close the connections this instance holds (it reopens on next use)."""
        self._connections.close()

    # --- Story Arc Methods ---
    def get_active_arc(self, device_id: str) -> Optional[Dict[str, Any]]:
        """The one active arc of this device — N devices hold N active arcs at once."""
        with self._connect() as conn:
            row = conn.execute("""
                SELECT *, (SELECT COALESCE(SUM(panel_count), 0) FROM comics WHERE arc_id = story_arcs.id) AS panels_used
                FROM story_arcs WHERE status = 'ACTIVE' AND device_id = ? ORDER BY id DESC LIMIT 1
            """, (device_id,)).fetchone()
        return dict(row) if row else None

    def create_arc(self, title: str, genre: str, premise: str, target_panels: int, device_id: str,
                   metadata: Dict[str, Any] = None) -> int:
        self.conclude_active_arcs(device_id)  # this device's previous arc — never another device's
        with self._connect() as conn:
            cursor = conn.execute("""
                INSERT INTO story_arcs (title, genre, premise, started_at, target_panels, status, metadata_json, device_id)
                VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
            """, (title, genre, premise, time.time(), target_panels, json.dumps(metadata or {}), device_id))
            return cursor.lastrowid

    def update_arc_climax(self, arc_id: int, stage: int):
        with self._connect() as conn:
            conn.execute("UPDATE story_arcs SET climax_stage = ? WHERE id = ?", (stage, arc_id))

    def conclude_arc(self, arc_id: int):
        """Conclude one arc and wipe the room lines it used:
        the transcript rows and each comic's copy in its script."""
        self._conclude_arcs("id = ?", (arc_id,))

    def conclude_active_arcs(self, device_id: str):
        """Conclude every ACTIVE arc owned by one device — the scoped form create_arc
        uses, so device B's new arc never ends device A's story."""
        self._conclude_arcs("status = 'ACTIVE' AND device_id = ?", (device_id,))

    def _conclude_arcs(self, where: str, params: tuple):
        """Shared conclusion body: wipe the arcs' transcript rows and each comic's
        copy of the dialogue in its script, then mark the arcs CONCLUDED."""
        arcs = f"SELECT id FROM story_arcs WHERE {where}"
        with self._connect() as conn:
            conn.execute(f"DELETE FROM transcripts WHERE used_in_comic_id IN "
                         f"(SELECT id FROM comics WHERE arc_id IN ({arcs}))", params)
            conn.execute(f"UPDATE comics SET script_json = json_remove(script_json, '$.dialogue_used') "
                         f"WHERE arc_id IN ({arcs})", params)
            conn.execute(f"UPDATE story_arcs SET status = 'CONCLUDED' WHERE {where}", params)

    # --- Transcript Methods ---
    def save_transcript(self, timestamp: float, duration_seconds: float, scrambled_text: str,
                        device_id: str) -> int:
        """Store one mined line, attributed to the device whose pipeline heard it.
        The device is required: a NULL row would be invisible to every device-scoped
        query until the next restart backfills it — a silent attribution bug."""
        with self._connect() as conn:
            cursor = conn.execute("""
                INSERT INTO transcripts (timestamp, duration_seconds, scrambled_text, device_id)
                VALUES (?, ?, ?, ?)
            """, (timestamp, duration_seconds, scrambled_text, device_id))
            return cursor.lastrowid

    @staticmethod
    def _unprocessed_filter(device_id: Optional[str]) -> tuple[str, tuple]:
        """WHERE clause and params selecting unconsumed lines: one device's when
        given, every device's otherwise."""
        if device_id:
            return "used_in_comic_id IS NULL AND device_id = ?", (device_id,)
        return "used_in_comic_id IS NULL", ()

    def get_unprocessed_transcripts(self, device_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Unconsumed rows, oldest first. One device's lines when given (what a
        generation cycle consumes and what due-ness counts); every device's
        lines when no device is passed (debug surfaces)."""
        where, params = self._unprocessed_filter(device_id)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM transcripts WHERE {where} ORDER BY timestamp ASC", params).fetchall()
        return [dict(r) for r in rows]

    def count_unprocessed_transcripts(self, device_id: Optional[str] = None) -> int:
        """How many rows get_unprocessed_transcripts would return, without
        loading them — what a due-ness check on every scheduler tick needs."""
        where, params = self._unprocessed_filter(device_id)
        with self._connect() as conn:
            return conn.execute(f"SELECT COUNT(*) FROM transcripts WHERE {where}", params).fetchone()[0]

    def mark_transcripts_used(self, transcript_ids: List[int], comic_id: int):
        if not transcript_ids:
            return
        placeholders = ",".join("?" for _ in transcript_ids)
        with self._connect() as conn:
            conn.execute(f"UPDATE transcripts SET used_in_comic_id = ? WHERE id IN ({placeholders})",
                         [comic_id] + transcript_ids)

    # --- Comic Methods ---
    def get_next_issue_number(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT COALESCE(MAX(issue_number), 0) + 1 FROM comics").fetchone()[0]

    def save_comic(self, issue_number: int, arc_id: Optional[int], title: str, layout_type: str,
                   panel_count: int, script_json: Dict[str, Any], image_path: str, bin_path: str) -> int:
        with self._connect() as conn:
            # The comic inherits its arc's device, so attribution cannot drift from the
            # story it continues (None only for a missing arc: pre-attribution semantics).
            arc = conn.execute("SELECT device_id FROM story_arcs WHERE id = ?", (arc_id,)).fetchone()
            device_id = arc["device_id"] if arc else None
            cursor = conn.execute("""
                INSERT INTO comics (issue_number, arc_id, title, layout_type, panel_count,
                                    created_at, status, script_json, image_path, bin_path, device_id)
                VALUES (?, ?, ?, ?, ?, ?, 'STEALTH_HOLD', ?, ?, ?, ?)
            """, (issue_number, arc_id, title, layout_type, panel_count, time.time(),
                  json.dumps(script_json), str(image_path), str(bin_path), device_id))
            return cursor.lastrowid

    def get_stealth_hold_comic(self, device_id: str) -> Optional[Dict[str, Any]]:
        """This device's oldest held comic. Device-scoped so a per-device dispatcher
        slot can never pick up, and release onto, another device's reveal."""
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {COMIC_COLS} FROM comics WHERE status = 'STEALTH_HOLD' AND device_id = ? "
                f"ORDER BY id ASC LIMIT 1", (device_id,)).fetchone()
        return dict(row) if row else None

    def mark_comic_displayed(self, comic_id: int, silence_seconds: float):
        with self._connect() as conn:
            conn.execute("""
                UPDATE comics
                SET status = 'DISPLAYED', displayed_at = ?, silence_seconds_when_displayed = ?
                WHERE id = ?
            """, (time.time(), silence_seconds, comic_id))

    def get_current_displayed_comic(self, device_id: str) -> Optional[Dict[str, Any]]:
        """This device's latest DISPLAYED issue — each panel shows its own comic."""
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {COMIC_COLS} FROM comics WHERE status = 'DISPLAYED' AND device_id = ? "
                f"ORDER BY displayed_at DESC LIMIT 1", (device_id,)).fetchone()
        return dict(row) if row else None

    def get_recent_comics(self, limit: int = 20, device_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Comics newest-first. One device's issues when given (what its display
        and due-ness read); the whole archive when no device is passed."""
        with self._connect() as conn:
            if device_id:
                rows = conn.execute(f"SELECT {COMIC_COLS} FROM comics WHERE device_id = ? "
                                    f"ORDER BY issue_number DESC LIMIT ?", (device_id, limit)).fetchall()
            else:
                rows = conn.execute(f"SELECT {COMIC_COLS} FROM comics ORDER BY issue_number DESC LIMIT ?",
                                    (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_comic(self, issue_number: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(f"SELECT {COMIC_COLS} FROM comics WHERE issue_number = ?",
                               (issue_number,)).fetchone()
        return dict(row) if row else None

    def get_arcs(self, device_id: Optional[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Arcs oldest first, attributed to their device, each with its issues
        (no scripts) for the reader. Every arc by default; one device's when
        `device_id` is given; only the newest `limit` of those when set."""
        where, params = ("WHERE device_id = ?", [device_id]) if device_id else ("", [])
        tail = ""
        if limit is not None:
            tail, params = " LIMIT ?", [*params, limit]
        with self._connect() as conn:
            newest_first = conn.execute(
                "SELECT id, title, genre, premise, status, metadata_json, device_id "
                f"FROM story_arcs {where} ORDER BY id DESC{tail}", params).fetchall()
            arcs = [dict(r) for r in reversed(newest_first)]
            for arc in arcs:
                arc["comics"] = [dict(r) for r in conn.execute(
                    "SELECT issue_number, title, layout_type, panel_count, status, created_at, "
                    "ROW_NUMBER() OVER (ORDER BY issue_number) AS series_issue FROM comics "
                    "WHERE arc_id = ? ORDER BY issue_number", (arc["id"],))]
        return arcs

    def get_arc_comics(self, arc_id: int) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(f"SELECT {COMIC_COLS} FROM comics WHERE arc_id = ? ORDER BY issue_number ASC",
                                (arc_id,)).fetchall()
        return [dict(r) for r in rows]

    # --- Key-Value State Methods ---
    def set_state(self, key: str, value: str):
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO key_value (key, value) VALUES (?, ?)", (key, value))

    def get_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM key_value WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    # --- Device Registry Methods ---
    # Persistence only: the token arrives pre-hashed and is never selected back
    # out (devices.py owns hashing; check_device_token_hash compares in place).
    def get_device(self, device_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
        return dict(row) if row else None

    def get_devices(self) -> List[Dict[str, Any]]:
        """Every registered device, oldest first (the auto 'default' leads)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM devices ORDER BY created_at, id").fetchall()
        return [dict(r) for r in rows]

    def create_device(self, device_id: str, name: str, token_hash: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO devices (id, name, token_hash, created_at) VALUES (?, ?, ?, ?)",
                (device_id, name, token_hash, time.time()),
            )

    def rename_device(self, device_id: str, name: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("UPDATE devices SET name = ? WHERE id = ?", (name, device_id))
            return cursor.rowcount > 0

    def touch_device(self, device_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (time.time(), device_id))

    def check_device_token_hash(self, device_id: str, token_hash: str) -> bool:
        """Constant-time compare of a presented token's hash against the stored
        one; False for an unknown device (existence is not secret on the tailnet,
        the token itself is — and this never confirms a wrong token)."""
        with self._connect() as conn:
            row = conn.execute("SELECT token_hash FROM devices WHERE id = ?", (device_id,)).fetchone()
        return row is not None and hmac.compare_digest(row["token_hash"], token_hash)


db = Database()
