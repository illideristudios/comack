# Changelog

All notable changes to Comack are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Pluggable pipeline stages.** Speech-to-text, note mining, story writing
  and image generation are plugins behind four small interfaces
  (`server/generation/ports.py`), selected by name with `STT_BACKEND`,
  `MINER_BACKEND`, `STORY_BACKEND` and `IMAGE_BACKEND`. `auto`, the default,
  keeps the previous behaviour. Built-ins: `auto`, `whisper`, `demo`, `none`
  (speech-to-text); `llm`, `demo` (miner); `llm`, `canned` (story); `auto`,
  `openai`, `diffusers`, `stub` (image). The privacy scramble is not a stage
  and cannot be replaced or switched off.
- **Third-party plugins.** An installed Python package adds a plugin through
  an entry point (`comack.stt`, `comack.miners`, `comack.story_writers`,
  `comack.image_generators`) and reads its own options from
  `COMACK_PLUGIN_<NAME>_<KEY>`. `docs/plugins.md` is the guide,
  `examples/comack-plugin-example` a complete example, and `tests/contracts/`
  the behaviour every plugin of a stage must have.
- `GET /api/plugins`: per stage, the selector, the plugin it resolved to, and
  every installed plugin with its source, distribution and version.
  `GET /api/status` gains `stages` (the four resolved names and whether
  speech is being fabricated), and the selector fields in `GET /api/config`
  list the installed names as their choices.
- **Demo mode.** `DEMO_MODE` resolves every selector left on `auto` to an
  offline stand-in (no LLM, GPU or model download), and a server started
  with it on an empty data directory seeds a canned room transcript through
  the real privacy scramble and draws a first comic.
- `./scripts/demo.sh`: one command from a fresh clone to that comic in the
  browser. It writes its settings to `data/demo/demo.env`, keeps its data
  under `data/demo/`, and never touches `.env` or `data/`.
- `python -m server` (also installed as the `comack` command): one launcher
  that binds the `HOST` and `PORT` settings; `--host`, `--port` and
  `--reload` override them.
- `COMACK_DATA_DIR` and `COMACK_ENV_FILE` (process environment only) to move
  the data directory and the settings file.
- Settings: `VAD_ENERGY_THRESHOLD`, `VAD_SPEECH_PAD_SECONDS`,
  `MAX_BUFFERED_SPEECH_SECONDS` (a cap on speech held in memory) and
  `COLOR_BIN` (`eager` or `lazy` building of the colour e-paper binary).
- `MINER_LLM_API_KEY`, the bearer token for a `MINER_LLM_URL` on a server of
  its own.
- A `STAGES_CHECKED` event once the server knows whether speech is being
  transcribed or made up, and `panel_art` on the comics in `GET /api/arcs`.
- A startup warning when speech is not being transcribed: with
  `STT_BACKEND=auto` and no Whisper model, the server says at boot that it is
  substituting canned phrases.
- Dashboard accessibility: the token prompt, lightbox and first-run wizard
  are modal dialogs that trap and restore focus; a visible focus ring;
  labelled inputs; a live region that announces changes; reduced-motion
  support; 44-pixel touch targets and a layout that works on a phone.
- Multi-device support: several displays on one server, each with its own
  comic feed, audio stream and hashed device token; `GET /api/devices`.
- Colour e-paper (reTerminal E1002) rendering, new page layouts and story
  pacing.
- Remote-only image generation over an OpenAI-compatible image API.
- Firmware: on-device provisioning portal, runtime device configuration with
  a compile-time fallback, button-press reports, and modem sleep
  (`WIFI_PS_MIN_MODEM`) when the device is not on a tailnet.
- `scripts/setup.sh` (venv, `.env`, systemd unit) with `--ai`, `--dev`,
  `--no-systemd` and `--with-tailscale`; `scripts/provision-device.sh` for the
  first device flash.
- Simulator keyboard buttons; a lightbox and series bible in the dashboard
  and reader.
- `.dockerignore`, issue and pull-request templates, and this changelog.
- Tests that fail when the docs drift from the code: every settings field
  against `docs/configuration-reference.md` and `.env.example` (presence,
  default, hot or restart), relative links and anchors, and quoted log lines.

### Changed

- **Behaviour change: `LLM_API_KEY` is no longer sent to a separate miner
  server.** When `MINER_LLM_URL` has another scheme, host or port than
  `LLM_URL`, the miner sends `MINER_LLM_API_KEY`, or no `Authorization` header
  when that is empty. If your miner server needs the story key, set it as
  `MINER_LLM_API_KEY` too.
- After a failed comic the scheduler waits before it tries that device again:
  one minute, doubling up to an hour, until a comic succeeds or a setting
  changes. A trigger or a manual generate is not held back.
- The systemd unit, the Docker image and `run_server.sh` start
  `python -m server`, so `HOST` and `PORT` in `.env` decide the bind address
  everywhere. `run_server.sh` reloads on code changes only with `--dev`, and
  requires the checkout's `.venv`; without one it points at
  `python -m server`.
- A plugin selector naming a plugin that is not installed disables that stage
  only. The server starts, logs the installed names and the closest match, and
  reports them under `stage_errors` in `/api/status` and `/api/plugins`.
  `PATCH /api/config` rejects such a name with the same message.
- `PATCH /api/config` applies the selectors, `DEMO_MODE`,
  `MAX_BUFFERED_SPEECH_SECONDS` and `COLOR_BIN` without a restart, and reports
  `restart_required` for the two `VAD_*` fields.
- Firmware: the device backs off while the server is unreachable. Audio
  reconnects double from 2 s to 60 s, and comic polls from 10 s to 120 s; a
  button press brings the next poll forward. Each audio chunk is sent in
  three writes instead of eight.
- Firmware: the ESP crate moved to `esp-idf-svc` 0.54.3 (`esp-idf-sys` 0.39.1,
  `esp-idf-hal` 0.48.1) on ESP-IDF v5.5.5. CI and the setup steps pin Xtensa
  Rust 1.100.0.0. Builds are verified; the upgrade has not been run on a device.
- The e-paper dither is about four times faster with identical output, and a
  page is composed panel by panel on tiles instead of full-page images.
- The database runs in WAL mode with indices and reuses one connection per
  thread; the word pools of the privacy scrambler are cached on disk.
- Dashboard events go through an event hub with a bounded queue per browser,
  so one slow or dead socket no longer holds up the others. The silence
  monitor stops when nothing is waiting instead of polling the database, and
  the `.bin` routes read files off the event loop.
- The dashboard polls far less: status arrives over the event socket, and
  polling pauses while the tab is hidden.
- The Docker image ships `presets/` and keeps downloaded models and the NLTK
  corpus under `data/cache/` on the data volume.
- `deploy_server.sh` requires both arguments, always syncs its own checkout,
  asks before copying, and has `--dry-run` and `--yes`.
- The shipped presets set `STT_BACKEND=whisper`, and `presets/local-gpu.env`
  sets `WHISPER_DEVICE=cpu`. `WHISPER_DEVICE=auto` now uses the GPU when
  CTranslate2 reports one and falls back to the CPU when the model fails to
  load or to transcribe there, without losing the audio that showed it.
- `scripts/setup.sh` and `scripts/demo.sh` work with a venv made by `uv venv`
  (they install with `uv pip` when the venv has no pip). `demo.sh` prints the
  URL the server will bind, following `HOST` and `PORT`.
- NumPy 2.0 or newer is required.
- The test suite runs against a throwaway data directory and settings file,
  with network access blocked and default settings restored around every
  test; the full run takes under a minute.

### Fixed

- The systemd unit no longer sets `HF_HUB_OFFLINE=1`, which stopped a fresh
  install from downloading any model.
- Board auto-detection failed on stock macOS bash 3.2 with "unbound
  variable" when no serial port was given.
- `deploy_server.sh` synced the caller's current directory instead of the
  checkout.
- The first-run wizard could not be completed without visiting the image
  step.
- Connection probes reported their own bugs as an unreachable endpoint, and
  could echo a saved API key in their answer.
- `token=` and `device_token=` values were written to the server log with each
  request URL, and the password of a `user:pass@host` endpoint URL to the log,
  the prompt log and the connection test's answer.
- A comic's script was written, and paid for, before finding out that the
  image stage could not draw it, and a page with all its panels saved could
  not be rebuilt without a working image stage.
- A plugin that is slow to start no longer holds up the audio, the dashboard
  and `/api/status` while it is being built.
- Dead dashboard sockets were never dropped from the event feed.
- A `SNEAKY_SILENCE_SECONDS` lowered on a running server was not noticed
  until the old wait ran out.
- `FLUX_DEVICE=cpu` was ignored on a machine with Apple MPS (SD-Turbo and
  other non-FLUX models ran on `mps` anyway), and finishing a comic imported
  torch even when nothing had been loaded.
- Firmware: the Tailscale start-up log no longer prints characters of the
  auth key.
- `scripts/setup.sh --no-systemd` listed `systemctl` as the first next step.
- Documentation that contradicted the code: scheduler defaults, an invalid
  `FLUX_DEVICE` value, settings the systemd unit was said to set, the list of
  outbound connections, which settings need a restart, and log lines quoted
  under the wrong logger.

### Removed

- `firmware/include/secrets.h.example`, a leftover from the C firmware. The
  Rust firmware reads `firmware/esp/src/secrets.rs`.
- Hard-coded `--host` / `--port` in the launchers and `ENV HOST` / `ENV PORT`
  in the Docker image.

## [0.1.1] - 2026-10-09

### Changed

- Relicensed from Apache-2.0 to MIT, matching the firmware crates.

## [0.1.0] - 2026-10-09

First tagged release.

### Added

- The server: voice activity detection, local Whisper transcription, the
  part-of-speech privacy scramble, LLM note mining, LLM-invented story arcs,
  comic rendering (local diffusers), and the e-paper image endpoints.
- Validated configuration (`.env`, `GET/PATCH /api/config`, presets, secret
  masking) and optional `WEB_TOKEN` access control.
- The web dashboard: onboarding wizard with a capture-consent gate, settings
  with connection probes, archive and reader.
- The Rust device firmware for the reTerminal E1001 and a desktop simulator.
- Documentation, the Python CI workflow and the repository hygiene guard.
