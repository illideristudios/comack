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
