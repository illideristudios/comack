"""SQLite hygiene: connections close, WAL, indices, migration, and the
path-injection seam (explicit path vs. the module-level DB_PATH default)."""
import sqlite3
from pathlib import Path

import pytest

import server.storage as st


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "engine.db")
    return st.Database()


def test_no_connection_is_left_open_after_integrity_error_and_close(db, monkeypatch):
    opened = []
    real_connect = sqlite3.connect

    def recording_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(st.sqlite3, "connect", recording_connect)
    db.create_device("kitchen", "Kitchen", "hash")
    with pytest.raises(sqlite3.IntegrityError):
        db.create_device("kitchen", "Again", "hash")
    assert db.get_device("kitchen")["name"] == "Kitchen"  # the failed insert rolled back

    db.close()

    assert len(opened) == 1  # reused, not one per call
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


def test_journal_mode_is_wal_and_busy_timeout_set(db, monkeypatch):
    assert st.BUSY_TIMEOUT_MS == 5000
    # sqlite3.connect's own default timeout is also 5000 ms, so reading 5000
    # back would pass without the PRAGMA: a distinct value proves it is applied.
    monkeypatch.setattr(st, "BUSY_TIMEOUT_MS", 4321)
    with st.get_connection() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 4321
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    conn.close()


def index_columns(path: Path) -> set[tuple]:
    conn = sqlite3.connect(path)
    try:
        names = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%'")]
        found = set()
        for name in names:
            table = conn.execute("SELECT tbl_name FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
            found.add((table, *(row[2] for row in conn.execute(f"PRAGMA index_info({name})"))))
        return found
    finally:
        conn.close()


EXPECTED_INDICES = {
    ("comics", "device_id", "status", "displayed_at"),
    ("comics", "arc_id", "issue_number"),
    ("transcripts", "device_id", "used_in_comic_id", "timestamp"),
    ("story_arcs", "device_id", "status"),
}


def test_expected_indices_exist(db):
    assert index_columns(st.DB_PATH) == EXPECTED_INDICES


def test_database_created_without_device_id_columns_is_migrated(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE story_arcs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
            genre TEXT NOT NULL, premise TEXT NOT NULL, started_at REAL NOT NULL,
            target_panels INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'ACTIVE',
            climax_stage INTEGER NOT NULL DEFAULT 0, metadata_json TEXT DEFAULT '{}');
        CREATE TABLE transcripts (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL,
            duration_seconds REAL NOT NULL, scrambled_text TEXT NOT NULL,
            used_in_comic_id INTEGER DEFAULT NULL);
        CREATE TABLE comics (id INTEGER PRIMARY KEY AUTOINCREMENT, issue_number INTEGER NOT NULL UNIQUE,
            arc_id INTEGER, title TEXT NOT NULL, layout_type TEXT NOT NULL, panel_count INTEGER NOT NULL,
            created_at REAL NOT NULL, displayed_at REAL DEFAULT NULL,
            status TEXT NOT NULL DEFAULT 'STEALTH_HOLD', silence_seconds_when_displayed REAL DEFAULT NULL,
            script_json TEXT NOT NULL, image_path TEXT NOT NULL, bin_path TEXT NOT NULL);
        INSERT INTO story_arcs (title, genre, premise, started_at, target_panels) VALUES ('Old', 'Noir', 'p', 0, 10);
        INSERT INTO transcripts (timestamp, duration_seconds, scrambled_text) VALUES (1, 1, 'old line');
    """)
    conn.commit()
    conn.close()

    db = st.Database(path)

    assert db.get_active_arc(st.DEFAULT_DEVICE_ID)["title"] == "Old"
    assert [t["scrambled_text"] for t in db.get_unprocessed_transcripts(st.DEFAULT_DEVICE_ID)] == ["old line"]
    assert index_columns(path) == EXPECTED_INDICES


def test_count_unprocessed_transcripts_matches_len_of_list(db):
    arc = db.create_arc("A", "A", "p", 10, "kitchen")
    comic = db.save_comic(1, arc, "A1", "splash", 1, {}, "a", "b")
    used = db.save_transcript(1, 1, "used", "kitchen")
    db.mark_transcripts_used([used], comic)
    for n in range(3):
        db.save_transcript(2 + n, 1, f"kitchen {n}", "kitchen")
    db.save_transcript(9, 1, "studio", "studio")

    for device in ("kitchen", "studio", "nowhere", None):
        assert db.count_unprocessed_transcripts(device) == len(db.get_unprocessed_transcripts(device))
    assert db.count_unprocessed_transcripts("kitchen") == 3
    assert db.count_unprocessed_transcripts() == 4


def test_database_accepts_explicit_path_and_default_still_follows_module_DB_PATH(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "first.db")
    default = st.Database()
    explicit = st.Database(tmp_path / "pinned.db")
    default.set_state("where", "first")
    explicit.set_state("where", "pinned")

    monkeypatch.setattr(st, "DB_PATH", tmp_path / "second.db")
    st.init_db()

    assert default.get_state("where") is None       # followed DB_PATH to second.db
    assert explicit.get_state("where") == "pinned"  # stayed put
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "first.db")
    assert default.get_state("where") == "first"
    assert (tmp_path / "pinned.db").is_file()


def test_get_arcs_device_filter_and_limit(db):
    for n in range(3):
        db.create_arc(f"K{n}", "g", "p", 10, "kitchen")
    studio = db.create_arc("S0", "g", "p", 10, "studio")
    db.save_comic(1, studio, "S0 #1", "splash", 1, {}, "a", "b")

    assert [a["title"] for a in db.get_arcs()] == ["K0", "K1", "K2", "S0"]
    assert [a["title"] for a in db.get_arcs(device_id="kitchen")] == ["K0", "K1", "K2"]
    assert [a["title"] for a in db.get_arcs(device_id="kitchen", limit=2)] == ["K1", "K2"]  # newest two, oldest first
    assert [a["title"] for a in db.get_arcs(limit=1)] == ["S0"]
    assert [c["series_issue"] for c in db.get_arcs(device_id="studio")[0]["comics"]] == [1]
    assert db.get_arcs(device_id="nowhere") == []
