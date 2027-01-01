"""Static checks on the web UI shell: cache busting, the shared stylesheet,
mechanical accessibility of the HTML, and colour-token contrast.

Static ES modules are served without Cache-Control, so a returning browser can
mix old and new modules. Every local asset is therefore stamped with ONE
version tag: `?v=TAG` on the script/link tags and an import map that rewrites
every module under /static/js/ to the same `?v=TAG` URL (so relative imports
inside the modules need no tag of their own and can never disagree).
"""
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "server" / "web" / "static"
PAGES = ("index.html", "reader.html")
VOID = {"meta", "link", "input", "img", "br", "hr", "source"}
CONTROLS = {"input", "select", "textarea"}


class Page(HTMLParser):
    """Collects every element (tag, attrs, text) in document order."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.elements: list[dict] = []
        self._open: list[dict] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "text": "",
                "ancestors": [e["tag"] for e in self._open]}
        self.elements.append(node)
        if tag not in VOID:
            self._open.append(node)

    def handle_endtag(self, tag):
        while self._open:
            if self._open.pop()["tag"] == tag:
                break

    def handle_data(self, data):
        for node in self._open:
            node["text"] += data

    def all(self, *tags):
        return [e for e in self.elements if e["tag"] in tags]


def load(name: str) -> Page:
    return Page((STATIC / name).read_text(encoding="utf-8"))


def local_asset_urls(page: Page) -> list[str]:
    """Every script/link URL this server answers: anything that is not on
    another host or inline. Relative forms count, so they cannot dodge the tag."""
    urls = [e["attrs"].get("src") for e in page.all("script")]
    urls += [e["attrs"].get("href") for e in page.all("link")]
    return [u for u in urls if u and not re.match(r"(https?:)?//|data:", u)]


def untagged(urls: list[str]) -> list[str]:
    return [u for u in urls if not re.fullmatch(r"/static/.+\?v=[\w.-]+", u)]


def import_map(page: Page) -> dict:
    maps = [e for e in page.all("script") if e["attrs"].get("type") == "importmap"]
    assert len(maps) == 1, "each page needs exactly one <script type=importmap>"
    return json.loads(maps[0]["text"])["imports"]


def version_tags(page: Page) -> set[str]:
    urls = local_asset_urls(page) + list(import_map(page).values())
    return {url.partition("?v=")[2] for url in urls}


def module_urls() -> set[str]:
    return {"/static/" + p.relative_to(STATIC).as_posix() for p in (STATIC / "js").rglob("*.js")}


# ── cache busting ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", PAGES)
def test_every_local_asset_reference_carries_a_version_tag(name):
    urls = local_asset_urls(load(name))
    assert urls, "expected local script/link references"
    assert not untagged(urls), f"{name}: write these as /static/...?v=<version>: {untagged(urls)}"


def test_relative_local_references_are_not_overlooked():
    """`src="static/js/x.js"` resolves to the same file as `/static/js/x.js`
    and would be served untagged; the check must see it as local."""
    page = Page('''<link rel="icon" href="data:,">
        <script src="https://cdn.example/lib.js"></script>
        <link rel="stylesheet" href="//fonts.example/css">
        <link rel="stylesheet" href="/static/css/app.css?v=t1">
        <script type="module" src="static/js/views/reader.js"></script>
        <script type="module" src="./js/main.js?v=t1"></script>''')
    assert local_asset_urls(page) == [
        "static/js/views/reader.js", "./js/main.js?v=t1", "/static/css/app.css?v=t1"]
    assert untagged(local_asset_urls(page)) == ["static/js/views/reader.js", "./js/main.js?v=t1"]


@pytest.mark.parametrize("name", PAGES)
def test_import_map_versions_every_module(name):
    imports = import_map(load(name))
    missing = sorted(module_urls() - imports.keys())
    assert not missing, (
        f"{name}: add these modules to the import map (in BOTH pages): {missing}")
    for key, target in imports.items():
        assert target.partition("?v=")[0] == key, f"{name}: {key} must map to itself plus ?v="
        assert (STATIC.parent.parent.parent / key.lstrip("/").replace("static/", "server/web/static/", 1)).is_file(), \
            f"{name}: import map lists a module that does not exist: {key}"


@pytest.mark.parametrize("name", PAGES)
def test_import_map_comes_before_the_first_module_script(name):
    scripts = load(name).all("script")
    kinds = [s["attrs"].get("type") for s in scripts]
    assert "module" in kinds
    assert kinds.index("importmap") < kinds.index("module")


def test_one_version_tag_everywhere():
    tags = set().union(*(version_tags(load(name)) for name in PAGES))
    assert len(tags) == 1 and "" not in tags, f"version tags disagree: {sorted(tags)}"


def test_modules_do_not_tag_their_own_imports():
    """A `?v=` inside a module's import would bypass the import map and load
    a second copy of that module (two auth states, two sockets)."""
    offenders = []
    for path in (STATIC / "js").rglob("*.js"):
        for spec in re.findall(r"""(?:from|import)\s*\(?\s*['"]([^'"]+)['"]""", path.read_text(encoding="utf-8")):
            if "?" in spec:
                offenders.append(f"{path.name}: {spec}")
    assert not offenders, offenders


# ── shared stylesheet ──────────────────────────────────────────────────────

@pytest.mark.parametrize("name", PAGES)
def test_both_pages_load_the_shared_stylesheet(name):
    hrefs = [u.partition("?")[0] for u in local_asset_urls(load(name))]
    assert "/static/css/app.css" in hrefs


def css() -> str:
    return (STATIC / "css" / "app.css").read_text(encoding="utf-8")


def tokens() -> dict[str, str]:
    return dict(re.findall(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", css()))


def test_stylesheet_honours_reduced_motion_and_shows_focus():
    sheet = css()
    assert "prefers-reduced-motion: reduce" in sheet
    assert ":focus-visible" in sheet


def test_pills_and_button_labels_do_not_break_mid_word():
    """`.mono` wraps anywhere so a long id cannot widen a phone screen. Short
    pills and button labels must opt out, or a narrow row renders a device
    badge as "Defaul" / "t"."""
    sheet = css()
    assert re.search(r"\.mono\s*\{[^}]*overflow-wrap:\s*anywhere", sheet)
    opt_out = re.search(r"([^{}]*)\{[^}]*overflow-wrap:\s*normal[^}]*\}", sheet)
    assert opt_out, "no rule restores overflow-wrap: normal"
    selectors = opt_out.group(1)
    assert "button.mono" in selectors and '.mono[class~="rounded"]' in selectors


@pytest.mark.parametrize("name", PAGES)
def test_pages_do_not_redeclare_colour_tokens(name):
    """The two pages used to carry two palettes; app.css is the only source."""
    styles = "".join(e["text"] for e in load(name).all("style"))
    assert not re.search(r"--[\w-]+\s*:\s*#", styles), f"{name}: move colour tokens to css/app.css"


def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("text,surface", [
    ("--text", "--ink"), ("--text", "--ink-2"), ("--text", "--ink-3"),
    ("--fog", "--ink"), ("--fog", "--ink-2"), ("--fog", "--ink-3"),
    ("--mist", "--ink-3"), ("--accent-soft", "--ink-2"),
    ("--on-accent", "--accent-strong"), ("--on-accent", "--accent-hover"),
    ("--on-paper-muted", "--paper"), ("--ink", "--paper"),
])
def test_text_tokens_meet_wcag_aa_contrast(text, surface):
    palette = tokens()
    ratio = contrast(palette[text], palette[surface])
    assert ratio >= 4.5, f"{text} on {surface} is {ratio:.2f}:1"


# ── mechanical accessibility of the static markup ──────────────────────────

@pytest.mark.parametrize("name", PAGES)
def test_every_form_control_has_a_label(name):
    page = load(name)
    labelled_ids = {e["attrs"].get("for") for e in page.all("label")}
    for control in page.all(*CONTROLS):
        attrs = control["attrs"]
        named = (attrs.get("aria-label") or attrs.get("aria-labelledby")
                 or attrs.get("id") in labelled_ids or "label" in control["ancestors"])
        assert named, f"{name}: <{control['tag']} id={attrs.get('id')}> has no label"


@pytest.mark.parametrize("name", PAGES)
def test_every_button_and_link_has_an_accessible_name(name):
    for node in load(name).all("button", "a"):
        name_text = node["attrs"].get("aria-label") or node["text"].strip()
        assert name_text, f"{name}: <{node['tag']} id={node['attrs'].get('id')}> has no name"


@pytest.mark.parametrize("name", PAGES)
def test_every_image_has_an_alt_attribute(name):
    for img in load(name).all("img"):
        assert "alt" in img["attrs"], f"{name}: <img id={img['attrs'].get('id')}> needs alt"


@pytest.mark.parametrize("name", PAGES)
def test_pages_declare_language_viewport_and_a_main_landmark(name):
    page = load(name)
    assert page.all("html")[0]["attrs"].get("lang")
    assert any("width=device-width" in (m["attrs"].get("content") or "") for m in page.all("meta"))
    assert len(page.all("main")) == 1


def test_live_regions_are_announced():
    by_id = {e["attrs"].get("id"): e["attrs"] for e in load("index.html").elements}
    for region in ("connectionStatus", "settingsNotices", "stealthQueueAlert"):
        assert by_id[region].get("role") == "status" or by_id[region].get("aria-live"), region


def test_nav_buttons_are_not_a_half_built_tablist():
    """aria-selected on plain buttons is invalid; the nav marks the current
    view with aria-current instead of claiming the tabs pattern."""
    page = load("index.html")
    assert not [e for e in page.elements if e["attrs"].get("role") == "tablist"]
    views = [e for e in page.all("button") if "data-view" in e["attrs"]]
    assert views and all("aria-selected" not in e["attrs"] for e in views)
    assert [e["attrs"].get("aria-current") for e in views].count("page") == 1


# ── state semantics and runtime banners in the static markup ───────────────

def by_id(name: str = "index.html") -> dict:
    return {e["attrs"].get("id"): e for e in load(name).elements}


def test_the_silence_bar_is_a_named_progressbar():
    bar = by_id()["silenceProgress"]["attrs"]
    assert bar.get("role") == "progressbar"
    assert (bar.get("aria-valuemin"), bar.get("aria-valuemax")) == ("0", "100")
    assert bar.get("aria-valuenow") == "0"
    assert bar.get("aria-label") or bar.get("aria-labelledby")


def test_the_listening_indicator_is_not_itself_a_live_region():
    """It is rewritten on every status update; the change is announced once
    through a11y.announceChanges instead."""
    vad = by_id()["vadIndicator"]["attrs"]
    assert "aria-live" not in vad and vad.get("role") != "status"


def test_demo_badge_and_fabricated_speech_banner_start_hidden():
    nodes = by_id()
    assert "hidden" in nodes["demoBadge"]["attrs"]
    assert "Demo mode" in nodes["demoBadge"]["text"]
    banner = nodes["sttFabricatingBanner"]
    assert "hidden" in banner["attrs"]
    assert banner["attrs"].get("role") == "status"
    assert banner["text"].strip(), "the warning needs words, not just colour"


@pytest.mark.parametrize("name", PAGES)
def test_pages_carry_no_stale_cadence_copy(name):
    text = (STATIC / name).read_text(encoding="utf-8")
    assert "hourly" not in text and "30-minute" not in text


def js(path: str) -> str:
    return (STATIC / "js" / path).read_text(encoding="utf-8")


def test_views_carry_no_stale_cadence_copy():
    for path in (STATIC / "js").rglob("*.js"):
        text = path.read_text(encoding="utf-8")
        assert "hourly" not in text and "30-minute" not in text, path.name


def test_labels_are_written_at_the_source_not_patched_at_runtime():
    assert "keepLabelled" not in js("main.js") and "associateLabels" not in js("main.js")
    for view in ("views/settings.js", "views/onboarding.js"):
        source = js(view)
        assert "labelFor(" in source, f"{view}: tie each label to its control with labelFor"
        assert "aria-describedby" in source, f"{view}: tie help text to its control"
        bare = [m for m in re.findall(r"el\('label',\s*\{([^}]*)\}", source) if "for:" not in m]
        assert len(bare) <= 1, f"{view}: only a label that wraps its control may omit for="


def test_choice_buttons_say_which_one_is_chosen():
    for view in ("views/onboarding.js", "views/archive.js"):
        assert "'aria-pressed': ariaPressed(" in js(view), view


def test_the_wizard_shell_is_not_a_fixed_height_on_phones():
    classes = re.findall(r"[\w:\[\].-]*h-\[40rem\]", js("views/onboarding.js"))
    assert classes and all(c.startswith("sm:") for c in classes), classes
    assert "100dvh" in js("views/onboarding.js")


def test_settings_checkboxes_get_a_full_size_target():
    sheet = css()
    rule = re.search(r"\.check-target\s*\{([^}]*)\}", sheet)
    assert rule and "min-width: var(--touch)" in rule.group(1) and "min-height: var(--touch)" in rule.group(1)
    assert "check-target" in js("views/settings.js")


def test_the_focused_wizard_heading_really_gets_no_ring():
    """The page-wide ring is `:focus-visible` with !important, so an opt-out
    that is plain `:focus { outline: none }` loses to it and the ring shows."""
    sheet = css()
    assert re.search(r":focus-visible\s*\{[^}]*outline:[^;}]*!important", sheet), "the ring this test is about"
    rule = re.search(r"\[data-step-heading\]:focus-visible\s*\{([^}]*)\}", sheet)
    assert rule, "opt the step heading out with the same pseudo-class the ring uses"
    assert re.search(r"outline:\s*none\s*!important", rule.group(1))


def test_archive_filters_keep_focus_when_they_redraw():
    """Every press rebuilds the chips; without a key to find the replacement
    by, focus drops to <body> (a11y.keepChoiceFocus)."""
    source = js("views/archive.js")
    assert "keepChoiceFocus(section, draw)" in source
    buttons = re.findall(r"el\('button',\s*\{(.*?)\n\s*\},", source, flags=re.S)
    pressable = [b for b in buttons if "'aria-pressed'" in b]
    assert len(pressable) == 3, "arc cards, arc chips, device chips"
    assert all("'data-choice'" in b for b in pressable)


def function_body(source: str, name: str) -> str:
    match = re.search(rf"function {name}\(.*?\n\}}\n", source, flags=re.S)
    assert match, f"{name}() not found"
    return match.group(0)


def test_a_reveal_pushed_to_a_hidden_tab_loads_nothing_until_it_is_seen():
    """Everything a SNEAKY_COMIC_REFRESH repaints goes through the visible
    gate (poller.createVisibleGate), which a hidden tab holds back."""
    body = function_body(js("views/dashboard.js"), "refreshComicImage")
    gated = body.split("whenVisible.run(", 1)
    assert len(gated) == 2, "refreshComicImage must defer its repaint"
    for fetches in ("showOriginals(", "setActiveIssue(", "comics-changed"):
        assert fetches not in gated[0] and fetches in gated[1], fetches


def test_send_asks_for_fresh_status_straight_away():
    body = function_body(js("views/dashboard.js"), "simulateSpeech")
    assert body.index("/api/test/simulate_speech") < body.index("send({ cmd: 'PING' })")


def test_no_page_or_view_overstates_what_scrambling_or_sneaky_mode_do():
    """Speech is always transcribed while a device is connected, notes go to the
    LLM, and most words are left alone: no copy may promise otherwise."""
    false_claims = re.compile(
        r"nothing is recorded|when sneaky mode is on|implausible to read|keeps only privacy|only scrambled"
        r"|attribution (is )?impossible|anonymi[sz]ed|before the appliance starts", re.I)
    for path in [*(STATIC / name for name in PAGES), *(STATIC / "js").rglob("*.js")]:
        assert not false_claims.findall(path.read_text(encoding="utf-8")), path.name
    card = (STATIC / "index.html").read_text(encoding="utf-8").split(">Listening<", 1)[1].split("simInput", 1)[0]
    assert "sent to your configured LLM" in card and "Names and facts can survive" in card
