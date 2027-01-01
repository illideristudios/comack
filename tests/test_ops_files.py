"""The launchers and packaging files a new user touches first: systemd unit,
Dockerfile, shell scripts, presets, dependency manifests.

Scripts are run for real, against stub tools on PATH and throwaway trees, so
nothing here needs Docker, systemd, rsync, espflash or a network.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from dotenv import dotenv_values

from server.config import Settings

ROOT = Path(__file__).resolve().parent.parent
BASH = "/bin/bash"  # stock macOS bash is 3.2: the strictest one the scripts must survive
PRESETS = sorted((ROOT / "presets").glob("*.env"))


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def tracked(pattern: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", pattern],
                         check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def write_stub(directory: Path, name: str, body: str) -> Path:
    """An executable shell stub standing in for a real tool."""
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / name
    stub.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return stub


def run(args, *, cwd=None, path_prefix: Path | None = None, env=None, stdin=""):
    full_env = {**os.environ, **(env or {})}
    if path_prefix is not None:
        full_env["PATH"] = f"{path_prefix}{os.pathsep}{full_env['PATH']}"
    return subprocess.run([str(a) for a in args], cwd=cwd, env=full_env, input=stdin,
                          capture_output=True, text=True, timeout=60)


def venv_without_pip(tree: Path, log: Path, installed: Path) -> None:
    """A venv as `uv venv` makes it: a python with no pip module. It reports Comack as
    installed once `installed` exists."""
    write_stub(tree / ".venv" / "bin", "python",
               f'echo "python $*" >> "{log}"\n'
               f'case "$*" in\n'
               f'  "-m pip"*) echo "No module named pip" >&2; exit 1 ;;\n'
               f'  *importlib.metadata*) [ -f "{installed}" ]; exit ;;\n'
               f'esac\necho "ARGS=$*"\n')


def uv_stub(stubs: Path, log: Path, installed: Path) -> None:
    write_stub(stubs, "uv", f'echo "uv $*" >> "{log}"\ntouch "{installed}"\n')


SYSTEM_PATH = "/usr/bin:/bin"  # no uv, no pip: only what every machine has


# ── systemd unit ─────────────────────────────────────────────────────────────

def test_unit_lets_a_fresh_install_download_models():
    assert "HF_HUB_OFFLINE" not in read("comack.service")


def test_unit_starts_through_the_settings_aware_launcher():
    exec_start = re.search(r"^ExecStart=(.*)$", read("comack.service"), re.M).group(1)
    assert exec_start.endswith("/.venv/bin/python -m server")
    assert "--host" not in exec_start and "--port" not in exec_start


def test_unit_waits_for_the_network_to_be_online():
    unit = read("comack.service")
    assert re.search(r"^After=network-online\.target$", unit, re.M)
    assert re.search(r"^Wants=network-online\.target$", unit, re.M)


# ── scripts/setup.sh ─────────────────────────────────────────────────────────

@pytest.fixture
def setup_tree(tmp_path):
    """A throwaway checkout holding just what setup.sh reads, with a venv whose
    python accepts every command (so nothing is created or installed)."""
    tree = tmp_path / "checkout"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "setup.sh", tree / "scripts" / "setup.sh")
    for name in ("comack.service", ".env.example"):
        shutil.copy(ROOT / name, tree / name)
    log = tree / "python-calls.log"
    write_stub(tree / ".venv" / "bin", "python", f'echo "$@" >> "{log}"\nexit 0\n')
    # setup.sh checks the machine's python3 before anything else; stand in the
    # interpreter running the tests, so an old system python3 does not fail them.
    write_stub(tmp_path / "stubs", "python3", f'exec "{sys.executable}" "$@"\n')
    return tree


def run_setup(tree: Path, *flags: str, env=None):
    return run([BASH, tree / "scripts" / "setup.sh", *flags], cwd=tree, path_prefix=tree.parent / "stubs", env=env)


def test_setup_renders_a_unit_that_honours_settings(setup_tree):
    result = run_setup(setup_tree, "--no-systemd")

    assert result.returncode == 0, result.stderr
    rendered = (setup_tree / "comack.service.rendered").read_text(encoding="utf-8")
    assert f"ExecStart={setup_tree.resolve()}/.venv/bin/python -m server\n" in rendered
    assert f"WorkingDirectory={setup_tree.resolve()}\n" in rendered
    assert "your-user" not in rendered
    assert "HF_HUB_OFFLINE" not in rendered


def test_setup_no_systemd_never_asks_for_root(setup_tree, tmp_path):
    called = tmp_path / "root-was-used"
    stubs = tmp_path / "stubs"
    for tool in ("sudo", "systemctl"):
        write_stub(stubs, tool, f'touch "{called}"\nexit 0\n')

    result = run_setup(setup_tree, "--no-systemd")

    assert result.returncode == 0, result.stderr
    assert not called.exists()
    assert "--no-systemd" in result.stdout


def test_setup_no_systemd_next_steps_do_not_mention_systemctl(setup_tree):
    result = run_setup(setup_tree, "--no-systemd")

    next_steps = result.stdout.split("Next steps:", 1)[1]
    assert "systemctl" not in next_steps
    assert "./run_server.sh" in next_steps


def test_setup_dev_installs_the_dev_extra(setup_tree):
    # "is it installed?" answers no, so the install commands actually run.
    log = setup_tree / "python-calls.log"
    write_stub(setup_tree / ".venv" / "bin", "python",
               f'echo "$@" >> "{log}"\ncase "$*" in *importlib.metadata*) exit 1 ;; esac\nexit 0\n')

    result = run_setup(setup_tree, "--dev", "--no-systemd")

    assert result.returncode == 0, result.stderr
    assert "-m pip install -e .[dev]" in log.read_text(encoding="utf-8")


def test_setup_installs_with_uv_into_a_venv_that_has_no_pip(setup_tree, tmp_path):
    log = setup_tree / "calls.log"
    venv_without_pip(setup_tree, log, installed=setup_tree / "never")  # every "installed?" says no
    uv_stub(tmp_path / "stubs", log, installed=setup_tree / "uv-ran")

    result = run_setup(setup_tree, "--dev", "--no-systemd")

    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8")
    assert "uv pip install --python .venv/bin/python -e .\n" in calls
    assert "uv pip install --python .venv/bin/python -e .[dev]\n" in calls
    assert "python -m pip install" not in calls


def test_setup_skips_the_install_in_a_pipless_venv_that_already_has_comack(setup_tree, tmp_path):
    """`pip show` cannot answer in a uv-made venv; asking it would reinstall on every run."""
    log, installed = setup_tree / "calls.log", setup_tree / "installed"
    venv_without_pip(setup_tree, log, installed)
    uv_stub(tmp_path / "stubs", log, installed)
    installed.touch()

    result = run_setup(setup_tree, "--dev", "--no-systemd")

    assert result.returncode == 0, result.stderr
    assert "comack already installed" in result.stdout
    assert "dev extra already installed" in result.stdout
    assert "uv pip install" not in log.read_text(encoding="utf-8")


def test_setup_with_neither_pip_nor_uv_says_how_to_fix_it(setup_tree):
    venv_without_pip(setup_tree, setup_tree / "calls.log", setup_tree / "installed")

    result = run_setup(setup_tree, "--no-systemd", env={"PATH": SYSTEM_PATH})

    assert result.returncode == 1
    assert "pip" in result.stderr and "uv" in result.stderr
    assert not (setup_tree / ".env").exists()  # stopped at the install step


def test_setup_leaves_an_existing_env_file_alone(setup_tree):
    (setup_tree / ".env").write_text("PORT=9001\n", encoding="utf-8")

    result = run_setup(setup_tree, "--no-systemd")

    assert (setup_tree / ".env").read_text(encoding="utf-8") == "PORT=9001\n"
    assert "http://localhost:9001/" in result.stdout


def test_setup_has_no_dead_unit_rewrites():
    assert "belongs in .env (dashboard Settings), not the unit" not in read("scripts/setup.sh")


# ── run_server.sh ────────────────────────────────────────────────────────────

@pytest.fixture
def run_tree(tmp_path):
    tree = tmp_path / "checkout"
    tree.mkdir()
    shutil.copy(ROOT / "run_server.sh", tree / "run_server.sh")
    return tree


def test_run_server_without_a_venv_says_how_to_get_one(run_tree):
    result = run([BASH, run_tree / "run_server.sh"])

    assert result.returncode == 1
    assert "scripts/setup.sh" in result.stderr


def test_run_server_without_a_venv_names_the_launcher_that_needs_none(run_tree):
    """Comack installed some other way (conda, a system-wide pip) has no .venv here."""
    result = run([BASH, run_tree / "run_server.sh"])

    assert "python -m server" in result.stderr


def test_run_server_uses_the_launcher_and_reloads_only_for_dev(run_tree):
    write_stub(run_tree / ".venv" / "bin", "python", 'echo "$@"\n')

    plain = run([BASH, run_tree / "run_server.sh"])
    dev = run([BASH, run_tree / "run_server.sh", "--dev"])

    assert plain.stdout.splitlines()[-1] == "-m server"
    assert dev.stdout.splitlines()[-1] == "-m server --reload"


# ── Docker ───────────────────────────────────────────────────────────────────

def dockerfile_instructions(keyword: str) -> list[str]:
    return [line.split(None, 1)[1] for line in read("Dockerfile").splitlines()
            if line.startswith(keyword + " ")]


def test_image_ships_the_presets_the_wizard_prefills_from():
    assert any(re.match(r"presets/?\s+/app/presets/?$", copy) for copy in dockerfile_instructions("COPY"))


def test_image_starts_through_the_settings_aware_launcher():
    assert [json.loads(cmd) for cmd in dockerfile_instructions("CMD")] == [["python", "-m", "server"]]


def test_image_does_not_pin_host_or_port():
    dockerfile = read("Dockerfile")
    assert "--host" not in dockerfile and "--port" not in dockerfile
    assert not re.search(r"^ENV\s+(HOST|PORT)\b", dockerfile, re.M)


def test_image_keeps_model_and_corpus_caches_on_the_data_volume():
    env = dict(re.split(r"[=\s]+", line, maxsplit=1) for line in dockerfile_instructions("ENV"))
    assert env["HF_HOME"].startswith("/app/data/cache/")
    assert env["NLTK_DATA"].startswith("/app/data/cache/")


def test_dockerignore_keeps_secrets_and_bulk_out_of_the_build_context():
    ignored = set(read(".dockerignore").split())
    assert {".git", ".venv", "data", ".env", "firmware"} <= ignored


def test_compose_keeps_host_networking_and_the_data_volume():
    compose = read("docker-compose.yml")
    assert 'network_mode: "host"' in compose
    assert "./data:/app/data" in compose


# ── every shell script ───────────────────────────────────────────────────────

SHELL_SCRIPTS = tracked("*.sh") or ["<none>"]


def test_there_are_shell_scripts_to_check():
    assert {"run_server.sh", "deploy_server.sh", "scripts/setup.sh", "scripts/demo.sh",
            "scripts/detect-reterminal-board.sh", "scripts/provision-device.sh"} <= set(SHELL_SCRIPTS)


@pytest.mark.parametrize("script", SHELL_SCRIPTS)
def test_shell_script_parses(script):
    result = run([BASH, "-n", ROOT / script])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("script", SHELL_SCRIPTS)
def test_shell_script_is_executable(script):
    mode = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", script],
                          check=True, capture_output=True, text=True).stdout.split()[0]
    assert mode == "100755"


# ── deploy_server.sh ─────────────────────────────────────────────────────────

@pytest.fixture
def rsync_stub(tmp_path):
    """A fake rsync that records where it ran and with what."""
    stubs = tmp_path / "stubs"
    log = tmp_path / "rsync.log"
    write_stub(stubs, "rsync", f'{{ pwd; printf "%s\\n" "$@"; }} > "{log}"\n')
    return stubs, log


def run_deploy(rsync_stub, *args, cwd, stdin=""):
    stubs, _ = rsync_stub
    return run([BASH, ROOT / "deploy_server.sh", *args], cwd=cwd, path_prefix=stubs, stdin=stdin)


def test_deploy_without_arguments_prints_usage_and_syncs_nothing(rsync_stub, tmp_path):
    result = run_deploy(rsync_stub, cwd=tmp_path)

    assert result.returncode == 2
    assert "Usage:" in result.stderr
    assert not rsync_stub[1].exists()


def test_deploy_with_only_a_host_is_a_usage_error(rsync_stub, tmp_path):
    result = run_deploy(rsync_stub, "user@host", cwd=tmp_path)

    assert result.returncode == 2
    assert not rsync_stub[1].exists()


def test_deploy_syncs_its_own_directory_not_the_callers(rsync_stub, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    result = run_deploy(rsync_stub, "--yes", "user@host", "/srv/comack", cwd=elsewhere)

    assert result.returncode == 0, result.stderr
    ran_in, *args = rsync_stub[1].read_text(encoding="utf-8").splitlines()
    assert Path(ran_in).resolve() == ROOT.resolve()
    assert args[-2:] == ["./", "user@host:/srv/comack"]
    assert "--dry-run" not in args
    for kept_out in (".env", ".venv", ".git", "data/", "firmware"):
        assert kept_out in args


def test_deploy_asks_before_writing_to_a_remote_host(rsync_stub, tmp_path):
    declined = run_deploy(rsync_stub, "user@host", "/srv/comack", cwd=tmp_path, stdin="n\n")

    assert declined.returncode == 1
    assert not rsync_stub[1].exists()

    accepted = run_deploy(rsync_stub, "user@host", "/srv/comack", cwd=tmp_path, stdin="y\n")

    assert accepted.returncode == 0, accepted.stderr
    assert rsync_stub[1].exists()


def test_deploy_dry_run_changes_nothing_and_needs_no_confirmation(rsync_stub, tmp_path):
    result = run_deploy(rsync_stub, "--dry-run", "user@host", "/srv/comack", cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "--dry-run" in rsync_stub[1].read_text(encoding="utf-8").splitlines()


# ── device scripts on bash 3.2 ───────────────────────────────────────────────

ESPFLASH_STUB = 'echo "Chip type: esp32s3"\necho "MAC address: AC:27:6E:A6:A2:40"\n'


def test_board_cache_works_without_a_serial_port(tmp_path):
    """`"${espflash_args[@]}"` on an empty array is 'unbound variable' under
    set -u on bash 3.2; no --serial-port is the common case."""
    stubs = tmp_path / "stubs"
    write_stub(stubs, "espflash", ESPFLASH_STUB)
    cache = tmp_path / "board-by-mac"

    result = run([BASH, ROOT / "scripts" / "detect-reterminal-board.sh",
                  "--remember", "e1001", "--cache-file", cache], path_prefix=stubs)

    assert result.returncode == 0, result.stderr
    assert "unbound variable" not in result.stderr
    assert cache.read_text(encoding="utf-8") == "ac:27:6e:a6:a2:40=e1001\n"


def test_board_detect_reads_the_cache_without_a_serial_port(tmp_path):
    stubs = tmp_path / "stubs"
    write_stub(stubs, "espflash", ESPFLASH_STUB)
    cache = tmp_path / "board-by-mac"
    cache.write_text("ac:27:6e:a6:a2:40=e1002\n", encoding="utf-8")

    result = run([BASH, ROOT / "scripts" / "detect-reterminal-board.sh", "--cache-file", cache],
                 path_prefix=stubs)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "e1002\n"


def test_board_detect_self_test_passes():
    result = run([BASH, ROOT / "scripts" / "detect-reterminal-board.sh", "--self-test"])

    assert result.returncode == 0, result.stderr
    assert "self-test ok" in result.stderr


@pytest.mark.parametrize("script", ["scripts/detect-reterminal-board.sh", "scripts/provision-device.sh"])
def test_device_scripts_never_expand_a_possibly_empty_array_bare(script):
    bare = re.findall(r'(?<!\+)"\$\{(?:espflash_args|detect_args)\[@\]\}"', read(script))
    assert bare == []


# ── demo launcher ────────────────────────────────────────────────────────────

@pytest.fixture
def demo_tree(tmp_path):
    """A throwaway checkout with demo.sh and a venv python that reports how it
    was started instead of starting a server."""
    tree = tmp_path / "checkout"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "demo.sh", tree / "scripts" / "demo.sh")
    write_stub(tree / ".venv" / "bin", "python",
               'echo "ARGS=$*"\necho "DATA=$COMACK_DATA_DIR"\necho "ENV=$COMACK_ENV_FILE"\n')
    return tree


def run_demo(tree: Path, *args: str, cwd=None, env=None, path_prefix=None):
    # HOST / PORT exported by the machine running the tests would be honoured, as they should.
    clean = {name: "" for name in ("HOST", "PORT")}
    return run([BASH, tree / "scripts" / "demo.sh", *args], cwd=cwd or tree,
               env={**clean, **(env or {})}, path_prefix=path_prefix)


def demo_url(result) -> str:
    return re.search(r"Dashboard: (\S+)", result.stdout).group(1)


def reported(result) -> dict[str, str]:
    return dict(line.split("=", 1) for line in result.stdout.splitlines()
                if line.startswith(("ARGS=", "DATA=", "ENV=")))


def test_demo_help_needs_no_venv(tmp_path):
    result = run([BASH, ROOT / "scripts" / "demo.sh", "--help"], cwd=tmp_path)

    assert result.returncode == 0
    assert "Usage:" in result.stdout


def test_demo_starts_the_launcher_on_its_own_data_and_settings(demo_tree, tmp_path):
    result = run_demo(demo_tree, cwd=tmp_path)  # from somewhere else entirely

    assert result.returncode == 0, result.stderr
    started = reported(result)
    demo_dir = demo_tree.resolve() / "data" / "demo"
    assert started["ARGS"] == "-m server"
    assert Path(started["DATA"]) == demo_dir
    assert Path(started["ENV"]) == demo_dir / "demo.env"
    assert "http://127.0.0.1:8000/" in result.stdout


def test_demo_never_touches_the_real_settings_or_data(demo_tree):
    (demo_tree / ".env").write_text("LLM_URL=http://real/\n", encoding="utf-8")

    run_demo(demo_tree)

    assert (demo_tree / ".env").read_text(encoding="utf-8") == "LLM_URL=http://real/\n"
    assert sorted(p.name for p in (demo_tree / "data").iterdir()) == ["demo"]


def test_demo_settings_are_offline_local_and_already_onboarded(demo_tree):
    run_demo(demo_tree)

    env_file = demo_tree / "data" / "demo" / "demo.env"
    loaded = Settings(_env_file=env_file)
    assert loaded.DEMO_MODE is True
    assert loaded.HOST == "127.0.0.1"
    assert loaded.ONBOARDED is True
    assert loaded.SNEAKY_SILENCE_SECONDS == 0
    assert loaded.LLM_URL == ""
    assert set(dotenv_values(env_file)) <= set(Settings.model_fields)


def test_demo_keeps_settings_edited_in_the_dashboard(demo_tree):
    run_demo(demo_tree)
    env_file = demo_tree / "data" / "demo" / "demo.env"
    env_file.write_text(env_file.read_text(encoding="utf-8") + "PORT=8123\n", encoding="utf-8")

    result = run_demo(demo_tree)

    assert "PORT=8123" in env_file.read_text(encoding="utf-8")
    assert "http://127.0.0.1:8123/" in result.stdout


def test_demo_port_option_reaches_the_launcher(demo_tree):
    result = run_demo(demo_tree, "--port", "8123")

    assert reported(result)["ARGS"] == "-m server --port 8123"
    assert "http://127.0.0.1:8123/" in result.stdout


def test_demo_url_follows_the_host_and_port_in_its_settings_file(demo_tree):
    run_demo(demo_tree)
    env_file = demo_tree / "data" / "demo" / "demo.env"
    edited = env_file.read_text(encoding="utf-8").replace("HOST=127.0.0.1", "HOST=192.0.2.7")
    env_file.write_text(edited.replace("PORT=8000", "PORT=8123"), encoding="utf-8")

    assert demo_url(run_demo(demo_tree)) == "http://192.0.2.7:8123/"


def test_demo_url_follows_host_and_port_from_the_environment(demo_tree):
    """Real environment variables outrank the settings file in the server, so they must
    in the printed URL too."""
    result = run_demo(demo_tree, env={"HOST": "192.0.2.9", "PORT": "8200"})

    assert demo_url(result) == "http://192.0.2.9:8200/"


def test_demo_url_for_a_bind_to_every_interface_is_one_a_browser_can_open(demo_tree):
    assert demo_url(run_demo(demo_tree, env={"HOST": "0.0.0.0"})) == "http://127.0.0.1:8000/"


@pytest.mark.parametrize("host, shown", [("::", "[::1]"), ("::1", "[::1]"), ("fd7a::12", "[fd7a::12]")])
def test_demo_url_for_an_ipv6_bind_is_one_a_browser_can_open(demo_tree, host, shown):
    """The server binds `::` as IPv6 only, so 127.0.0.1 would not answer; and an IPv6
    address in a URL goes in brackets."""
    assert demo_url(run_demo(demo_tree, env={"HOST": host})) == f"http://{shown}:8000/"


def test_demo_url_reads_quoted_values_as_the_server_does(demo_tree):
    run_demo(demo_tree)
    env_file = demo_tree / "data" / "demo" / "demo.env"
    edited = env_file.read_text(encoding="utf-8").replace("HOST=127.0.0.1", 'HOST="192.0.2.7"')
    env_file.write_text(edited.replace("PORT=8000", "PORT='8123'"), encoding="utf-8")

    assert demo_url(run_demo(demo_tree)) == "http://192.0.2.7:8123/"


def test_demo_installs_with_uv_into_a_venv_that_has_no_pip(demo_tree, tmp_path):
    log, installed = demo_tree / "calls.log", demo_tree / "installed"
    venv_without_pip(demo_tree, log, installed)
    uv_stub(tmp_path / "stubs", log, installed)

    result = run_demo(demo_tree, path_prefix=tmp_path / "stubs")

    assert result.returncode == 0, result.stderr
    root = demo_tree.resolve()
    assert f"uv pip install --python {root}/.venv/bin/python -e {root}\n" in log.read_text(encoding="utf-8")
    assert reported(result)["ARGS"] == "-m server"


def test_demo_with_neither_pip_nor_uv_says_how_to_fix_it(demo_tree):
    venv_without_pip(demo_tree, demo_tree / "calls.log", demo_tree / "installed")

    result = run_demo(demo_tree, env={"PATH": SYSTEM_PATH})

    assert result.returncode == 1
    assert "pip" in result.stderr and "uv" in result.stderr
    assert "ARGS=" not in result.stdout  # no server was started


def test_demo_refuses_a_python_too_old_before_making_a_venv(tmp_path):
    """Stock macOS has python3 3.9: the venv would be made, the install would
    fail, and every later run would find .venv and skip the install."""
    tree = tmp_path / "checkout"
    (tree / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts" / "demo.sh", tree / "scripts" / "demo.sh")
    stubs = tmp_path / "stubs"
    write_stub(stubs, "python3", 'case "$1" in\n'
               '  -c) exit 1 ;;\n'                      # "is this 3.11 or newer?" -> no
               '  --version) echo "Python 3.9.6" ;;\n'
               '  -m) mkdir -p "$3/bin" && printf \'#!/bin/sh\\nexit 1\\n\' > "$3/bin/python"'
               ' && chmod +x "$3/bin/python" ;;\n'      # `-m venv DIR`: a venv whose pip fails
               'esac\n')

    result = run([BASH, tree / "scripts" / "demo.sh"], cwd=tree, path_prefix=stubs)

    assert result.returncode == 1
    assert "3.11" in result.stderr and "3.9.6" in result.stderr
    assert not (tree / ".venv").exists()


def test_demo_finishes_an_install_that_did_not_complete(demo_tree):
    """A .venv without Comack in it (pip was interrupted or failed) must be
    installed into, not started."""
    installed = demo_tree / "installed"
    log = demo_tree / "python-calls.log"
    write_stub(demo_tree / ".venv" / "bin", "python",
               f'echo "$*" >> "{log}"\n'
               f'case "$*" in\n'
               f'  *importlib.metadata*) [ -f "{installed}" ]; exit ;;\n'
               f'  *"pip install"*) touch "{installed}"; exit 0 ;;\n'
               f'esac\necho "ARGS=$*"\n')

    first = run_demo(demo_tree)
    second = run_demo(demo_tree)

    calls = log.read_text(encoding="utf-8").splitlines()
    assert calls.count(f"-m pip install -e {demo_tree.resolve()}") == 1  # the second run skips it
    assert reported(first)["ARGS"] == reported(second)["ARGS"] == "-m server"


def test_demo_rejects_unknown_options(demo_tree):
    result = run_demo(demo_tree, "--bogus")

    assert result.returncode == 2
    assert "Usage:" in result.stderr


# ── presets ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.name)
def test_preset_sets_only_known_settings(preset):
    assert set(dotenv_values(preset)) <= set(Settings.model_fields)


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.name)
def test_preset_loads_as_valid_settings(preset):
    Settings(_env_file=preset)


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.name)
def test_real_deployment_presets_never_fabricate_speech(preset):
    assert dotenv_values(preset)["STT_BACKEND"] == "whisper"


def test_local_gpu_preset_keeps_whisper_off_the_gpu():
    assert dotenv_values(ROOT / "presets" / "local-gpu.env")["WHISPER_DEVICE"] == "cpu"


def test_env_example_documents_the_stt_choice_and_whisper_auto():
    example = read(".env.example")
    assert "STT_BACKEND=whisper" in example
    assert re.search(r"'auto'[^\n]*\n?[^\n]*GPU", example)


# ── dependency manifests ─────────────────────────────────────────────────────

def project() -> dict:
    return tomllib.loads(read("pyproject.toml"))["project"]


def requirement_lines(text: str) -> list[str]:
    lines = (line.split("#", 1)[0].strip() for line in text.splitlines())
    return [line for line in lines if line]


def test_requirements_txt_is_the_core_plus_local_inference():
    declared = project()["dependencies"] + project()["optional-dependencies"]["local-inference"]
    assert requirement_lines(read("requirements.txt")) == declared


def test_comack_console_script_is_the_launcher():
    assert project()["scripts"] == {"comack": "server.__main__:main"}
    from server.__main__ import main
    assert callable(main)


def test_package_version_matches_the_latest_changelog_release():
    released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", read("CHANGELOG.md"), re.M)
    assert project()["version"] == released[0] == "0.1.1"


def test_numpy_floor_is_the_one_the_dither_reference_needs():
    assert "numpy>=2" in [d.replace(".0", "") for d in project()["dependencies"]]


# ── repository plumbing ──────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [
    ".coverage", "coverage.xml", "htmlcov/index.html", "data/comack.db-wal", "data/comack.db-shm",
    "data/cache/pools.json", "data/demo/demo.env", ".claude/worktrees/x/README.md",
    "node_modules/x/index.js", ".env.local", "server.pem",
    ".pio/build/firmware.bin", ".venv_pio/bin/python",  # leftovers in checkouts from the C firmware days
])
def test_generated_and_secret_files_are_ignored(path):
    assert run(["git", "-C", ROOT, "check-ignore", "-q", path]).returncode == 0


def test_env_example_stays_trackable():
    assert run(["git", "-C", ROOT, "check-ignore", "-q", ".env.example"]).returncode == 1


def test_legacy_c_secrets_header_is_gone():
    assert not (ROOT / "firmware" / "include" / "secrets.h.example").exists()
    assert "secrets.h" not in read(".gitignore")
    assert "secrets.h" not in read("SECURITY.md")


def test_npm_test_names_files_so_every_supported_node_accepts_it():
    """Node 20 takes test paths literally and Node 22+ takes them as globs; a
    bare directory only works on 20. An unquoted shell glob is a plain file
    list by the time any Node sees it."""
    package = json.loads(read("package.json"))
    assert package["scripts"]["test"] == "node --test tests/js/*.test.mjs"
    assert package["engines"]["node"] == ">=20.4"


def test_npm_test_glob_misses_no_javascript_test():
    assert tracked("tests/js/*.test.mjs") == tracked("tests/js")


def test_ci_runs_on_ops_changes_and_checks_the_scripts():
    workflow = read(".github/workflows/server.yml")
    for trigger in ("push", "pull_request"):
        paths = re.search(rf"^  {trigger}:\n    paths: \[(.*)\]$", workflow, re.M).group(1)
        for filtered in ('"docs/**"', '"scripts/**"', '"presets/**"', '"Dockerfile"', '"*.sh"'):
            assert filtered in paths, (trigger, filtered)
    assert "bash -n" in workflow
    assert "scripts/detect-reterminal-board.sh --self-test" in workflow
    assert "20.4" in workflow


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
@pytest.mark.parametrize("script", SHELL_SCRIPTS)
def test_shellcheck_reports_no_errors(script):
    result = run(["shellcheck", "--severity=error", ROOT / script])
    assert result.returncode == 0, result.stdout
