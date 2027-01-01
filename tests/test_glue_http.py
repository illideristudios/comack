"""HTTP glue in server/main.py: static assets that are always revalidated, panel-art
availability in the comic payloads, and a database closed at shutdown."""
import tempfile
from pathlib import Path

import pytest
import server.storage as st
from fastapi.testclient import TestClient

from server import main as main_module
from server.generation import runtime
from server.generation.composition import Stages
from server.pipelines import PipelineRegistry


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    """An empty database and comics directory."""
    monkeypatch.setattr(st, "DB_PATH", Path(tempfile.mkdtemp()) / "http.db")
    st.init_db()
    monkeypatch.setattr(main_module, "pipelines", PipelineRegistry())
    monkeypatch.setattr(main_module, "COMICS_DIR", tmp_path)
    return tmp_path


# --- (10) static assets are revalidated on every load ---

@pytest.mark.parametrize("path", ["/static/css/app.css", "/static/js/main.js"])
def test_static_assets_must_be_revalidated(client, path):
    first = client.get(path)
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-cache"
    assert first.headers["etag"]

    again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", ["/", "/reader"])
def test_the_pages_themselves_must_be_revalidated(client, path):
    page = client.get(path)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-cache"


def test_a_missing_static_file_is_still_a_404(client):
    assert client.get("/static/js/no-such-module.js").status_code == 404


# --- (11) which panels have raw art, without probing for 404s ---

def comic(issue: int, panel_count: int, device_id: str = st.DEFAULT_DEVICE_ID, displayed: bool = True) -> int:
    arc = st.db.get_active_arc(device_id)
    arc_id = arc["id"] if arc else st.db.create_arc("Show", "genre", "premise", 30, device_id)
    comic_id = st.db.save_comic(issue_number=issue, arc_id=arc_id, title=f"Issue {issue}", layout_type="grid",
                                panel_count=panel_count, script_json={}, image_path="x.png", bin_path="x.bin")
    if displayed:
        st.db.mark_comic_displayed(comic_id, 0.0)
    return comic_id


def save_panels(comics_dir: Path, issue: int, *panels: int) -> None:
    for panel in panels:
        (comics_dir / f"issue_{issue:04d}_panel{panel}.png").write_bytes(b"\x89PNG")


def test_history_lists_the_panels_that_have_raw_art(client, fresh):
    comic(1, panel_count=3)
    comic(2, panel_count=4)
    save_panels(fresh, 1, 1, 3)  # panel 2 was procedural
    save_panels(fresh, 2, 5)     # beyond the issue's panel count: not one of its panels

    history = {c["issue_number"]: c for c in client.get("/api/comics/history").json()}

    assert history[1]["panel_art"] == [1, 3]
    assert history[2]["panel_art"] == []
    assert history[1]["panel_count"] == 3 and history[1]["title"] == "Issue 1"  # the row is otherwise as stored
    for panel in history[1]["panel_art"]:
        assert client.get(f"/api/comics/1/panel{panel}.png").status_code == 200
    assert client.get("/api/comics/1/panel2.png").status_code == 404


def test_the_current_comic_carries_panel_art_everywhere_the_views_read_it(client, fresh):
    comic(7, panel_count=2)
    save_panels(fresh, 7, 2)

    assert client.get("/api/comics/current").json()["panel_art"] == [2]
    assert client.get("/api/status").json()["current_comic"]["panel_art"] == [2]
    (device,) = [d for d in client.get("/api/devices").json()["devices"] if d["id"] == st.DEFAULT_DEVICE_ID]
    assert device["current_comic"]["panel_art"] == [2]


def test_no_displayed_comic_is_still_null_and_404(client, fresh):
    assert client.get("/api/status").json()["current_comic"] is None
    assert client.get("/api/comics/current").status_code == 404


# --- (4) shutdown closes the database ---

def test_shutdown_closes_the_database_and_it_reopens_on_use(fresh, monkeypatch):
    async def no_first_comic(device_id=st.DEFAULT_DEVICE_ID):
        return None

    closes = []
    real_close = st.db.close
    monkeypatch.setattr(st.db, "close", lambda: closes.append(1) or real_close())
    monkeypatch.setattr(main_module, "_trigger_cycle_and_dispatch", no_first_comic)
    monkeypatch.setattr(main_module, "pools", lambda: None)
    runtime.configure(Stages(stt=object(), miner=None, story=None, image=None, names={}))

    with TestClient(main_module.app) as client:
        assert client.get("/api/status").status_code == 200
        assert closes == []

    assert closes == [1]
    assert st.db.get_recent_comics() == []  # a later call opens a fresh connection
