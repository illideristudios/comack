"""docs/configuration-reference.md and .env.example are checked against the code, field by
field: every setting is there, with the default server/config.py has and the hot/restart
flag server/config_api.py reports."""
import re
from pathlib import Path

import pytest

from server.config import Settings
from server.config_api import RESTART_REQUIRED_FIELDS, format_env_value

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = (ROOT / "docs" / "configuration-reference.md").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
FIELDS = sorted(Settings.model_fields)


def reference_rows() -> dict[str, dict[str, str]]:
    """The settings tables: `NAME` -> its Default and Restart cells."""
    rows = {}
    for line in REFERENCE.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 6 and re.fullmatch(r"`[A-Z0-9_]+`", cells[0]):
            rows[cells[0].strip("`")] = {"default": cells[2], "restart": cells[4]}
    return rows


def default_as_text(name: str) -> str:
    """A field's default the way a .env line spells it (`false`, `alpha protocol`, empty)."""
    default = Settings.model_fields[name].get_default(call_default_factory=True)
    text = format_env_value(default)
    return text.lower() if isinstance(default, bool) else text


def same_value(name: str, written: str) -> bool:
    expected = default_as_text(name)
    if Settings.model_fields[name].annotation in (int, float):  # `0` and `0.0` are one default
        return float(written) == float(expected)
    return written == expected


def env_example_value(name: str) -> str | None:
    """The value of the `NAME=...` line, whether it is live or commented out."""
    match = re.search(rf"^#?{name}=(.*)$", ENV_EXAMPLE, re.M)
    return match.group(1).strip() if match else None


def test_the_reference_tables_list_exactly_the_settings_fields():
    assert sorted(reference_rows()) == FIELDS


@pytest.mark.parametrize("name", FIELDS)
def test_reference_default_is_the_code_default(name):
    written = reference_rows()[name]["default"].strip("`").replace('""', "")
    assert same_value(name, written), f"{name}: documented {written!r}, code {default_as_text(name)!r}"


@pytest.mark.parametrize("name", FIELDS)
def test_reference_restart_flag_is_what_patch_reports(name):
    expected = "restart" if name in RESTART_REQUIRED_FIELDS else "hot"
    assert reference_rows()[name]["restart"].rstrip("*") == expected


@pytest.mark.parametrize("name", FIELDS)
def test_env_example_shows_the_code_default(name):
    written = env_example_value(name)
    assert written is not None, f"{name} has no NAME= line in .env.example"
    assert same_value(name, written), f"{name}: .env.example has {written!r}, code {default_as_text(name)!r}"


def test_reference_names_the_restart_required_set_in_full():
    notes = REFERENCE.split("## Verification notes", 1)[1]
    assert [name for name in sorted(RESTART_REQUIRED_FIELDS) if f"`{name}`" not in notes] == []


def test_reference_has_no_footnote_about_unflagged_restarts():
    assert "†" not in REFERENCE
    assert "does not yet flag" not in REFERENCE
