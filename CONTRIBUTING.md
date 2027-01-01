# Contributing to Comack

Thanks for taking a look. This project is docs-and-tests friendly: most work
lands as small, focused pull requests. Here's how to get set up.

## Server (Python)

Requires Python 3.11+.

```sh
./scripts/setup.sh --dev --no-systemd   # .venv, light core, dev tools; touches nothing outside the checkout
source .venv/bin/activate
```

or by hand:

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'     # light core + pytest, coverage, ruff — no torch/diffusers
```

The heavy AI dependencies (torch, diffusers, faster-whisper, …) are **optional**:

```sh
pip install -e '.[local-inference]'   # local Whisper + FLUX rendering
```

The server imports them lazily inside the transcriber and image generator, so
light-core installs can import every `server` module and run the full test
suite without them. (You only need the extra to run transcription/rendering
locally; without it, point `FLUX_API_URL` at an external renderer or run
`./scripts/demo.sh`, which needs neither.)

`requirements.txt` is what the Docker image installs: the core dependencies
plus the `local-inference` extra, as minimum versions. `pyproject.toml` is the
source; a test fails if the two lists differ.

Server configuration: `cp .env.example .env` and edit. Every setting is
documented there; defaults mirror `server/config.py`.

### Tests come first

Work red-green-refactor: write the test, watch it fail for the reason you
expect, make it pass, then tidy up. A bug fix starts with a test that
reproduces the bug. When you change code that has no test yet, first pin what
it does today with a test that passes, then change it.

```sh
pytest -m "not slow and not acceptance"   # the fast loop, for while you work
pytest                                    # the full suite, before you push
pytest --cov --cov-report=term-missing    # with coverage (what CI runs)
ruff check .                              # lint
node --test tests/js/*.test.mjs           # web UI unit tests (or: npm test; Node 20.4+)
```

The `slow` marker is for tests that run the real e-paper dither or other
multi-second work; `acceptance` is for the end-to-end multi-device suites.

### What the test suite guarantees, and what it asks of you

`tests/conftest.py` isolates every run. Keep these rules intact when you add
tests:

- **No real data.** The suite runs against a throwaway data directory and a
  settings file that does not exist. It never reads or writes your `.env` or
  `data/`. Do not build paths into the repository's `data/` by hand; use
  `tmp_path` or the paths in `server.config`.
- **Default settings.** Every test starts from the field defaults, and a
  `settings.X = ...` inside a test is undone afterwards. Do not rely on a
  value another test set.
- **No network.** Real outbound HTTP fails the test, even when the code under
  test swallows the error. Use `httpx.MockTransport` or patch the caller's
  network seam.
- **No sleeping on the clock.** Inject the clock or the sleep function and
  drive it from the test.
- Shared fakes live in `tests/fakes.py`; the `client` fixture gives you the
  real app without its background loops.

### Writing a plugin

Speech-to-text, note mining, story writing and image generation are plugins.
[docs/plugins.md](docs/plugins.md) describes the four interfaces and how a
third-party package registers one. `tests/contracts/` holds the behaviour
every plugin of a stage must have: run your plugin through the matching
contract before anything else.

## Firmware (Rust)

The firmware is a Rust workspace with a vendored C layer (ESP-IDF). Host-side
test commands (no ESP toolchain needed):

```sh
cd firmware
cargo test --workspace                                    # unit, property and end-to-end tests
cargo clippy --workspace --all-targets -- -D warnings     # pedantic lints are on
cargo fmt --all --check                                   # CI enforces formatting
cargo build -p comack-core --target thumbv7em-none-eabihf # proves the core is no_std
```

ESP32-S3 build and flash instructions (Xtensa toolchain, ESP-IDF) are in
[firmware/README.md](firmware/README.md). CI builds the ESP target on every
firmware change; you can push a PR and let CI do the cross-compile check.

## Shell scripts

Scripts must run on bash 3.2 (stock macOS) as well as current bash: `set -euo
pipefail`, a `--help`, and `${arr[@]+"${arr[@]}"}` for any array that can be
empty. `bash -n` and `shellcheck` should be clean; `tests/test_ops_files.py`
runs each script against stand-in tools, so add a case there when you change
one.

## Pull requests

- **Green CI.** The `server` workflow (Ruff, pytest, JavaScript tests, script
  checks), the `hygiene` workflow, and the `firmware` workflow for firmware
  paths must pass.
- **Tests first.** The PR shows the test that failed before the change.
- **Small PRs.** One behavior or fix per PR, with a description that explains
  the *why* and how you verified it. Say plainly what you did not verify.
- **Conventional commits.** `feat:`, `fix:`, `docs:`, `refactor:`, `test:`,
  `build:`, `chore:` — with a scope where it helps (`feat(server): …`).
- **Keep the docs true.** If behaviour, a setting, a command or a log line
  changes, change the docs in the same PR and add a line to
  [CHANGELOG.md](CHANGELOG.md) under "Unreleased".
- **Mind the privacy posture.** Changes that move data across a boundary
  (endpoints, uploads, telemetry) need a clear justification in the PR body,
  and the README's list of outbound connections must stay complete.
- **Don't commit secrets or personal infrastructure.** Hostnames, usernames,
  API keys and `.env` values stay out of the repo (`.env` and
  `firmware/esp/src/secrets.rs` are gitignored for this reason).
- Licensing: by contributing, you agree your contributions are licensed under
  the MIT License (see [LICENSE](LICENSE)).
