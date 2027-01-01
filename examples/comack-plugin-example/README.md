# comack-plugin-example

A minimal third-party plugin for Comack: an image generator that fills every panel with a
checkerboard. It is about thirty lines and needs no model, GPU or network, so it is a
convenient starting point for a real one.

## Try it

From the Comack repository root, in the environment the server runs in (activate the
venv first; for a venv made by `uv`, use `uv pip install -e ...`):

```bash
pip install -e examples/comack-plugin-example
IMAGE_BACKEND=checkerboard DEMO_MODE=true python -m server
```

`DEMO_MODE=true` runs the other three stages on their offline stand-ins, so comics are
drawn with checkerboard panels and no LLM or GPU. On an empty data directory the first
one appears on the dashboard a few seconds after the server starts; where comics already
exist, press **New comic** (`POST /api/comics/generate`) to draw one. To confirm the
plugin is the one drawing:

```bash
curl -s localhost:8000/api/plugins     # image: "resolved": "checkerboard", source "entry_point"
```

Optional: `COMACK_PLUGIN_CHECKERBOARD_SQUARE=12` sets the square size in pixels
(default 24).

A mistyped name (`IMAGE_BACKEND=checkerbord`) disables the image stage only: the
server starts and logs the list of installed image plugins and the closest match.

## How it is wired

- `pyproject.toml` registers the factory under the `comack.image_generators` entry-point
  group. The entry-point name (`checkerboard`) is the value `IMAGE_BACKEND` takes.
- `comack_plugin_example/__init__.py` holds the generator (`generate(request)` and
  `release()`) and the factory `create(settings, **options)`.

The full guide, including the other three stages and the contract tests to run against
your own plugin, is in [docs/plugins.md](../../docs/plugins.md).
