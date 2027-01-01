# Self-hosting

Running Comack on a machine you own, for longer than a terminal session —
Docker Compose, systemd, Tailscale, and the optional `WEB_TOKEN` access
control.

Three deployment shapes; pick by where rendering happens:

| Shape | Fits | Notes |
|---|---|---|
| [Docker Compose](#docker-compose) | "Just run it" on a Linux box | Image includes the full AI stack; settings live in `.env`, and settings, data and downloaded models survive recreation |
| [systemd + venv](#systemd-venv--the-local-gpu-profile) | A machine that should start Comack at boot, typically the one with the GPU | What `scripts/setup.sh` sets up |
| Light server + external APIs | A small box (or laptop) with no GPU; rendering and mining happen elsewhere | `presets/external-api.env`, `python -m server` in a venv or tmux |

(To only look at Comack, none of this is needed: `./scripts/demo.sh` — see
[installation](installation.md#0-the-one-command-demo).)

Verification status for this page, stated up front. **Not executed:** a
`docker build` or container run (no Docker daemon was available in any
documentation pass; the `Dockerfile`, `.dockerignore` and compose file were
checked by reading them against the code), and installing or starting the unit
on a real systemd host. **Executed for real:** `./scripts/setup.sh --dev
--no-systemd` from a fresh clone on macOS, twice, followed by
`./run_server.sh`. **Executed by the test suite** (`tests/test_ops_files.py`, with
stand-in tools on `PATH`): `scripts/setup.sh` rendering the unit in a
throwaway checkout (real user and paths, no placeholders, `--no-systemd`,
`--dev`, an existing `.env` left untouched); `deploy_server.sh` (usage errors,
dry run, confirmation, and that it syncs its own directory); static checks of
`comack.service`, the `Dockerfile` and `.dockerignore`; `bash -n` and
shellcheck on every script. The `--with-tailscale` path was **partially
exercised** earlier: its already-installed / already-connected skips and its
installer-failure fallback ran; a real install and `tailscale up` did not.
The `WEB_TOKEN` behavior was **executed and verified** against a running
server.

## Docker compose

```sh
git clone https://github.com/locriani/comack && cd comack
cp .env.example .env     # settings live here — the container mounts it
docker compose up -d --build
# Dashboard: http://localhost:8000/
```

What you get (from `docker-compose.yml` and the [Dockerfile](../Dockerfile)):

- **`build: .`** — the image is `python:3.11-slim` plus `requirements.txt`,
  which carries the **full AI stack** (torch, diffusers, faster-whisper) on
  top of the light core, plus the `presets/` the onboarding wizard prefills
  from. Expect a multi-gigabyte image. First comic downloads the configured
  image model (SD-Turbo by default).
- **The container runs `python -m server`**, which binds the `HOST` and
  `PORT` settings. The image pins neither, so `PORT=8001` in `.env` moves the
  server.
- **`network_mode: host`** — the server binds the host's ports directly; the
  device streams to the same address the dashboard uses. There is no separate
  port mapping to edit. Host networking publishes ports on **Linux** hosts;
  Docker Desktop on macOS and Windows does not expose them by default, so use
  the venv path (or the demo) there.
- **`./.env` bind-mounted to `/app/.env`** — the container reads its settings
  from the same `.env` a venv install uses, and dashboard edits persist into
  it ([details below](#settings-with-compose)). Create it before the first
  `up` (the `cp` above): if the host file is missing, Docker creates a
  *directory* at that path and the server cannot read its settings.
- **`./data` bind-mounted to `/app/data`** — comics and the database survive
  rebuilds and live where you can back them up. Downloaded models and the
  scrambler's NLTK corpus go to `data/cache/` (the image sets `HF_HOME` and
  `NLTK_DATA` there), so recreating the container does not download them
  again.
- **`restart: unless-stopped`**.

### Settings with compose

The container reads its settings from the repo-root `.env` (bind-mounted to
`/app/.env`) — the same file a venv install uses, seeded from
[`.env.example`](../.env.example). `PATCH /api/config` and the settings page
persist their changes to that file, so **edits made in the dashboard survive
container recreation**. To change a setting: edit `.env` (or use the
dashboard) and `docker compose up -d` — hot-applied settings take effect
immediately, the restart-required ones on the recreate. The compose file sets
no environment variables of its own, so `.env` is authoritative (a real
environment variable would still outrank it — see
[how configuration works](configuration-reference.md#how-configuration-works)).

Check the compose file on your machine with `docker compose config -q`
(exit 0 means the syntax and schema are fine).

## systemd (venv) — the local-GPU profile

To run the server as a system service,
[`scripts/setup.sh`](../scripts/setup.sh) does the whole path: it creates the
venv, installs the light core (`--ai` adds the full
torch/diffusers/faster-whisper stack), seeds `.env`, and renders
[`comack.service`](../comack.service) with your user and real paths into
`comack.service.rendered` — installing it when systemd is present, printing
the copy commands when not. `--no-systemd` renders the file and stops there:
no `sudo`, nothing changed outside the checkout. The closing "Next steps"
lists `systemctl` only when the unit was actually installed. An existing
`.venv` is reused, including one made by `uv venv`.

```sh
./scripts/setup.sh            # add --ai for the local inference stack
sudo systemctl enable --now comack
journalctl -u comack -f       # watch the startup log
```

To start from the local-GPU hardware profile instead of the defaults, pick it
in the onboarding wizard. On a fresh install you can also copy
`presets/local-gpu.env` over `.env` before the first start; that replaces the
whole file, so do not do it on a machine that is already configured.

The unit sets no Comack setting. It starts `.venv/bin/python -m server`,
which binds the `HOST` and `PORT` settings, waits for
`network-online.target`, and sets only `PYTHONUNBUFFERED=1`. Everything else —
`LLM_URL`, the image model, the silence gate — is read from the repo-root
`.env`, so edits made in the dashboard's settings page take effect. A fresh
install can download its models: the unit does not set `HF_HUB_OFFLINE`.
(Once models are cached you may add `Environment=HF_HUB_OFFLINE=1` yourself
to skip the per-load revision check; remove it when a new model needs
downloading.)

Real environment variables in a unit **win over `.env`**. If you add an
`Environment=` line for a setting and a later dashboard edit "doesn't take",
that line is why — remove it (edit `comack.service`, re-run
`scripts/setup.sh`, re-install the rendered file), then `daemon-reload` +
`restart`.

## Deploying to a remote host

[`deploy_server.sh`](../deploy_server.sh) rsyncs the repo to a host
you control — a LAN name, IP, or Tailscale hostname:

```sh
./deploy_server.sh --dry-run comack@myhost.tail1234.ts.net /home/comack/comack   # show what would be copied
./deploy_server.sh comack@myhost.tail1234.ts.net /home/comack/comack             # asks before copying; --yes skips the question
```

Both arguments are required; without them the script prints its usage and
exits. It always syncs the checkout it lives in, whatever directory you call
it from. It excludes `.env` (the target's own settings are authoritative
there), `.venv`, `.git`, `firmware/`, `tests/`, local caches, and `data/` (the
target builds its own history). It prints the follow-up commands (compose, or
the systemd path above); it does not install anything on the target by
itself.

## Tailscale

The device is a native tailnet node (via its vendored MicroLink client) and
resolves the server by its Tailscale **MagicDNS** name. Give the device that
name as its server address: in the on-device setup portal, or with
`scripts/provision-device.sh --server` at the first flash (both are described
in [firmware/README.md](../firmware/README.md#provisioning-a-device)). With
no address set the firmware falls back to `localhost`, which only suits the
desktop simulator.

The one-script path — installs tailscaled with the official installer, then
joins (key from the `TS_AUTH_KEY` environment variable, a prompt, or the
interactive login URL; whichever step is already done is skipped):

```sh
TS_AUTH_KEY=tskey-auth-… ./scripts/setup.sh --with-tailscale
```

The same two steps by hand:

```sh
curl -fsSL https://tailscale.com/install.sh | sh   # official installer
sudo tailscale up                                  # prints a login URL, or:
sudo tailscale up --auth-key=tskey-auth-… --hostname=my-server
```

- **Auth keys** are pre-generated at
  [login.tailscale.com](https://login.tailscale.com) (`tskey-auth-…`);
  `--auth-key=` lets a headless box join without a browser.
- **Name the server's node whatever you like** (`--hostname=my-server`) —
  then enter that name as the device's server address (on-device portal, or
  `scripts/provision-device.sh --server my-server`). A configuration saved
  through the portal is stored on the device and wins over the compiled-in
  fallback. A server that should stay connected indefinitely is also a
  candidate for disabling key expiry in the admin console — a security
  tradeoff, so only for machines you trust.
- **WEB_TOKEN and the tailnet:** with `WEB_TOKEN` empty, browser-facing
  APIs are open — defensible because the tailnet is a private, single-user
  network, and the device's paths must stay tokenless regardless (see the
  next section). Set `WEB_TOKEN` when you want the browser APIs locked even
  inside the tailnet; it is one layer, not the only one.

Verification: the install and join steps follow Tailscale's documented
Linux install ([tailscale.com/kb/1031/install-linux](https://tailscale.com/kb/1031/install-linux))
and were **inspected, not executed** against a real tailnet (none in the
verification sandbox); `--with-tailscale`'s skip logic and its
installer-failure fallback were exercised in that sandbox.

## Access token (WEB_TOKEN)

Optional. With `WEB_TOKEN` empty (the default), everything is open — the
appliance assumes a single-user network such as a tailnet. When set, the
split (verified against a running server; exact rules in
[`server/auth.py`](../server/auth.py)):

**Requires the token** — everything under `/api` plus the `/ws/events` feed.
Browsers send `Authorization: Bearer <token>` via fetch; the event-feed
WebSocket, which cannot set headers, appends `?token=` (accepted only on that
path). The server's own log blanks `token=` and `device_token=` values, but a
reverse proxy in front of it logs full URLs unless you configure it not to.

**Always open, on purpose**:

- `/` and `/reader` — the HTML shells. They are the same static code
  `/static/` serves; a browser cannot attach Authorization headers to
  top-level navigation, so gating the shells would 401 the page itself and
  the in-page token challenge could never boot.
- `/static/**` — code only.
- `/ws/audio` — the microphone stream; the firmware has no header capability
  and the appliance must keep working unattended.
- Comic reads the device and `<img>` tags need:
  `/api/comics/current` (+ `.png`/`.bin`), `/api/comics/<n>/png|bin`, and the
  per-panel `/api/comics/<n>/(color|panelN).png`.

Token comparisons are constant-time.

### Setting it

Any of the usual ways — it is a normal hot-applied setting:

```sh
curl -X PATCH localhost:8000/api/config \
  -H 'Content-Type: application/json' -d '{"WEB_TOKEN": "s3cret"}'
# → {"results": {"WEB_TOKEN": "applied"}}
```

(or the settings page's WEB_TOKEN field, or a line in `.env`, or a real
environment variable for compose/systemd — which then outranks `.env`).

What you see in a browser: the dashboard shell still loads (it is just code),
its API calls get 401s, and the page prompts once for the token, remembering
it in the browser's localStorage.

Verified behavior when set (all executed):

| Request | Result |
|---|---|
| `GET /api/status` no token | 401 |
| `GET /api/status` wrong token | 401 |
| `GET /api/status` right Bearer token | 200 |
| `GET /` and `GET /reader` no token | 200 (shells) |
| `GET /api/comics/current` no token | not-401 (open device path; 404 only because no comic existed yet) |
| `GET /api/comics/history` no token | 401 (gated) |
| `PATCH /api/config` no token | 401 — **unsetting the token requires the token**: send the same Bearer header with `{"WEB_TOKEN": ""}` |

Choose a long random value (`openssl rand -hex 32`). Combining with a reverse
proxy or Tailscale is encouraged — see [Tailscale](#tailscale) above; the
token is one layer, not the only one.
