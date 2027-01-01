"""Binary comic routes: byte-exact for the firmware, read off the event loop.

/api/comics/{n}/bin is the 48,000-byte 1-bit page; /api/comics/{n}/color.bin/{part}
is one 48,000-byte quarter of the 192,000-byte Spectra 6 image, read as a slice
rather than by loading the whole file per part.
"""
import threading

import pytest
from fastapi.testclient import TestClient

import server.main as main_module
from server.main import app

PART = 48_000
MONO = bytes(i % 251 for i in range(PART))
COLOR = bytes((i * 7 + i // PART) % 256 for i in range(4 * PART))


@pytest.fixture
def comics_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "COMICS_DIR", tmp_path)
    (tmp_path / "issue_0007.bin").write_bytes(MONO)
    (tmp_path / "issue_0007_color.bin").write_bytes(COLOR)
    return tmp_path


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def reads(monkeypatch):
    """Every file read the handlers make: (name, offset, bytes returned, thread)."""
    seen = []
    real = main_module._read_bin

    def spy(path, offset=0, size=-1):
        data = real(path, offset, size)
        seen.append((path.name, offset, len(data), threading.current_thread()))
        return data

    monkeypatch.setattr(main_module, "_read_bin", spy)
    return seen


def test_bin_returns_the_exact_bytes_and_content_length(client, comics_dir):
    reply = client.get("/api/comics/7/bin")
    assert reply.status_code == 200
    assert reply.content == MONO
    assert reply.headers["content-length"] == "48000"
    assert reply.headers["content-type"] == "application/octet-stream"


def test_missing_bin_is_a_404(client, comics_dir):
    reply = client.get("/api/comics/8/bin")
    assert reply.status_code == 404
    assert reply.json() == {"detail": "Issue #8 BIN not found"}


def test_full_color_bin_is_unchanged(client, comics_dir):
    reply = client.get("/api/comics/7/color.bin")
    assert reply.content == COLOR
    assert reply.headers["content-length"] == "192000"


@pytest.mark.parametrize("part", [0, 1, 2, 3])
def test_color_part_is_its_quarter(client, comics_dir, part):
    reply = client.get(f"/api/comics/7/color.bin/{part}")
    assert reply.status_code == 200
    assert reply.content == COLOR[part * PART:(part + 1) * PART]
    assert reply.headers["content-length"] == "48000"
    assert reply.headers["content-type"] == "application/octet-stream"


@pytest.mark.parametrize("part", [-1, 4, 99])
def test_color_part_outside_the_image_is_a_404(client, comics_dir, part):
    assert client.get(f"/api/comics/7/color.bin/{part}").status_code == 404


def test_color_part_of_a_missing_issue_is_a_404(client, comics_dir):
    assert client.get("/api/comics/8/color.bin/0").status_code == 404


def test_part_handler_reads_only_its_slice(client, comics_dir, reads):
    client.get("/api/comics/7/color.bin/2")
    assert [(name, offset, size) for name, offset, size, _ in reads] == [
        ("issue_0007_color.bin", 2 * PART, PART)]


def test_handlers_read_files_off_the_event_loop(client, comics_dir, reads, monkeypatch):
    loop_threads = []
    real_color_path = main_module._color_bin_path

    async def noting_loop_thread(issue_number):
        loop_threads.append(threading.current_thread())
        return await real_color_path(issue_number)

    monkeypatch.setattr(main_module, "_color_bin_path", noting_loop_thread)
    for url in ("/api/comics/7/bin", "/api/comics/7/color.bin", "/api/comics/7/color.bin/1"):
        assert client.get(url).status_code == 200
    assert len(reads) == 3 and loop_threads
    assert all(thread not in loop_threads for *_, thread in reads)
