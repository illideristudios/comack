# Installation

Get the Comack server running — with or without the e-paper device. See the
[verification notes](#verification-notes) at the bottom for what was executed
and what was not.

**Four paths, in increasing commitment:**

| Path | Needs | Gets you |
|---|---|---|
| [One-command demo](#0-the-one-command-demo) | Python 3.11+ | A comic in the browser with no LLM, GPU or configuration: every pipeline stage runs on a built-in stand-in |
| [Light server + dashboard](#1-install-the-server) | Python 3.11+ | The full web experience: onboarding wizard, settings, archive, reader — honestly reporting that transcription/rendering backends are not installed yet |
| [Desktop simulator](#the-desktop-simulator) | The light server | A window that streams synthetic room audio and displays whatever the e-paper would show |
| [The real device](#the-real-device) | reTerminal E1001 + toolchain | The actual wall appliance |

You do not need a GPU, an LLM, or any heavy AI dependency to complete any of
the no-hardware paths. The dashboard works, and its connection probes will
tell you plainly what is missing — that is the intended first-run experience,
not a defect.

## 0. The one-command demo

```sh
git clone https://github.com/locriani/comack && cd comack && ./scripts/demo.sh
# Dashboard: http://127.0.0.1:8000/     (--port N picks another port)
```

[`scripts/demo.sh`](../scripts/demo.sh) creates `.venv` and installs the
light core if they are missing, then starts the server with `DEMO_MODE=true`.
In demo mode every pipeline stage left on `auto` resolves to an offline
stand-in: a canned room transcript (scrambled like real speech), a canned
story writer, and panel art drawn without a model. The stand-ins are ordinary
plugins — [plugins.md](plugins.md) lists them and shows how to write your own.

Within a few seconds — about ten on a first start, while the scrambler builds
its word pools, which are cached afterwards — the log reads (the arc's length
varies from run to run):

```
comack.main: Generation stages: stt=demo, miner=demo, story=canned, image=stub (DEMO_MODE: no LLM, GPU or network needed)
comack.main: DEMO_MODE: seeded 12 room notes from the canned demo transcript.
comack.story: New story arc #1 for device 'default': 'The Night Shift at Lighthouse Nine' (cozy maritime mystery), target 52 panels
comack.main: ⚡ Immediate comic generation completed and dispatched to display!
```

and the dashboard shows issue #001. The same comic is at
`/api/comics/current` (JSON) and `/api/comics/current.png` (the 800×480
page). Stop the server with Ctrl-C.

What the script does and does not touch:

- Demo settings are written once to `data/demo/demo.env`: `DEMO_MODE=true`,
  `HOST=127.0.0.1` (the demo has no access token), `PORT=8000`,
  `ONBOARDED=true` (nothing to configure, so no wizard),
  `SNEAKY_SILENCE_SECONDS=0` and empty `LLM_URL` / `FLUX_API_URL`. The file is
  yours afterwards: edits made there or on the dashboard's Settings page are
  kept, and the URL the script prints follows its `HOST` and `PORT` (or
  exported `HOST` / `PORT` variables, or `--port`).
- The demo's database and comics live next to that file in `data/demo/`. The
  script points the server there with `COMACK_ENV_FILE` and
  `COMACK_DATA_DIR`, so the checkout's real `.env` and `data/` are never read
  or written. Delete `data/demo/` to start over.
- The settings are generated rather than shipped as a fourth file in
  [`presets/`](../presets/) because every file there is offered by the
  onboarding wizard as a hardware profile (`GET /api/config/presets`), and the
  demo is not one.
- The first run needs the network once: the light core is installed from
  PyPI, and the privacy scrambler downloads its NLTK tagger and word corpus
  the first time it scrambles text. The server sends nothing else; the
  dashboard page also loads a script and fonts from two public CDNs
  ([the full list](../README.md#privacy--ethics-summary)).
- A `.venv` made by `uv venv` (which has no `pip`) works: the script installs
  with `uv pip` when the venv has no pip and `uv` is on `PATH`.

The rest of this page is for a real install.

## 1. Install the server

Prerequisites: **Python 3.11+** and **git**. (CI runs the suite on Python
3.11; the project declares `>=3.11`.)

```sh
git clone https://github.com/locriani/comack && cd comack
python3 -m venv .venv && source .venv/bin/activate
pip install -e .            # light core: server, web UI, tests — no torch/diffusers
```

Or let the repo's script do all of it — including the `.env` seeding and the
systemd unit rendering covered over on
[self-hosting](self-hosting.md#systemd-venv--the-local-gpu-profile):
`./scripts/setup.sh` is idempotent (every step skips itself when already
done); `--ai` adds [the heavy stack](#4-add-the-heavy-ai-stack-optional),
`--dev` the test and lint tools, and `--no-systemd` keeps it from installing
the unit (no `sudo`, nothing changed outside the checkout). With `uv`:
`uv venv .venv && uv pip install -e .` gives the same result, and the scripts
accept that venv.

The light core installs FastAPI, uvicorn, Pillow, NumPy, NLTK, httpx and
pydantic-settings — everything the API, privacy scrambler, compositor and web
UI need. It deliberately excludes the heavy AI wheels (`torch`, `diffusers`,
`faster-whisper`); [step 4](#4-add-the-heavy-ai-stack-optional) covers adding
them, and every import they are needed for degrades gracefully without them.

To also run the test suite you need the `dev` extra: `pip install -e '.[dev]'`.
The suite runs without the heavy dependencies, against a throwaway data
directory and with real network access blocked: `pytest -q`, under a minute on
a laptop. CI runs it with a timeout and a coverage report (the badge on the
README shows its state); [CONTRIBUTING.md](../CONTRIBUTING.md) has the other
commands.

## 2. First run

```sh
python -m server            # binds the HOST / PORT settings (.env); --host / --port override them
# or, from the repo root: ./run_server.sh        (the same launcher from .venv)
#                         ./run_server.sh --dev  (adds --reload, for development)
```

`python -m server` (also installed as the `comack` command) is the one
launcher the systemd unit, the Docker image and the scripts share, so `HOST`
and `PORT` in `.env` decide the bind address everywhere. The default `HOST` is
`0.0.0.0` (all interfaces); set `HOST=127.0.0.1` to keep a laptop install
local. `run_server.sh` needs the checkout's `.venv`; with Comack installed any
other way (conda, a system-wide environment), run `python -m server` there.

Open **http://localhost:8000/** — the first run leads with the setup wizard,
described below. What the server log shows on a light install with no LLM
configured (timestamps trimmed):

```
INFO:     Started server process [2726]
INFO:     Waiting for application startup.
comack.main: Generation stages: stt=auto, miner=llm, story=llm, image=auto
comack.main: WEB_TOKEN is unset while binding 0.0.0.0 — every HTTP/WS surface is open to the network. …
comack.main: No existing comic found. Generating initial comic Issue #001...
comack.transcriber: Could not load faster-whisper: No module named 'faster_whisper'. No Whisper model is available to this server.
comack.main: Speech is NOT being transcribed: no Whisper model could be loaded, so the speech-to-text stage is substituting canned phrases for what was said, …
comack.main: ⚡ Nothing held; generating a comic for immediate display...
comack.application.comic_pipeline: Executing comic generation cycle for device 'default'...
comack.application.comic_pipeline: Gathered 0 dialogue snippets for this cycle (wanted 8; 0 left queued).
comack.llm: LLM_URL is not set; skipping the LLM call
comack.main: Error executing immediate comic cycle: the LLM did not invent a new arc; the next cycle retries
comack.main: Comic scheduler started: 60.0-720.0 min between comics.
INFO:     Application startup complete.
```

Read that honestly: the server boots, tries to generate a first comic, and —
because no LLM is configured on a light install — reports that the cycle
failed and will retry. The dashboard, wizard, settings, archive and reader all
work; comics themselves need [backends](#4-add-the-heavy-ai-stack-optional)
(or [the demo](#0-the-one-command-demo), which needs none).

Three of those lines deserve a second look:

- **`Generation stages`** names the plugin running each pipeline stage.
  `GET /api/plugins` reports the same, with everything installed. A stage
  name in `.env` that is not installed is reported right after it as an error,
  with the list of names that are; only that stage is disabled
  ([plugins.md](plugins.md#selecting-a-plugin)).
- **`WEB_TOKEN is unset while binding 0.0.0.0`**: the default is open access
  on every interface, for a trusted LAN or tailnet. Set `HOST=127.0.0.1` or a
  `WEB_TOKEN` otherwise ([self-hosting](self-hosting.md#access-token-web_token)).
- **`Speech is NOT being transcribed`**: with `STT_BACKEND=auto` (the default)
  and no `faster-whisper`, the server substitutes canned stand-in phrases for
  what was said, so the light install can be explored end to end. That is not
  transcription, and the server says so at startup rather than when the first
  audio arrives. For a real deployment set `STT_BACKEND=whisper` — Whisper or
  nothing, never invented speech sent to your LLM. The three shipped
  [presets](../presets/) set it.

State lives in `data/` (SQLite database plus comic files, created at startup;
`COMACK_DATA_DIR` moves it). A fresh database starts empty: the dashboard,
archive and reader show their empty states until the first comic completes. A
new comic is generated once enough room notes have arrived, never sooner than
`COMIC_MIN_MINUTES` (60) and never later than `COMIC_MAX_MINUTES` (720) after
the last one; "New comic" on the dashboard skips the wait.

## 3. First-run onboarding

The wizard runs once — it completes by setting `ONBOARDED=true` (persisted to
`.env`; set `ONBOARDED=false` to see it again, or from Settings → flip the
checkbox). Six steps; the screenshots are captured from the real dashboard on
a light install.

**Welcome.** What the appliance does and what you will configure.

![Onboarding wizard: Welcome to Comack](images/onboarding-welcome.png)

**Story LLM.** Any OpenAI-compatible chat endpoint (llama.cpp, vLLM, Ollama, hosted APIs…). Leave it empty to skip story mining. Endpoints that authenticate need an **API key** on this step (`LLM_API_KEY`). The **Test** button runs the same read-only probe the settings page uses — on a fresh install it says exactly what is true:

![Onboarding wizard: Story LLM step with probe result](images/onboarding-llm-probe.png)

**Speech-to-text.** Pick a Whisper model size (`tiny.en` … `medium.en`);
larger is more accurate and slower. Nothing downloads at this point — the
model downloads on first use once `faster-whisper` is installed (sizes in
[troubleshooting](troubleshooting.md#whisper-model-downloads)).

![Onboarding wizard: Speech-to-text step](images/onboarding-whisper.png)

**Image generation.** Pick how panel art renders: **Local GPU**, **External
Image API**, or **CPU only**. Each card prefills the fields that the matching
[preset file](../presets/) sets (`local-gpu`, `external-api`, `cpu-only`).

![Onboarding wizard: Image generation step with preset cards](images/onboarding-images.png)

**Consent to capture.** Deliberately unmistakable: this appliance listens to a
room. The step explains what is voice-activity-detected, transcribed, and
stored — and the checkbox gates the button. No consent, no save.

![Onboarding wizard: consent gate with unchecked confirmation box](images/onboarding-consent.png)

**Finish.** Saving applies the configuration and shows a per-field result:
green `applied` (live immediately) or amber `restart required` (takes effect
on the next server restart). On a fresh install `WHISPER_MODEL_SIZE` shows
`restart required` — the transcription model is bound when the process starts.

![Onboarding wizard: ready-to-save step with applied and restart-required chips](images/onboarding-applied.png)

After onboarding you land on the dashboard:

![Dashboard: narrative universe, e-paper preview, microphone stream status](images/dashboard.png)

## 4. Add the heavy AI stack (optional)

The `local-inference` extra installs local transcription (faster-whisper) and
local rendering (torch + diffusers, GGUF FLUX):

```sh
pip install -e '.[local-inference]'
```

This is several gigabytes of wheels and, on first use, model downloads
(Whisper weights, SD-Turbo or FLUX.1-schnell). If you would rather not, point
`LLM_URL` / `LLM_API_KEY` and `FLUX_API_URL` / `FLUX_API_KEY` at external
OpenAI-compatible endpoints instead — see
[configuration reference](configuration-reference.md) and
[presets](../presets/). The settings page's **Test connection** buttons report
which backends are usable right now:

![Settings page with all three probes reporting honestly](images/settings-probes.png)

## The desktop simulator

`simulator/reterminal_sim.py` emulates the reTerminal: it streams synthetic
16 kHz PCM audio to the server over `/ws/audio` (cycles of 5 s speech-shaped
tone, 25 s room noise), listens on `/ws/events` for comic-refresh events, and
puts the device's three front buttons on the keyboard.

```sh
# terminal 1 — the server (light core is fine; so is ./scripts/demo.sh)
python -m server

# terminal 2 — the simulator, with a display (tkinter)
python simulator/reterminal_sim.py --host localhost --port 8000
```

What appears (verified under a virtual display): a window titled
*reTerminal E1001 Simulator (800x480 e-Paper)* — device bezel, the 800×480
panel showing the current comic, and a status line. With no comic yet the
panel is blank, exactly like the real e-paper before a first render; when a
`SNEAKY_COMIC_REFRESH` event arrives the window flashes black then white —
the authentic e-paper refresh dance — before showing the new issue.

![Desktop simulator window: device bezel and blank e-paper panel before the first comic](images/simulator.png)

The front buttons live on the keyboard (the real device has three physical
buttons — see [the firmware README](../firmware/README.md)):

- `←` / `→` (or `b` / `f`) page to the nearest older/newer revealed issue —
  the same walk the device's Navigator does: deleted gaps are stepped past,
  the walk never goes beyond the latest revealed issue, and each step fetches
  the issue's `/api/comics/{n}.png`;
- `g` (or space) is the green trigger: it reports the press to
  `/api/device/buttons` (the dashboard's pressed-button chip), fires the same
  `/api/trigger` call the device makes, and refetches the current comic right
  away. While a new comic is still generating, the refresh event flashes it
  in the moment the server reveals it.

Every press — forward, back, and trigger — is reported to the server, the way
the firmware reports its presses.

Two notes from verification:

- The window is sized 840x620 to fit the device bezel, the status line, and
  the key-bindings footer. (On a real desktop you also get a title bar.)
- On a machine without a display, run `--headless` for the audio/event
  streaming only:

```sh
python simulator/reterminal_sim.py --host localhost --port 8000 --headless
```

The server log confirms a working stream either way:

```
comack.main: reTerminal audio streamer connected: device 'default'.
```

## The real device

Building and flashing the ESP32-S3 firmware (Xtensa toolchain, ESP-IDF,
Tailscale integration, button wiring) is documented in
[firmware/README.md](../firmware/README.md) — that document is the source of
truth and is not duplicated here. The device needs nothing from this page
except a running server reachable on your network.

## Verification notes

What this page claims from execution (light core, no GPU):

- `pip install -e '.[dev]'` (the light core plus pytest/ruff) and the full
  `pytest -q` run. Test counts are not quoted here because they go stale; CI
  is the record.
- `scripts/demo.sh`, from a fresh clone on macOS with no `.venv`: it made
  the venv, installed the light core, started on `127.0.0.1:8000` and drew
  issue #001 without an LLM, GPU or model download;
  `/api/comics/current` and `/api/comics/current.png` (800×480) answered, and
  the checkout's `.env` and `data/` stayed untouched. It was run again in a
  venv made by `uv venv`, and with `PORT` exported. `tests/test_ops_files.py`
  runs it against a stand-in interpreter on every test run and checks the
  settings file, the exported paths, the printed URL and the `uv` fallback.
- `scripts/setup.sh --dev --no-systemd`, from a fresh clone with a
  `uv`-made venv, twice (the second run skipped every step), then
  `./run_server.sh`. The test file also runs it in a throwaway checkout with a
  stand-in interpreter and checks the rendered unit (real user and paths,
  `python -m server`, no placeholders), `--no-systemd`, `--dev`, and that an
  existing `.env` is left untouched. Every tracked shell script passes
  `bash -n` and shellcheck. Installing the unit on a real systemd host was
  not exercised.
- `python3 -m venv .venv`, `pip install -e .` and `python -m server` from a
  fresh clone: the startup log above is that run (Python 3.15; CI uses 3.11),
  with the honest first-comic failure. `tests/test_docs_drift.py` checks that
  each quoted log line is still written by the logger it names.
- All three connection probes and their "not installed / not configured"
  responses, via the UI and `POST /api/config/test/{llm,image,whisper}`, and
  the full onboarding walkthrough (with consent gate) with every screenshot
  above, in headless Chrome at 1440×900. These were executed in an earlier
  round and not repeated after the dashboard's accessibility changes; the
  screenshots were not retaken.
- The simulator: headless streaming against the running demo server
  (server-side log evidence). The GUI window was rendered under a virtual
  display for the screenshot in an earlier round, not this one.
- Docker: see [self-hosting](self-hosting.md) for what was and was not
  covered; the container build itself was **not** executed.

Not executed for this page: the heavy `local-inference` install (wheels +
GPU), real transcription/rendering, and device flashing. Those sections
describe the documented behavior of their components, not a fresh run — the
[honest no-hardware experience](#2-first-run) is what was verified.
