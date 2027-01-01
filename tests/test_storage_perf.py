"""Database reuses one SQLite connection per (thread, file) instead of opening
one per call: steady-state work opens nothing, a re-pointed DB_PATH replaces
the connection, and Database.close() leaves none open."""
import asyncio
import sqlite3
import threading

import pytest

import server.storage as st


@pytest.fixture
def opened(monkeypatch):
    """Every connection sqlite3.connect hands out from here on."""
    connections = []
    real_connect = sqlite3.connect

    def recording_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        connections.append(conn)
        return conn

    monkeypatch.setattr(st.sqlite3, "connect", recording_connect)
    return connections


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "perf.db")
    database = st.Database()
    yield database
    database.close()


def is_closed(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def in_thread(work):
    """Run `work` on a thread that has ended by the time this returns."""
    results = []
    thread = threading.Thread(target=lambda: results.append(work()))
    thread.start()
    thread.join()
    return results[0]


def test_steady_state_operations_open_no_connection(db, opened):
    db.get_state("warm-up")
    del opened[:]

    for n in range(25):
        db.set_state("k", str(n))
        assert db.get_state("k") == str(n)
        db.count_unprocessed_transcripts("kitchen")
        db.get_devices()

    assert opened == []


def test_first_use_opens_exactly_one_connection(db, opened):
    db.set_state("a", "1")
    db.get_state("a")

    assert len(opened) == 1 and not is_closed(opened[0])


def test_repointed_DB_PATH_replaces_the_connection_and_closes_the_old_one(db, opened, monkeypatch, tmp_path):
    db.set_state("where", "first")
    (first,) = opened

    monkeypatch.setattr(st, "DB_PATH", tmp_path / "second.db")
    st.init_db()
    del opened[:]
    assert db.get_state("where") is None
    db.set_state("where", "second")

    assert is_closed(first)
    assert len(opened) == 1 and not is_closed(opened[0])
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "perf.db")
    assert db.get_state("where") == "first"
    assert is_closed(opened[0])


def test_two_databases_never_share_a_connection(db, opened, tmp_path):
    other = st.Database(tmp_path / "other.db")
    del opened[:]
    db.set_state("who", "default")
    other.set_state("who", "other")

    assert (db.get_state("who"), other.get_state("who")) == ("default", "other")
    assert len(opened) == 2
    other.close()
    assert [is_closed(conn) for conn in opened] == [False, True]


def test_close_closes_the_connections_of_every_thread_and_the_database_reopens(db, opened):
    db.set_state("k", "main")
    stop = threading.Event()
    used = threading.Event()

    def worker():
        db.get_state("k")
        used.set()
        stop.wait(5)

    thread = threading.Thread(target=worker)
    thread.start()
    assert used.wait(5)
    try:
        assert len(opened) == 2

        db.close()

        assert all(is_closed(conn) for conn in opened)
        assert db.get_state("k") == "main"  # usable again: reopened on demand
        assert len(opened) == 3
    finally:
        stop.set()
        thread.join()


def test_connection_of_an_ended_thread_is_closed_when_the_next_one_opens(db, opened):
    assert in_thread(lambda: db.get_state("k", "none")) == "none"
    (orphan,) = opened

    db.get_state("k")  # this thread's first use opens, and sweeps the orphan

    assert is_closed(orphan)
    assert len(opened) == 2


def test_event_loop_thread_and_to_thread_workers_both_work_and_reuse(db, opened):
    workers = set()

    def on_worker(call, *args):
        workers.add(threading.get_ident())
        return call(*args)

    async def scenario():
        db.set_state("loop", "1")
        for n in range(20):
            await asyncio.to_thread(on_worker, db.set_state, "worker", str(n))
            assert db.get_state("worker") == str(n)
        return await asyncio.to_thread(on_worker, db.get_state, "loop")

    assert asyncio.run(scenario()) == "1"
    # One for the loop thread and one per worker thread, however many calls each
    # made (the pool usually reuses one idle worker, now and then it starts a second).
    assert workers and threading.get_ident() not in workers
    assert len(opened) == 1 + len(workers)


def test_failed_write_on_a_reused_connection_rolls_back_and_the_connection_stays_usable(db, opened):
    db.create_device("kitchen", "Kitchen", "hash")
    with pytest.raises(sqlite3.IntegrityError):
        db.create_device("kitchen", "Again", "hash")

    assert db.get_device("kitchen")["name"] == "Kitchen"
    assert len(opened) == 1 and not opened[0].in_transaction


def test_failed_unit_of_work_leaves_nothing_for_the_next_call_to_commit(db):
    """A reused connection outlives the failed call, so its half-done work must
    be rolled back there and then: the next call's commit would publish it."""
    db.create_device("kitchen", "Kitchen", "hash")
    with pytest.raises(sqlite3.IntegrityError):
        with db._connect() as conn:
            conn.execute("INSERT INTO key_value (key, value) VALUES ('half', 'done')")
            conn.execute("INSERT INTO devices (id, name, token_hash, created_at) VALUES ('kitchen', 'Again', 'h', 0)")

    db.set_state("later", "ok")  # commits on the same connection

    assert db.get_state("half") is None
    assert in_thread(lambda: db.get_state("half")) is None  # nor visible to another connection
