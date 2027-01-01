# Plugins

Comack turns room audio into comics in four replaceable steps. Each step is a *stage*
with one small interface, a few built-in implementations, and an entry-point group that
lets an installed Python package add more. This page covers what the stages are, how one
is selected, and how to write and test your own.

What is deliberately **not** a plugin: the scrambler. It is the privacy gate and always
runs in the core, before any plugin that stores or writes text (see
[The privacy rule](#the-privacy-rule)).

## The four stages

The interfaces are `typing.Protocol` classes in
[`server/generation/ports.py`](../server/generation/ports.py). They are structural: a
plugin needs the right methods, not a base class, and does not have to import Comack.

| Stage | Protocol | Methods | Selector | Entry-point group |
|---|---|---|---|---|
| `stt` | `SpeechToText` | `transcribe(pcm: bytes, sample_rate: int = 16000) -> str` | `STT_BACKEND` | `comack.stt` |
| `miner` | `NoteMiner` | `async mine(scrambled: str) -> list[str]` | `MINER_BACKEND` | `comack.miners` |
| `story` | `StoryWriter` | `async invent_arc(past_arcs) -> Mapping \| None`, `async write_script(brief: ScriptBrief) -> Mapping \| None` | `STORY_BACKEND` | `comack.story_writers` |
| `image` | `ImageGenerator` | `generate(request: PanelRequest) -> Image \| None`, `release() -> None` | `IMAGE_BACKEND` | `comack.image_generators` |

What each one is expected to do:

- **`stt`** is blocking (Comack calls it from a worker thread). `pcm` is 16-bit mono
  audio. Return `''` when nothing was heard or the decode failed; do not raise for those.
- **`miner`** turns already-scrambled text into the rows that get stored as room notes.
  `[]` means nothing to store. A row the miner cannot finish is dropped, never returned
  in a less-transformed state.
- **`story`** only writes. It has no storage access: the engine owns arcs, lengths and
  issue numbers and hands the writer a `ScriptBrief(arc, series_issue, arc_comics,
  mined_elements)`. `invent_arc` returns a series bible (`title`, `genre`, `premise`,
  `tone`, `art_style`, optionally `cast`); `write_script` returns the issue's script
  (`title`, `layout_type`, `panels`, `lines_wanted_next`). Either may return `None` for
  "nothing this time"; the next cycle tries again.
- **`image`** is blocking. `PanelRequest(scene_description, size, art_style="",
  text_anchor="top")` describes one panel; `size` is `(width, height)` in pixels. Return
  an RGB PIL image at any resolution with roughly that aspect ratio (the compositor
  scales and center-crops it), or `None` if the generator cannot draw at all, in which
  case the compositor draws its own procedural art. Raise
  `server.render.flux_generator.PanelArtFailed` when every attempt failed and the comic
  should not be published. `release()` is called once after each comic that had at least one
  panel to draw, including after a failure, to free whatever `generate` loaded; it must be
  safe to call repeatedly. A generator may also
  define `check_ready() -> None`: it is called before the story LLM is asked for a script,
  and raising there (a missing URL or key, say) abandons the comic before that call is paid
  for. Keep it quick and free of side effects.

## Built-in plugins

| Stage | Name | What it does |
|---|---|---|
| `stt` | `auto` | Whisper when its model loads, otherwise canned phrases (and it records that it is fabricating). |
| | `whisper` | Whisper or nothing: `''` when the model cannot be loaded. |
| | `demo` | Hears nothing; returns canned phrases. |
| | `none` | Speech to text switched off. |
| `miner` | `llm` | The LLM mining passes (`LLM_*` settings). |
| | `demo` | No LLM: scrambles each sentence a second time and stores it under a fixed tag. |
| `story` | `llm` | The LLM writer (`LLM_*` settings). |
| | `canned` | No LLM: a fixed rotation of series bibles and short scripts built from the room notes. |
| `image` | `auto` | The `FLUX_*` path: the remote image API when `FLUX_API_URL` is set, else the local diffusers pipeline, else procedural art. |
| | `openai` | Only the OpenAI-compatible image API at `FLUX_API_URL`. |
| | `diffusers` | Only the local diffusers pipeline. |
| | `stub` | Deterministic placeholder art drawn with Pillow alone: no model, GPU or network. |

## Selecting a plugin

Each stage has one setting, listed in the table above, set like any other (see the
[configuration reference](configuration-reference.md)):

```bash
IMAGE_BACKEND=stub
STORY_BACKEND=canned
```

- A plugin name selects that plugin. Names are case-insensitive.
- `auto`, the default, means today's behaviour: `stt=auto`, `miner=llm`, `story=llm`,
  `image=auto`.
- A third-party plugin cannot take the name of a built-in: it is ignored with a warning
  in the log and the built-in is used.
- No restart is needed. Set from the dashboard's Settings page or `PATCH /api/config`, a
  selector takes effect at the next use of its stage: the next speech segment, mining
  pass or comic. Work already in flight finishes with the plugin it started with. The
  Settings page offers exactly the names that are installed.

### A name that is not installed

What happens depends on where the name was written:

- **In `.env` or the environment, it disables that stage only.** The server starts, the
  other stages work, and the log has an error:

  ```
  The image stage cannot run: IMAGE_BACKEND=stubb: No image plugin named 'stubb'. Available: auto, diffusers, openai, stub. Did you mean 'stub'?
  ```

  `GET /api/status` and `GET /api/plugins` report the same text under `stage_errors`.
  Choose a valid name on the Settings page, which applies at once, or fix the line and
  restart. A plugin whose factory raises is reported the same way. The usual causes are a typo and a plugin installed into
  a different environment from the one the server runs in.
- **Through the Settings page or `PATCH /api/config`, it is rejected** with HTTP 400 and
  the same message, and nothing changes.

### Seeing what is installed

`GET /api/plugins` reports, per stage, the setting, its value (`selected`), the plugin
it resolved to (`resolved`) and every installed plugin with its source (`builtin` or
`entry_point`), distribution and version. With the example plugin installed and selected:

```json
{"demo_mode": true,
 "stages": {"image": {"setting": "IMAGE_BACKEND", "selected": "checkerboard", "resolved": "checkerboard",
                      "available": [{"name": "auto", "source": "builtin", "dist": "comack", "version": "0.1.1"},
                                    {"name": "checkerboard", "source": "entry_point", "dist": "comack-plugin-example", "version": "0.1.0"},
                                    "..."]},
            "...": {}}}
```

The startup log says the same in short
(`Generation stages: stt=demo, miner=demo, story=canned, image=checkerboard`), and
`GET /api/status` carries the four resolved names under `stages`.

### DEMO_MODE

`DEMO_MODE=true` changes what `auto` means to a set that needs no LLM, GPU or network:
`stt=demo`, `miner=demo`, `story=canned`, `image=stub`. A selector you set explicitly
still wins, so you can run the demo pipeline with one real stage:

```bash
DEMO_MODE=true IMAGE_BACKEND=openai FLUX_API_URL=https://images.example/v1 python -m server
```

(`openai` draws through the image API at `FLUX_API_URL`. Without one the server still
starts, and each comic fails with `IMAGE_BACKEND=openai needs FLUX_API_URL, which is not
set`.)

### Plugin options

A plugin reads its own options from environment variables (or `.env`) named
`COMACK_PLUGIN_<NAME>_<KEY>`. `<NAME>` is the plugin name in upper case with every
character that is not a letter or digit replaced by `_`. The options of the selected
plugin are passed to its factory as keyword arguments, keys lowercased, values as
strings:

```bash
IMAGE_BACKEND=checkerboard
COMACK_PLUGIN_CHECKERBOARD_SQUARE=12     # -> create(settings, square="12")
```

A plugin named `my-stt` reads `COMACK_PLUGIN_MY_STT_<KEY>`. Options are read each time
the stages are built (at startup and after a selector or `DEMO_MODE` change), from the
settings file overlaid by the process environment. Comack does not validate them, does
not show them in `GET /api/config`, and never reports them as unknown settings: checking
the values is the plugin's job. The built-in plugins take no options; they read the
`LLM_*`, `WHISPER_*` and `FLUX_*` settings.

## The privacy rule

Raw transcripts never reach a plugin that stores or writes anything.

- Speech is transcribed, scrambled by the core, and only then handed to the miner. A
  `NoteMiner` receives scrambled text and nothing else. Scrambling is not a stage and
  cannot be replaced or switched off by a plugin.
- A `StoryWriter` sees the arc and the mined room notes, never a transcript.
- An `ImageGenerator` sees a scene description written by the story stage.
- The prompt log behind `/api/prompts` lives in memory only and forgets old entries; it
  is never written to disk. A plugin that calls a model can add to it with
  `server.llm.log_call(model, system, prompt)`; do not build your own persistent log of
  prompts.
- An `stt` plugin is the one place raw audio goes. Keep it local, or be explicit with
  your users about where it sends audio.

## Writing a plugin: the example, end to end

[`examples/comack-plugin-example`](../examples/comack-plugin-example) is a complete
image-generator plugin that fills every panel with a checkerboard.

**1. The generator.** Two methods, matching `ImageGenerator`
(`comack_plugin_example/__init__.py`):

```python
class CheckerboardImageGenerator:
    def __init__(self, square: int = 24):
        self.square = max(1, int(square))

    def generate(self, request):      # a PanelRequest
        width, height = request.size
        art = Image.new("RGB", (width, height), PAPER)
        ...                           # draw the squares
        return art

    def release(self):
        """Nothing was loaded, so there is nothing to free."""
```

**2. The factory.** Comack builds every plugin by calling its factory as
`create(settings, **options)`. `settings` is the server's settings object (read what you
need with `getattr(settings, "NAME", default)`); `options` are the
`COMACK_PLUGIN_<NAME>_<KEY>` values described above. Always accept `**options`.

```python
def create(settings, **options):
    return CheckerboardImageGenerator(square=options.get("square", 24))
```

**3. The entry point.** The group names the stage; the entry-point name is what the
selector takes (`pyproject.toml`):

```toml
[project.entry-points."comack.image_generators"]
checkerboard = "comack_plugin_example:create"
```

**4. Install and select.** Install the package into the environment the server runs in
(with the venv active, or `uv pip install -e ...` for a venv made by `uv`), then select
it:

```bash
pip install -e examples/comack-plugin-example
IMAGE_BACKEND=checkerboard DEMO_MODE=true python -m server
```

`DEMO_MODE=true` fills the other three stages with their offline stand-ins, so comics
are drawn with checkerboard panels and no LLM or GPU. `python -m server` reads the
checkout's `.env` and writes to its `data/`; to try the plugin without touching either,
use the demo's own settings and data instead:

```bash
IMAGE_BACKEND=checkerboard ./scripts/demo.sh
```

Check it took: `GET /api/plugins` lists `checkerboard` with source `entry_point` and the
distribution `comack-plugin-example`. On an empty data directory the server draws issue
#001 by itself a few seconds after it starts, and `/api/comics/1/panel1.png` is a
checkerboard. Where comics already exist (you ran the demo before, say), nothing new is
drawn at startup and the old issues keep their old art: press **New comic** on the
dashboard (`POST /api/comics/generate`) and look at the newest issue.

Listing plugins never imports them; only the selected plugin's module is loaded. Keep
heavy imports (torch, a model SDK) inside `generate` or the constructor so that merely
being installed costs nothing. A factory that raises stops the stages from being built,
exactly like a name that is not installed, so fail there only for a configuration the
plugin cannot run with.

**5. Test it against the contract.**
[`tests/contracts/stage_contracts.py`](../tests/contracts/stage_contracts.py) has one
reusable check per stage: `assert_stt_contract`, `assert_miner_contract`,
`assert_story_writer_contract` and `assert_image_generator_contract`. Each verifies the
Protocol and makes one call with tiny inputs. Stub out your network or model first; the
helpers do not. They import `server.generation.ports`, so run them in an environment
that has Comack installed, with a Comack checkout's `tests/contracts` directory on the
path (`PYTHONPATH=/path/to/comack/tests/contracts pytest`). From your plugin's own test
suite:

```python
from types import SimpleNamespace

from stage_contracts import assert_image_generator_contract

import comack_plugin_example


def test_checkerboard_honours_the_image_contract():
    generator = comack_plugin_example.create(SimpleNamespace(), square="8")
    art = assert_image_generator_contract(generator)
    assert art.size == (96, 64)
```

Comack's own suite runs the same checks over every built-in
(`tests/contracts/test_builtin_contracts.py`) and over this example
(`tests/test_example_plugin.py`), which it also discovers the way a real install is
discovered: from a `.dist-info` directory on `sys.path`, through `GET /api/plugins`.

## Using a stage from code

Code that needs a stage takes it through its constructor and falls back to the
configured one:

```python
from server.render.comic_compositor import ComicCompositor

compositor = ComicCompositor(image_generator=my_generator)   # yours
compositor = ComicCompositor()                               # the configured image stage
```

`server.generation.runtime.stages()` is that configured set; `configure(stages)` replaces
it (tests, or an application that builds its own) and `reset()` forgets it.
