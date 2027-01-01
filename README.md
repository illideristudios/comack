# Comack

[![server](https://github.com/locriani/comack/actions/workflows/server.yml/badge.svg)](https://github.com/locriani/comack/actions/workflows/server.yml)

**Comack is a privacy-first appliance that turns room conversation into an
ever-evolving surreal comic strip.** A Seeed **reTerminal E1001** (ESP32-S3,
7.5″ 800×480 e-paper, PDM microphone) sits in your room and streams audio to a
server you own. The server transcribes what it hears, filters it through a
part-of-speech word-scramble that blurs who said what, and feeds the
scrambled residue to an LLM that mines story material. Stories grow into
multi-panel narrative arcs, get rendered as comics, and appear on the e-paper
on the wall. Raw audio and raw transcripts are never stored or shown — but the
scramble is a blur, not anonymisation: [read what it does and does not
hide](#privacy--ethics-summary) before you point it at a room.

| Dashboard | Archive | Reader |
|---|---|---|
| [![Dashboard: live status, e-paper preview, microphone stream](docs/images/dashboard.png)](docs/images/dashboard.png) | [![Archive: past issues with story-arc timeline](docs/images/archive.png)](docs/images/archive.png) | [![Reader: fullscreen comic reader](docs/images/reader.png)](docs/images/reader.png) |

First run leads with a setup wizard — including an explicit capture-consent
gate — and a settings page whose connection probes report honestly what is
and isn't reachable:

| Onboarding consent gate | Settings with probes |
|---|---|
| [![Onboarding consent gate](docs/images/onboarding-consent.png)](docs/images/onboarding-consent.png) | [![Settings page with connection probes](docs/images/settings-probes.png)](docs/images/settings-probes.png) |

> **No hardware? You don't need the device, an LLM or a GPU to try it.**
> `./scripts/demo.sh` runs the whole pipeline with built-in stand-ins on an
> ordinary laptop — see [the one-command demo](#quickstart).

## Quickstart

**Just look at it (no hardware, no LLM, no GPU):**

```sh
git clone https://github.com/locriani/comack && cd comack && ./scripts/demo.sh
# Dashboard: http://127.0.0.1:8000/     (the script prints it; --port N picks another port)
```

Needs Python 3.11 or newer. The script creates `.venv`, installs the light
core (no torch, no diffusers) and starts the server with `DEMO_MODE=true`: a
canned room transcript goes through the real privacy scramble, a canned story
writer scripts it, and stand-in panels are drawn without a model, so a first
comic is on the dashboard a few seconds after the server starts, with nothing
to configure. The script writes its settings to `data/demo/demo.env` and keeps
the demo's database and comics next to it in `data/demo/`; your own `.env` and
`data/` are never touched. Stop it with Ctrl-C; delete `data/demo/` to start
over. The first run needs the network once, to install the packages and for
the NLTK word lists the scrambler uses.

Every stage the demo swaps out (speech-to-text, note mining, story writing,
image generation) is a plugin you can replace with your own:
[docs/plugins.md](docs/plugins.md).

**The appliance (Docker):**

```sh
git clone https://github.com/locriani/comack && cd comack
cp .env.example .env        # required — compose will create a directory named .env if missing
docker compose up -d --build
# Dashboard: http://localhost:8000/
```

The container includes the AI dependencies; first comic downloads the
configured image model (kept under `data/cache/`, so it survives container
recreation). Point the LLM at any OpenAI-compatible endpoint (onboarding in
the UI, or `.env`) — without it the pipeline stops before mining and
everything else still runs. Defaults bind all interfaces with `WEB_TOKEN`
empty (trusted LAN/tailnet assumption) — set a token before wider exposure;
see [SECURITY.md](SECURITY.md). The compose file uses host networking, which
publishes the port on Linux hosts; on Docker Desktop (macOS/Windows) use the
demo or the venv path instead. Deployment details:
[self-hosting](docs/self-hosting.md).

**A real install without Docker (venv):**

```sh
./scripts/setup.sh          # venv + light core + .env; --ai adds local Whisper and rendering
./run_server.sh             # .venv/bin/python -m server, bound to HOST / PORT from .env
# optional second terminal, a desktop stand-in for the e-paper device:
.venv/bin/python simulator/reterminal_sim.py --host localhost --port 8000
```

`setup.sh` also renders a systemd unit and installs it where systemd is
present; add `--no-systemd` to stay inside the checkout. By hand it is two
commands — `pip install -e .` in a venv, then `python -m server` — and
without an LLM configured the server says so and draws nothing until one is
set. All paths, first run, and the onboarding walkthrough:
[docs/installation.md](docs/installation.md).

## How it works

```
room audio → voice activity detection → Whisper transcription (local)
          → POS word-scramble  ← raw text stops here; only scrambled text goes on
          → LLM story mining → narrative arcs (12–60 panels)
          → comic render (local diffusers or external API)
          → e-paper on the wall + web dashboard/reader
```

The full pipeline, with each stage's guarantees:
[docs/installation.md](docs/installation.md#1-install-the-server) ·
device firmware: [firmware/README.md](firmware/README.md).

## Documentation

| | |
|---|---|
| [docs/installation.md](docs/installation.md) | Server setup, first run, onboarding walkthrough, desktop simulator, pointer to firmware flashing |
| [docs/configuration-reference.md](docs/configuration-reference.md) | Every server setting: meaning, type, default, bounds, hot-apply vs restart |
| [docs/self-hosting.md](docs/self-hosting.md) | Docker Compose, systemd, the deploy script, and `WEB_TOKEN` access control |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Port conflicts, model downloads, VRAM, probe failures, device not appearing |
| [docs/plugins.md](docs/plugins.md) | The four pipeline stages, the built-in plugins, and how to write and register your own |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Dev setup, test commands, PR expectations |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each release |

| Directory | What lives there |
|---|---|
| `firmware/` | Rust device firmware: `no_std` core, desktop simulator, ESP32-S3 binary, vendored C components ([details](firmware/README.md)) |
| `server/` | Python FastAPI server: VAD, transcription, scramble, mining, narrative, rendering, storage, web UI |
| `simulator/` | Python desktop stand-in for the device hardware (`reterminal_sim.py`) |
| `scripts/` | `demo.sh` (one-command demo), `setup.sh` (venv/systemd install), device provisioning |
| `examples/` | `comack-plugin-example`: a complete third-party image-generator plugin to copy from |
| `presets/` | Ready-made `.env` profiles: local GPU, external APIs, CPU only |
| `tests/` | Python test suite (runs without the heavy AI dependencies) |

## Privacy & Ethics (summary)

Comack is built to listen to a room, and that demands care:

- **Designed for your own space** — a device you own, streaming to a server
  you own, storing on a disk you own. No cloud, no accounts. Run it where
  everyone present can see the e-paper, and tell your guests what it is.
- **It listens all the time** — while a device is connected, all speech it
  picks up is transcribed and mined. Secret phrases and "sneaky" mode only
  decide when a comic is *shown*; they do not gate what is heard.
- **Local-first** — mined story lines, story state and comics live in `data/`
  on the machine running the server. Audio and raw transcripts are held in
  memory while they are processed and never written to disk. There is no
  telemetry.
- **The POS scramble blurs; it does not anonymise.** Before any text is sent
  or stored, about a quarter of the words (`POS_SCRAMBLE_RATE`, default
  `0.25`) are swapped for random same-part-of-speech stand-ins, and numbers of
  three or more digits are altered. Most words survive that pass, and so can
  names, places and facts: a given name got through about two times in three
  when we measured it.
  That once-scrambled text is what your LLM endpoint receives first. What is
  stored has been through a second scramble and three LLM rewrites, which
  moves it further from what was said but guarantees nothing. Raise the rate
  for more distance, and self-host the LLM if the room is sensitive.
- **Every outbound connection, listed.** The server makes these, and your
  audio and raw transcripts are not part of any of them:
  - your LLM endpoint (`LLM_URL`, and `MINER_LLM_URL` if you set one)
    receives scrambled text only — self-host both and that text never leaves
    your network. When the endpoint is `openrouter.ai`, each request also carries two attribution headers naming
    this project (`HTTP-Referer`, the project's repository URL, and
    `X-OpenRouter-Title: Comack`); there is no setting to turn them off yet;
  - an external image API, only if you configure one (`FLUX_API_URL`),
    receives panel descriptions written by the LLM. If it answers with image
    links, the server downloads them from whatever host they name;
  - Hugging Face, to download the Whisper and image models you select and to
    check for new revisions when they load (local inference only;
    `HF_HUB_OFFLINE=1` stops the checks once the models are cached);
  - the NLTK data servers, for a one-time download of the part-of-speech
    tagger and the Brown word corpus the scrambler needs. This one is not
    optional: it happens the first time text is scrambled, including in the
    demo. Pre-fetch with `python -m nltk.downloader
    averaged_perceptron_tagger_eng brown` to run fully offline afterwards.

  Your **browser** makes two more when it opens the dashboard: the Tailwind
  script from `cdn.tailwindcss.com` and fonts from Google Fonts (the reader
  loads only the fonts). Those hosts see your IP address, and the script runs
  in a page that holds your `WEB_TOKEN`. Bundling both is on the
  [roadmap](ROADMAP.md).
- **Silence is discarded** — voice activity detection runs first; noise and
  silence are dropped before transcription, not merely ignored. The onboarding
  wizard makes the capture-consent acknowledgement explicit and unavoidable.

This is an art project with a wiretap's surface area, handled accordingly.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup, test commands and PR
expectations. Where the project is headed — and what landed recently — is in
[ROADMAP.md](ROADMAP.md).

## License

MIT — see [LICENSE](LICENSE) and [NOTICE](NOTICE) (which covers the
vendored firmware components: MicroLink, wireguard_lwip, cJSON).
