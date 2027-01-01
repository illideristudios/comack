# comack-plugin-example

A minimal third-party plugin for Comack: an image generator that fills every panel with a
checkerboard. It is about thirty lines and needs no model, GPU or network, so it is a
convenient starting point for a real one.

## Try it

From the Comack repository root, in the environment the server runs in:

```bash
pip install -e examples/comack-plugin-example
IMAGE_BACKEND=checkerboard DEMO_MODE=true python -m server
```

Optional: `COMACK_PLUGIN_CHECKERBOARD_SQUARE=12` sets the square size in pixels.

## How it is wired

- `pyproject.toml` registers the factory under the `comack.image_generators` entry-point
  group. The entry-point name (`checkerboard`) is the value `IMAGE_BACKEND` takes.
- `comack_plugin_example/__init__.py` holds the generator (`generate(request)` and
  `release()`) and the factory `create(settings, **options)`.

The full guide, including the other three stages and the contract tests to run against
your own plugin, is in [docs/plugins.md](../../docs/plugins.md).
