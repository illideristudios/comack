# Changelog

All notable changes to Comack are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `./scripts/demo.sh`: one command from a fresh clone to a comic in the
  browser, with no LLM, GPU or configuration. It keeps its own settings file
  and data directory under `data/demo/`.
- Demo mode (`DEMO_MODE`) and pluggable pipeline stages: speech-to-text, note
  mining, story writing and image generation are selected by name
  (`STT_BACKEND`, `MINER_BACKEND`, `STORY_BACKEND`, `IMAGE_BACKEND`), with
  built-in offline stand-ins and support for third-party plugins.
- `python -m server` (also installed as the `comack` command): one launcher
  that binds the `HOST` and `PORT` settings.
- `COMACK_DATA_DIR` and `COMACK_ENV_FILE` to move the data directory and the
  settings file.
- Multi-device support: several displays on one server, each with its own
  comic feed, audio stream and hashed device token; `GET /api/devices`.
- Colour e-paper (reTerminal E1002) rendering, new page layouts and story
  pacing.
- Remote-only image generation over an OpenAI-compatible image API.
- Firmware: on-device provisioning portal, runtime device configuration with
  a compile-time fallback, button-press reports, and modem sleep when the
  device is not on a tailnet.
- `scripts/setup.sh` (venv, `.env`, systemd unit) with `--ai`, `--dev`,
  `--no-systemd` and `--with-tailscale`; `scripts/provision-device.sh` for the
  first device flash.
- Simulator keyboard buttons; a lightbox and series bible in the dashboard
  and reader.
- `.dockerignore`, issue and pull-request templates, and this changelog.

### Changed

- The systemd unit, the Docker image and `run_server.sh` start
  `python -m server`, so `HOST` and `PORT` in `.env` decide the bind address
  everywhere. `run_server.sh` reloads on code changes only with `--dev`.
- The Docker image ships `presets/` and keeps downloaded models and the NLTK
  corpus under `data/cache/` on the data volume.
- `deploy_server.sh` requires both arguments, always syncs its own checkout,
  asks before copying, and has `--dry-run` and `--yes`.
- The shipped presets set `STT_BACKEND=whisper`, and `presets/local-gpu.env`
  sets `WHISPER_DEVICE=cpu`. `WHISPER_DEVICE=auto` now lets faster-whisper
  pick the GPU when one is usable.
- NumPy 2.0 or newer is required.
- The database runs in WAL mode with indices; the word pools of the privacy
  scrambler are cached on disk; the e-paper dither is about four times
  faster with identical output.
- The dashboard polls far less: status arrives over the event socket, and
  polling pauses while the tab is hidden.
- The test suite runs against a throwaway data directory with network access
  blocked.

### Fixed

- The systemd unit no longer sets `HF_HUB_OFFLINE=1`, which stopped a fresh
  install from downloading any model.
- Board auto-detection failed on stock macOS bash 3.2 with "unbound
  variable" when no serial port was given.
- `deploy_server.sh` synced the caller's current directory instead of the
  checkout.
- The first-run wizard could not be completed without visiting the image
  step.
- Connection probes reported their own bugs as an unreachable endpoint.
- Dead dashboard sockets were never dropped from the event feed.
- Documentation that contradicted the code: scheduler defaults, an invalid
  `FLUX_DEVICE` value, settings the systemd unit was said to set, and the
  list of outbound connections.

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
