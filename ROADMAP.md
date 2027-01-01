# Roadmap

A loose backlog of things that did not make the current round. Nothing here is
promised or scheduled — it's the direction of travel. Ideas and PRs welcome.

## Recently landed

Shipped across recent rounds (visible in the git log and the links from
[README](README.md)):

- **Licensing & hygiene** — MIT `LICENSE` (relicensed from Apache-2.0 in
  v0.1.1) with a third-party `NOTICE` covering the vendored firmware
  components.
- **Python CI** — a workflow running Ruff, the pytest suite (light core), the
  JavaScript tests and shell-script checks on push/PR, with the README badge;
  plus a tip-tree hygiene guard.
- **One-command demo and pluggable stages** — `./scripts/demo.sh` shows a
  comic with no LLM or GPU; speech-to-text, note mining, story writing and
  image generation are plugins selected by name, third-party packages can add
  their own through entry points, and `GET /api/plugins` lists what is
  installed ([docs/plugins.md](docs/plugins.md)).
- **Ports and use cases** — comic generation, intake and pacing are plain
  classes behind `typing.Protocol` interfaces (`server/application/`), tested
  with in-memory fakes; the test suite is isolated from the checkout's data,
  the developer's environment and the network.
- **Dashboard accessibility** — modal dialogs with focus management, a live
  region, reduced motion, phone layout.
- **Firmware resilience** — reconnect and poll backoff during a server
  outage; modem sleep when the device is not on a tailnet.
- **Settings-driven launchers** — `python -m server` binds `HOST` / `PORT`
  from `.env`; the systemd unit, Docker image and scripts all start through
  it.
- **Multi-device support** — one server, several displays, each with its own
  comic feed, audio stream, and hashed device token.
- **Validated configuration** — pydantic-settings with bounds and paired
  validators; `GET/PATCH /api/config`; the `presets/` profiles
  (local-gpu / external-api / cpu-only); secret masking; hot-apply vs
  `restart_required` reporting; `.env` persistence.
- **Modular dashboard** — first-run onboarding wizard with an explicit
  capture-consent gate; a settings page with per-field descriptions,
  connection probes and apply-status chips; a comic archive with story-arc
  timeline; a fullscreen reader.
- **Optional access control** — `WEB_TOKEN` bearer auth for `/api` and the
  event feed, with device-critical paths kept open.
- **Documentation** — [docs/](docs/) (installation, configuration reference,
  self-hosting, troubleshooting, plugins) with explicit executed-vs-inspected
  verification notes, tests that fail when the docs drift from the code, and a
  [CHANGELOG](CHANGELOG.md).

## Pipeline & plugins

Known rough edges in the plugin work that landed; each is small and none is
scheduled.

- **A bad selector cannot be repaired from the dashboard.** A stage name in
  `.env` that is not installed stops the server at startup, by design, so the
  fix has to be made in the file. Starting with that stage disabled and a
  banner on the Settings page would be kinder.
- **A plugin that fails to build after it was selected.** `PATCH /api/config`
  checks that the name is installed but does not build the plugin, so a
  third-party factory that raises turns every `/api/status` poll into an
  error until another plugin is selected.
- **Stale "fabricating speech" flag.** `stages.stt_fabricating` in
  `/api/status` is probed at startup and not again after a selector or
  `DEMO_MODE` change on a running server.
- **Entry points are rescanned on every listing.** `GET /api/config` and
  `GET /api/plugins` each scan the installed distributions; a cache in the
  registry would make them cheap again on large environments.
- **Selectors written by hand keep their spelling.** `IMAGE_BACKEND=Stub` in
  `.env` works, but `GET /api/config` reports it as written rather than as
  the choice it matched; only PATCH normalises.
- **First scramble on a cold start.** The scrambler's word pools are built on
  first use without a lock, so speech arriving in the first seconds of a
  first boot can build them twice.
- **The Whisper probe and `HF_HOME`.** The connection probe looks for cached
  models under `~/.cache/huggingface` only; in the Docker image, which moves
  the cache to the data volume, it is expected to report a cached model as
  "will download". Reasoned from the code, not run in a container.
- **Screenshots.** The images in the docs predate the dashboard's
  accessibility pass and have not been retaken.

## Device & display

- **Alternative display drivers.** The e-paper driver targets the reTerminal
  E1001/E1002 800×480 panel; other SPI e-paper modules (and plain OLED/TFT)
  would widen the hardware zoo it runs on.

## Web UI & experience

- **Scene presets.** The settings page edits per-field values and the
  onboarding preflills the three hardware presets, but one-click *scene*
  presets — "party", "office", "quiet evening" — that set several fields at
  once (cadence, scramble rate, arc bounds) don't exist yet.
- **Demo GIFs.** The README now carries real screenshots; short clips of the
  reader and an e-paper refresh cycle are still wanted.

## Security

- **Auth beyond the token.** `WEB_TOKEN` covers `/api` and the event feed,
  and each device can carry its own hashed token. Next layers: a
  reverse-proxy/Tailscale walkthrough for exposure beyond one host, and rate
  limiting.
- **Bundled dashboard assets.** The dashboard loads Tailwind from
  `cdn.tailwindcss.com` and fonts from Google Fonts. Serving both from
  `/static` would make it work offline and remove a third-party script from a
  page that holds the `WEB_TOKEN`.
- **Optional attribution headers.** Requests to OpenRouter carry
  `HTTP-Referer` and `X-OpenRouter-Title` headers naming this project; a
  setting to turn them off does not exist yet.

## Text & language

- **Non-English scrambler support.** The POS scramble is built on NLTK's
  English Penn-Treebank tagger and Brown corpus pools; other languages need
  language-appropriate taggers and word pools.

## Project plumbing

- **A Docker image that has been built in CI.** The image and compose file
  are checked statically only; nothing builds or smoke-tests the container
  yet, and the project's own documentation passes have not built it either. A light image (core dependencies, external APIs), a non-root user, a
  healthcheck and a port mapping that works on Docker Desktop belong to the
  same piece of work.
- **Older Node and Linux CI.** The JavaScript tests have only been run on
  Node 26 locally (CI uses 22; 20.4 is the declared floor), and the
  compositor's golden image hashes were captured on macOS; neither has been
  confirmed on every platform it claims.
- **Reproducible installs.** `requirements.txt` and `pyproject.toml` hold
  minimum versions, not pins; a lockfile would make Docker and CI installs
  repeatable.
- **Pre-fetched scrambler data.** The NLTK tagger and corpus download on
  first use; fetching them at install time would let the server start on a
  host that is already offline.
- **Code of conduct.** Not written yet; it needs a real contact to be worth
  having.
