"""Docs must not contradict the code. Each check here pins a claim that was
once false, or a pointer a newcomer needs to find the no-hardware demo."""
import re
import subprocess
from pathlib import Path

import pytest

from server.config import Settings

ROOT = Path(__file__).resolve().parent.parent
VENDORED = "firmware/components/"
UI_COPY = ["server/web/static/js/views/archive.js"]

STALE_PHRASES = [
    "99 passed",               # a hard-coded test count
    "82360c6",                 # a commit that is not in this repository
    "30-minute cycle",         # the scheduler is COMIC_MIN..COMIC_MAX_MINUTES
    "FLUX_DEVICE=cpu/auto",    # 'auto' is not a FLUX_DEVICE value
    "`FLUX_DEVICE=cpu`/`auto`",
    "full pinned set",         # requirements.txt holds floors, not pins
    "5.0-1440.0 min",          # the old scheduler defaults in a log example
    "Generate Comic Now",      # the dashboard button is "New comic"
    "attribution impossible",  # the scramble leaves most words, names included
    "most content words",      # POS_SCRAMBLE_RATE defaults to a quarter of them
    "built-in deniability",
    "Nothing else leaves the machine",  # the dashboard loads two public CDNs
]


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def tracked_docs() -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.md"],
                         check=True, capture_output=True, text=True).stdout
    return [path for path in out.splitlines() if path and not path.startswith(VENDORED)]


@pytest.mark.parametrize("phrase", STALE_PHRASES)
def test_no_stale_claim_in_docs_or_ui_copy(phrase):
    offenders = [path for path in tracked_docs() + UI_COPY if phrase in read(path)]
    assert offenders == []


@pytest.mark.parametrize("doc", ["README.md", "docs/installation.md"])
@pytest.mark.parametrize("pointer", ["scripts/demo.sh", "DEMO_MODE", "docs/plugins.md"])
def test_entry_docs_point_at_the_demo_and_the_plugin_guide(doc, pointer):
    text = read(doc)
    if doc.startswith("docs/"):
        pointer = pointer.removeprefix("docs/")  # a sibling link from inside docs/
    assert pointer in text


def test_scheduler_log_example_shows_the_real_defaults():
    fields = Settings.model_fields
    low, high = (float(fields[name].default) for name in ("COMIC_MIN_MINUTES", "COMIC_MAX_MINUTES"))
    expected = f"Comic scheduler started: {low}-{high} min"  # the settings are floats
    assert expected in read("docs/installation.md")


def test_self_hosting_describes_the_unit_that_ships():
    text = read("docs/self-hosting.md")
    assert not re.search(r"unit pins[^.]*FLUX_MODEL_ID", text, re.S)
    assert "FLUX_MODEL_ID=black-forest-labs/FLUX.1-schnell" not in text
    assert "SNEAKY_SILENCE_SECONDS=0" not in text
    assert "once the on-device portal ships" not in text
    assert "python -m server" in text


def test_self_hosting_commands_are_safe_to_paste_on_a_configured_machine():
    """setup.sh is re-run safe; a `cp preset .env` next to it would wipe the
    access token and API keys of an existing install."""
    commands = "\n".join(re.findall(r"```sh\n(.*?)```", read("docs/self-hosting.md"), re.S))
    assert "./scripts/setup.sh" in commands
    assert not re.search(r"^cp presets/", commands, re.M)


def test_roadmap_does_not_contradict_itself_or_the_compose_file():
    roadmap = read("ROADMAP.md")
    assert "hardcodes its" not in roadmap
    assert "environment:" not in read("docker-compose.yml")
    landed, _, backlog = roadmap.partition("## Device & display")
    assert "device token" in landed
    assert "per-device tokens" not in backlog


def test_readme_lists_every_outbound_connection():
    privacy = read("README.md").split("## Privacy", 1)[1].split("\n## ", 1)[0]
    assert "three doors" not in privacy
    for fact in ("NLTK", "HTTP-Referer", "X-OpenRouter-Title", "Hugging Face", "`LLM_URL`", "`FLUX_API_URL`"):
        assert fact in privacy


def test_readme_outbound_facts_match_the_code():
    assert "HTTP-Referer" in read("server/llm.py") and "X-OpenRouter-Title" in read("server/llm.py")
    assert "nltk.download(" in read("server/privacy/pos_scrambler.py")


def test_contributing_describes_the_test_first_loop():
    text = read("CONTRIBUTING.md")
    for needed in ("red-green-refactor", 'pytest -m "not slow and not acceptance"', "--cov",
                   "node --test", "tests/conftest.py", "docs/plugins.md", "tests/contracts"):
        assert needed in text


def test_changelog_covers_the_tagged_releases():
    headings = re.findall(r"^## \[([^\]]+)\]", read("CHANGELOG.md"), re.M)
    assert headings == ["Unreleased", "0.1.1", "0.1.0"]


@pytest.mark.parametrize("path", [
    ".github/pull_request_template.md",
    ".github/ISSUE_TEMPLATE/bug_report.md",
    ".github/ISSUE_TEMPLATE/feature_request.md",
    ".github/ISSUE_TEMPLATE/config.yml",
])
def test_community_templates_exist(path):
    assert read(path).strip()


def test_no_invented_contact_details():
    for path in tracked_docs() + [".github/ISSUE_TEMPLATE/config.yml"]:
        assert not re.search(r"[\w.+-]+@[\w-]+\.(?:com|org|net|io|dev)\b", read(path)
                             .replace("comack@myhost", "").replace("comack@192", "")), path


# ── links, log lines and claims checked against the merged code ──────────────

def github_anchor(heading: str) -> str:
    """The id GitHub gives a heading: lowercase, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"[`*]|\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    prose = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)
    return {github_anchor(heading) for heading in re.findall(r"^#+ (.*)$", prose, re.M)}


def relative_links(doc: str) -> list[str]:
    prose = re.sub(r"```.*?```", "", read(doc), flags=re.S)
    return [target for target in re.findall(r"\]\(([^)\s]+)\)", prose)
            if not re.match(r"[a-z]+:", target)]


def broken_links(doc: str) -> list[str]:
    broken = []
    for link in relative_links(doc):
        target, _, anchor = link.partition("#")
        path = (ROOT / doc).parent / target if target else ROOT / doc
        if not path.exists() or (anchor and path.suffix == ".md" and anchor not in anchors(path)):
            broken.append(link)
    return broken


@pytest.mark.parametrize("doc", tracked_docs())
def test_relative_links_and_anchors_resolve(doc):
    assert broken_links(doc) == []


def quoted_log_lines(doc: str) -> list[tuple[str, str]]:
    """(logger, message) for every `comack.x: message` line in the doc's code blocks."""
    fenced = "\n".join(re.split(r"^```.*$", read(doc), flags=re.M)[1::2])
    return re.findall(r"^(comack\.[\w.]+): (.+)$", fenced, re.M)


def logger_sources(logger: str) -> str:
    """The source of every server module that logs under this name."""
    return "\n".join(text for text in (path.read_text(encoding="utf-8") for path in (ROOT / "server").rglob("*.py"))
                     if f'getLogger("{logger}")' in text)


def fixed_words(message: str) -> str:
    """The words a log call spells out before its first interpolated value."""
    return re.split(r"[\d'#{(:=…]", message, maxsplit=1)[0].strip()


@pytest.mark.parametrize("doc", ["docs/installation.md"])
def test_quoted_log_lines_come_from_the_logger_they_name(doc):
    quoted = quoted_log_lines(doc)
    assert len(quoted) >= 8  # the first-run walkthrough
    wrong = [(logger, message) for logger, message in quoted
             if len(fixed_words(message)) < 8 or fixed_words(message) not in logger_sources(logger)]
    assert wrong == []


def test_plugin_guide_describes_selection_as_the_server_does_it():
    text = " ".join(read("docs/plugins.md").split())
    assert "Restart the server after changing a selector" not in text
    for needed in ("disables that stage only", "`entry_point`", "COMACK_PLUGIN_CHECKERBOARD_SQUARE",
                   "uv pip install", "tests/contracts"):
        assert needed in text, needed


def test_example_readme_and_guide_give_the_same_commands():
    command = "IMAGE_BACKEND=checkerboard DEMO_MODE=true python -m server"
    assert command in read("docs/plugins.md")
    assert command in read("examples/comack-plugin-example/README.md")


@pytest.mark.parametrize("doc", ["docs/plugins.md", "examples/comack-plugin-example/README.md"])
def test_plugin_walkthrough_says_how_to_see_the_plugin_where_comics_already_exist(doc):
    """A first comic is drawn only on an empty data directory. After the README's demo has
    run once, issue 1 keeps its old art and nothing new appears until a comic is asked for."""
    text = " ".join(read(doc).split())
    assert "New comic" in text and "POST /api/comics/generate" in text
    assert '@app.post("/api/comics/generate")' in read("server/main.py")


def test_demo_docs_say_where_the_settings_really_are():
    """demo.sh writes data/demo/demo.env; presets/ holds only the wizard's hardware profiles."""
    assert sorted(path.name for path in (ROOT / "presets").glob("*.env")) == [
        "cpu-only.env", "external-api.env", "local-gpu.env"]
    assert 'DEMO_ENV="$DEMO_DIR/demo.env"' in read("scripts/demo.sh")
    for doc in ("README.md", "docs/installation.md"):
        assert "data/demo/demo.env" in read(doc), doc
    assert [doc for doc in tracked_docs() if "presets/demo.env" in read(doc)] == []


def test_contributing_says_where_the_ports_are_and_how_to_add_a_stage():
    text = read("CONTRIBUTING.md")
    for needed in ("server/generation/ports.py", "server/application/ports.py",
                   "server/generation/registry.py", "tests/contracts/test_builtin_contracts.py",
                   "tests/fakes.py"):
        assert needed in text, needed
        assert (ROOT / needed).exists(), needed


def test_changelog_unreleased_names_what_this_branch_adds():
    unreleased = read("CHANGELOG.md").split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]
    for needed in ("`GET /api/plugins`", "`DEMO_MODE`", "`python -m server`", "`COMACK_DATA_DIR`",
                   "`COMACK_ENV_FILE`", "COMACK_PLUGIN_<NAME>_<KEY>", "`IMAGE_BACKEND`", "dither",
                   "backs off", "modem sleep", "focus", "event"):
        assert needed in unreleased, needed


def test_troubleshooting_quotes_the_audio_log_line_the_server_writes():
    assert "reTerminal audio streamer connected: device '" in read("server/main.py")
    assert "reTerminal audio streamer connected: device '<id>'." in " ".join(read("docs/troubleshooting.md").split())
