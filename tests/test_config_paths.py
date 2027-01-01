"""Where the server keeps its data and reads its .env.

The paths are resolved when server.config is imported, so every case runs in a
fresh interpreter: that is the only way to exercise the import-time behaviour.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

PROBE = """
import json
import server.config as config
import server.storage as storage
print(json.dumps({
    "data": str(config.DATA_DIR), "comics": str(config.COMICS_DIR),
    "audio": str(config.AUDIO_DIR), "env_file": str(config.ENV_FILE),
    "db": str(storage.DB_PATH), "port": config.settings.PORT,
}))
"""


def run_python(code: str, **overrides: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMACK_")}
    env.update(overrides)
    done = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def repo_data_listing() -> set[str]:
    return {str(p.relative_to(REPO)) for p in (REPO / "data").rglob("*")}


def test_COMACK_DATA_DIR_moves_db_comics_and_audio_and_creates_nothing_in_repo(tmp_path):
    data_dir = tmp_path / "elsewhere"
    before = repo_data_listing()

    seen = run_python(PROBE, COMACK_DATA_DIR=str(data_dir))

    assert seen["data"] == str(data_dir)
    assert seen["comics"] == str(data_dir / "comics")
    assert seen["audio"] == str(data_dir / "audio")
    assert seen["db"] == str(data_dir / "comack.db")
    assert (data_dir / "comics").is_dir() and (data_dir / "audio").is_dir()
    assert (data_dir / "comack.db").is_file()
    assert repo_data_listing() == before


def test_COMACK_ENV_FILE_is_read_and_is_where_persist_env_updates_writes(tmp_path):
    env_file = tmp_path / "custom.env"
    env_file.write_text("PORT=9123\n", encoding="utf-8")
    code = PROBE + """
import os
from server import config_api
# A regression must fail here, not write into the developer's real .env.
assert str(config_api.ENV_FILE) == os.environ["COMACK_ENV_FILE"], config_api.ENV_FILE
written = config_api.persist_env_updates({"HOST": "127.0.0.1"})
print(json.dumps({"port": config.settings.PORT, "env_file": str(config.ENV_FILE), "written": str(written)}))
"""

    seen = run_python(code, COMACK_ENV_FILE=str(env_file), COMACK_DATA_DIR=str(tmp_path / "data"))

    assert seen["port"] == 9123
    assert seen["env_file"] == seen["written"] == str(env_file)
    assert env_file.read_text(encoding="utf-8").splitlines() == ["PORT=9123", "HOST=127.0.0.1"]


def test_defaults_unchanged_without_overrides():
    seen = run_python(PROBE)

    assert seen["data"] == str(REPO / "data")
    assert seen["comics"] == str(REPO / "data" / "comics")
    assert seen["audio"] == str(REPO / "data" / "audio")
    assert seen["db"] == str(REPO / "data" / "comack.db")
    assert seen["env_file"] == str(REPO / ".env")
