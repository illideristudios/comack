# Comack firmware (Rust)

Firmware for the Seeed **reTerminal E1001** (ESP32-S3, 7.5" 800x480 e-paper,
PDM microphone). It joins the tailnet as a native Tailscale node, streams room
audio to the Comack server, and shows the latest comic, with the front buttons
for browsing older issues and firing the trigger.

## Layout

```
firmware/
├── Cargo.toml              host workspace (core + simulator)
├── crates/
│   ├── comack-core/        no_std, no alloc, no unsafe: all the logic
│   │   └── src/
│   │       ├── domain/       entities and pure rules
│   │       ├── application/  use cases + ports (traits)
│   │       └── adapters/     HTTP, WebSocket, JSON, e-paper driver, buttons
│   └── comack-sim/         std adapters + desktop simulator + end-to-end tests
├── esp/                    ESP32-S3 binary (own workspace, Xtensa toolchain)
│   └── src/                ESP-IDF/MicroLink adapters + composition root
└── components/             vendored C: MicroLink (Tailscale), wireguard_lwip, cJSON
```

## Architecture

Clean Architecture, with dependencies pointing inward only:

| Layer | Where | Contents |
|---|---|---|
| Domain | `comack-core::domain` | `Frame`, `Issue`, `Navigator` (browse and snap-back rules), `ButtonPanel` (edge detection), `StreamStats`/`PeakMeter`, `NetworkRotation`, `DeviceConfig` (bounded runtime configuration + its versioned codec) |
| Application | `comack-core::application` | `ComicViewer` and `AudioStreamer` use cases; ports `ComicSource`, `ComicTrigger`, `FrameDisplay`, `ButtonInput`, `Clock`, `AudioSource`, `AudioUplink`/`AudioSession`, `DeviceConfigStore` (+ the stored-or-fallback resolver) |
| Interface adapters | `comack-core::adapters` | `HttpComicService` (HTTP/1.1), `WebSocketUplink` (RFC 6455), `Epd7in5` (embedded-hal 1.0 SPI/GPIO), `ActiveLowButtons`, all written against a small `TcpConnector`/`TcpStream`/`HostResolver` boundary |
| Frameworks and drivers | `esp/`, `comack-sim` | MicroLink FFI (`Tailnet`), ESP-IDF Wi-Fi, I2S PDM, SPI and GPIO; or `std::net`, a PBM file and a synthetic microphone |

SOLID in practice:
- **Single responsibility:** each port and adapter does one job. For example, `Navigator` only decides *what* to show, and `ComicViewer` only orchestrates.
- **Open/closed:** a new transport or display is a new adapter. The use cases don't change.
- **Liskov substitution:** the simulator, the test doubles and the device all satisfy the same port contracts, and the tests run against each of them.
- **Interface segregation:** ports are small. `ComicSource` and `ComicTrigger` are separate traits.
- **Dependency inversion:** the use cases depend on traits. Concrete types are chosen only in the two composition roots (`esp/src/main.rs`, `comack-sim/src/main.rs`).

Use cases never sleep. Each `tick()` does one step of work and returns how long to wait before the next one. Scheduling lives in the composition root, so every step is deterministic under test.

## Testing

```sh
cd firmware
cargo test --workspace                                    # unit, property and end-to-end tests
cargo clippy --workspace --all-targets -- -D warnings     # pedantic lints are on
cargo build -p comack-core --target thumbv7em-none-eabihf # proves the core is no_std
```

- **Unit tests** cover every domain rule, both use cases (with in-memory fakes), the protocol encoders and parsers, and the e-paper driver. The driver's command sequence, reset pulse, pixel inversion, chunking and BUSY timeout are checked against recording SPI/GPIO fakes.
- **Property tests** (`proptest`) check that the HTTP body is identical however the response is split across reads, that WebSocket frames round-trip at any length, that `issue_number` parses for any `u32`, that parsers never panic, and that the peak level is computed correctly.
- **End-to-end tests** (`comack-sim/tests`) run the real use cases and adapters over loopback sockets against a fake Comack server that speaks HTTP and WebSocket. They also launch the simulator binary and check the PBM file it writes.

## Desktop simulator

Runs the real core against a live server. It streams synthetic speech and silence, and writes the screen to a PBM image:

```sh
cargo run -p comack-sim -- --host localhost --port 8000 --out screen.pbm
# type f / b / t + Enter for forward / back / trigger
```

## Building and flashing the device

One-time setup:

```sh
cargo install espup ldproxy espflash
espup install --targets esp32s3 --toolchain-version 1.100.0.0   # Xtensa Rust ("esp" channel)
. ~/export-esp.sh
```

The Xtensa toolchain is pinned because a plain `espup install` takes the
newest one, and a newer compiler has broken this build before. Both boards
were last built (1 January 2027, on an Apple Silicon Mac) with this set:

| Piece | Version | Pinned in |
|---|---|---|
| Xtensa Rust (`esp` channel) | 1.100.0.0 | the `espup` command above; `version` in `.github/workflows/firmware.yml` |
| ESP-IDF | v5.5.5 | `esp/.cargo/config.toml` (`ESP_IDF_VERSION`) |
| esp-idf-svc / esp-idf-sys / esp-idf-hal | 0.54.3 / 0.39.1 / 0.48.1 | `esp/Cargo.toml`, `esp/Cargo.lock` |
| embuild | 0.33.8 | `esp/Cargo.toml`, `esp/Cargo.lock` |
| espup / ldproxy | 0.19.0 / 0.3.5 | not pinned |

ESP-IDF's own compilers (GCC 14.2.0 and clang 19.1.2 for v5.5.5) are
downloaded by the build into `esp/.embuild/`; nothing else has to match.
"Built" means compiled and linked: this set has not been flashed to a
device, so Wi-Fi, audio, the e-paper panel and Tailscale are untested on it.
When you move any of these, build both boards (`cargo build --release` and
`cargo build --release --features e1002`) and update this table and the
workflow together.

Then:

```sh
cd firmware/esp
cp src/secrets.rs.example src/secrets.rs   # compile-time fallback: Wi-Fi networks + Tailscale auth key
cargo run --release                        # builds ESP-IDF v5.5.5 on first run, flashes, opens the monitor
```

The compile-time fallback carries the server address too. `SERVER_HOST` and
`SERVER_PORT` in `secrets.rs` set it; `scripts/provision-device.sh --server`
writes them for you. Left empty, the build falls back to `SERVER` in
`firmware/crates/comack-core/src/config.rs`, which is `localhost:8000` —
right for the desktop simulator, not for a real device. Either way the value
is compiled in, and a configuration saved on the device (through the portal)
overrides it.

All ESP-IDF configuration lives in `firmware/esp/sdkconfig.defaults`; the build reads no other sdkconfig file.

`esp-idf-sys` builds the vendored C components in `components/`. It also generates Rust bindings for `microlink.h` as `esp_idf_svc::sys::microlink`.

### Troubleshooting the build

- **`error[E0609]: no field _stdin on type _reent`** (also `_stdout`,
  `_stderr`) in `esp-idf-sys/src/stdio.rs`. The generated bindings hold an
  empty `pub struct _reent { _address: u8 }`. This happened with
  esp-idf-sys 0.38.1 and the toolchain a plain `espup install` gave in late
  2026 (Xtensa Rust 1.100.0.0, esp-clang 22.1.4): that release generates the
  bindings with espup's clang. esp-idf-sys 0.39.1 uses the libclang that
  ESP-IDF v5.5 ships for itself (the build log says
  `Using libclang from '…/esp-clang-libs/…'`). If you see the error, check
  that `esp/Cargo.lock` still has esp-idf-sys 0.39.1 or newer and build with
  `--locked`; if you changed versions, delete `esp/target` and rebuild.
- **`error: rustc interrupted by SIGSEGV`** with `XtensaSizeReduce` in the
  backtrace, while compiling `std` or another dependency. Xtensa Rust
  1.100.0.0 does this now and then (2 of 11 builds here, on a busy machine).
  It is not caused by the code: run the same `cargo build` again and it
  continues from the crates already built. The CI job retries once for this.
- **The first build stalls while downloading.** It fetches ESP-IDF and about
  560 MB of compilers into `esp/.embuild/`. Rerun the build; finished
  downloads are kept.

## Provisioning a device

The first flash always needs USB. After that, the settings live on the device
and the portal changes them with nothing but a phone. The same fields
(Wi-Fi SSID and password, server address, device name, optional Tailscale
auth key) feed every path:

- **On-device portal** (primary): whenever the device has no stored configuration and no usable compile-time fallback — or you hold all three front buttons together for 10 seconds — it broadcasts a password-protected (WPA2) `comack-setup` Wi-Fi network, draws the password, a join QR code and instructions on the e-paper, and stores everything on-chip when you save. Network changes later need no cable.
- **`scripts/provision-device.sh`** (assisted first flash): since the first
  flash needs a cable anyway, this script collects the same fields at the
  computer and drives the build-and-flash in one step. It renders
  `firmware/esp/src/secrets.rs` — the compile-time **fallback** the firmware
  boots with until a runtime-stored config exists.

### The on-device portal

When the portal runs, the e-paper shows the steps: join the Wi-Fi network
`comack-setup`, then open the address shown on the e-paper (<http://192.168.71.1>) in a phone or laptop browser.
The page collects:

| Field | Meaning | Validation before anything is saved |
|---|---|---|
| Wi-Fi SSID | your home network, ≤ 32 characters (802.11 limit) | non-empty, bounded |
| Wi-Fi password | WPA2 passphrase, ≤ 64 characters | bounded |
| Server address | hostname or `ip:port` (`:port` optional, default 8000) | non-empty, bounded; the form never echoes stored secrets back |
| Device name | shown on the server's dashboard | blank uses the default `comack-display` |
| Tailscale auth key | optional, `tskey-auth-…` | **empty is legitimate**: the device runs LAN-only (no tailnet); the server must then be reachable on the same network by DNS name or literal IP |

On save the firmware validates, writes the on-chip NVS store, closes the
`comack-setup` network, and joins your Wi-Fi; the e-paper shows the connecting
steps and, if the server cannot be reached, a screen that names the retry
loop. Rejected submissions save nothing — the config is never left half-set
— and the portal stays up for a corrected entry.

**The setup gesture is all three front buttons (GPIO 4/5/3) held together.** Holding them for 10 seconds from any state — including normal operation — records a flag and restarts into the portal (no need to keep holding through the reboot). The instructions and error screens name it. Button presses count after a 300 ms grace window so the gesture never also fires a trigger, forward or back; everything is ignored until all three are released.

MicroLink initialises from the stored key when one is set; with an empty key
the device never joins a tailnet and talks plain LAN TCP to the server. The
portal is comack-owned end to end: the vendored MicroLink config UI stays
compiled out (it is unreachable before Wi-Fi exists and manages the wrong
Wi-Fi list), and MicroLink keeps doing tailnet transport only.

### Manual hardware checklist

What follows is **not automatable in this repo** — there is no QEMU or
on-target test rig, so these checks are the owner's, on hardware:

1. **Fresh device:** flash with no stored config and an empty
   `secrets.rs` network list → the device boots into the portal and the
   e-paper shows the join instructions.
2. **Phone join:** join `comack-setup`, open the address on the e-paper (`http://192.168.71.1`), fill the
   form, save → the device leaves AP mode, joins the home Wi-Fi and comes
   online on the dashboard.
3. **Network change without a cable:** hold all three buttons 10 s → the portal returns; join it and enter the new network → the device reconnects, still with no cable.
4. **Server-down error screen:** with the device running, stop the server →
   after a connect failure the e-paper shows the unreachable screen naming
   the retry loop; start the server again → the device recovers on its own.
5. **LAN-only mode:** save the form with an empty Tailscale key → the device
   never joins a tailnet and reaches the server over the LAN.

### The assisted-flash script

The script renders `firmware/esp/src/secrets.rs` from the checked-in
`secrets.rs.example`, then runs the same `cargo build --release`
and `espflash flash` as the manual flow above. Run it from the repo root:

```sh
./scripts/provision-device.sh                             # interactive prompts
./scripts/provision-device.sh --ssid HomeNet --password '…' --yes
./scripts/provision-device.sh --help                      # all flags
```

| Flag | Meaning | Default |
|---|---|---|
| `--ssid`, `--password` | Wi-Fi credentials for the device | prompted (password input hidden) |
| `--server` | server hostname or `ip:port` | `localhost:8000` |
| `--name` | device name | `comack-display` |
| `--tskey` | Tailscale auth key (`tskey-auth-…`) | empty — placeholder kept |
| `--serial-port` | serial device for flashing or monitor | auto-detected by espflash |
| `--e1001` / `--e1002` | force monochrome or Spectra 6 colour build | auto-detected via `scripts/detect-reterminal-board.sh` |
| `--yes` | never prompt (for scripted use) | — |
| `--no-secrets` | leave `secrets.rs` untouched; build and flash it as-is | — |
| `--no-flash` | render and build only | — |
| `--force` | build and flash even when nothing changed | — |
| `--force-secrets` | overwrite a differing, hand-edited `secrets.rs` | — |
| `--monitor` | attach `espflash monitor` instead of flashing on a no-op run | — |

Behaviour worth knowing:

- **Board auto-detect.** E1001 and E1002 share the same USB UART and ESP32-S3,
  so the script cannot read the panel type from the chip ID. It calls
  `scripts/detect-reterminal-board.sh`, which checks a MAC→board cache
  (`firmware/esp/.board-by-mac`), then the boot log / flash for a
  `COMACK_BOARD=` marker. Override with `--e1001` / `--e1002`; a successful
  flash updates the cache.
- **Idempotent.** After a successful flash the script records what it flashed
  in `firmware/esp/.provision-state` (hashes only — no secrets, and
  gitignored). Rerunning with the same values is a no-op; `--force` re-flashes.
- **Hand edits are protected.** If `secrets.rs` exists and differs from both
  the rendered output and the last scripted flash, the script asks before
  overwriting — and refuses when `--yes` suppresses prompts. Override with
  `--force-secrets`, or flash a hand-edited `secrets.rs` as-is with
  `--no-secrets`.
- **Values are Rust-escaped.** Quotes and backslashes render correctly; the
  rendered file is written `0600` and `secrets.rs` is gitignored.
- **Inputs are validated.** SSIDs over 32 characters (the 802.11 limit) and
  server values that are not `host[:port]` or a bare IP are rejected before
  anything is written. A short Wi-Fi password or a key that does not start
  with `tskey-auth-` warns but proceeds.

`--server` is compiled into the flash: the script writes it to `SERVER_HOST`
and `SERVER_PORT` in the rendered `secrets.rs`, and the firmware uses those
instead of the `SERVER` default (`localhost:8000`) in
`firmware/crates/comack-core/src/config.rs`. Passing the default, or nothing,
leaves them empty and the `config.rs` value applies.

`--name` is not compiled in. The device name is still the `DEVICE_NAME`
constant in `config.rs`; the script only notes when yours differs. Edit the
file before flashing, or set the name in the portal after first boot.

Once a configuration is saved through the portal, the server and device name
stored on the device win over both. Leaving `--tskey` empty
keeps the placeholder: the device will not join a tailnet — after a portal
save it runs LAN-only; with a fallback boot, a server given by a MagicDNS
name will not be reachable by name either — pass `--server` a literal IP
for a tailnet-less LAN setup.

Verification notes: executed here — `bash -n` and `shellcheck` clean, plus a
stubbed-toolchain functional suite covering rendering and escaping, no-op
reruns, `--force`, overwrite protection, validation, the exact `espflash`
arguments, and interactive prompts (via pty). Not executed here — a real
ESP-IDF build and device flash need the Xtensa toolchain and hardware; the
flag surface mirrors the manual flow documented above.
## Device configuration

At boot the device resolves one `DeviceConfig`: the Wi-Fi networks to join
(primary first), the server host and port, the device name, the device
identity, and the Tailscale auth key.

1. **Stored configuration first.** The `NvsDeviceConfigStore` adapter reads
   the `device_config` blob in the `comack` NVS namespace. The on-device
   setup portal writes it (see "Provisioning a device" above); until then
   the namespace is simply empty.
2. **Compile-time fallback.** With nothing stored — or the store unreadable —
   the build's `secrets.rs` (networks, device identity, Tailscale key, and
   the server address when `SERVER_HOST` is set) and `config.rs` constants
   (`comack-display`; `localhost`, port 8000 when `SERVER_HOST` is empty)
   apply, with a logged reason. Already-flashed devices therefore boot
   exactly as before, and `secrets.rs` stays supported.

Both paths run through the same bounded type (`comack_core::domain`:
`DeviceConfig`, at most 5 networks) and the same `DeviceConfigStore` port,
so the store is an in-memory fake in the host tests.

### Device identity on the wire

The identity pair (`device_id` + `device_token`, both empty until
configured) rides on the identity-aware server requests — the audio
WebSocket handshake (`GET /ws/audio`), the comic poll
(`GET /api/comics/current`), and the trigger (`POST /api/trigger`) — as
`?device_id=&device_token=` query parameters, matching the server's device
registry (`server/devices.py`). Empty values keep the pre-identity wire
behavior: the request lines stay bare and the server binds the device to
its auto `default` device. An id without its matching token goes out as-is
and is rejected server-side — never silently downgraded. The per-issue
frame fetch (`GET /api/comics/{n}/bin`) deliberately carries no identity:
issue numbers are a global namespace and the tailnet is the trust
boundary.

### Verification notes

- **Executed:** save/load/clear round-trip and empty-store fallback against
  the in-memory store (`cargo test --workspace`); the versioned codec round-
  trips every bounded field shape; `cargo build -p comack-core --target
  thumbv7em-none-eabihf` proves the config and credential types are no_std.
- **Executed:** the esp32s3 cross-compile builds the NVS adapter and the
  access-point configuration builder (`wifi::access_point_configuration`),
  proving the SoftAP mode API is available and links on this stack.
- **Executed:** text rendering to the e-paper frame — `comack_core::domain`
  `draw_text` renders the printable ASCII set with a 5×7 font, covered by
  unit tests and visually inspected via the simulator's `text_sample` PBM.
- **Not executed (hardware):** an actual NVS read/write cycle on the ESP32-S3
  and switching the radio into access-point mode. Both are on the setup
  portal PR's hardware checklist; no QEMU emulation exists in this repo.

## Power

The device is designed for USB power; there is no battery budget and no
deep or light sleep between polls.

- **Tailnet mode** (a Tailscale auth key is configured): Wi-Fi power save is
  off (`WIFI_PS_NONE`), because WireGuard wants low latency.
- **LAN-only mode** (no auth key): the radio uses modem sleep
  (`WIFI_PS_MIN_MODEM`), staying associated and waking for DTIM beacons.

The rule is `comack_core::domain::wifi::power_save_for`, unit-tested on the
host. **Not measured:** current draw in either mode, and whether modem sleep
affects the continuous audio stream. The owner's manual check on hardware:
boot LAN-only, confirm the server keeps receiving audio chunks without gaps
or reconnects, and that button presses and comic fetches still respond.

## Security model

- **Secrets are stored unencrypted.** The Wi-Fi passwords, the device token
  and the Tailscale auth key sit in plain text in the `comack` NVS namespace
  (or in the firmware image, for the compile-time `secrets.rs` fallback).
  Neither flash encryption nor NVS encryption is enabled, so anyone with
  physical access to the board can read them over USB.
- **Comack's own log lines carry no secrets.** The firmware logs whether an
  auth key is configured, never any part of it. The vendored MicroLink
  component's logging was not audited.
- **Erasing.** Before handing a device on, wipe the whole flash (stored
  config and firmware image) with `espflash erase-flash`, then revoke the
  Tailscale auth key in the Tailscale admin console. The Comack server has
  no way to revoke a device token, so a token read off the board stays
  valid there. Holding all three buttons for 10 s only reopens the portal
  to overwrite the stored config; it is not a secure erase.

## Board wiring

| Function | GPIO |
|---|---|
| PDM mic CLK / DIN / power enable | 42 / 41 / 38 |
| E-paper SCK / MOSI / CS / DC / RST / BUSY (active low) | 7 / 9 / 10 / 11 / 12 / 13 |
| Buttons: forward (right white) / back (left white) / trigger (green) — **all three held 10 s opens the setup portal**, active low | 4 / 5 / 3 |
| Onboard LED, active low (LOW = on) | 6 |

## Behaviour compared with the C++ firmware

The port keeps the C++ firmware's timings while the server is reachable: poll every 10 s, re-poll 2 s after a trigger while a new comic generates, snap back after 60 s of browsing, sample buttons every 50 ms, send 100 ms audio chunks, report every 50 chunks, and wait 2 s before the first audio reconnect. It also keeps the proven e-paper init sequence and the Wi-Fi rotation. These things changed on purpose:

- **Retries back off during an outage.** The C++ firmware retried at a fixed pace for ever. Now each failed audio reconnect doubles the wait, 2 s up to 60 s, and each failed comic poll doubles it, 10 s up to 120 s. A delivered audio chunk resets the audio wait to 2 s; a successful poll resets the poll wait to 10 s, and any button press brings the next poll back within 10 s. A stream that was delivering audio and then drops still reconnects at once. The Wi-Fi rejoin loop and the boot-time server probe still retry every second.

- **The trigger fetches and shows on the press itself.** The C++ firmware waited for the 2 s re-poll; now a successful trigger POST polls, downloads and shows on the same tick. The 2 s cadence remains as catch-up while the server generates, until one cycle past the normal poll interval.

- **Every press reports to the server and lights the onboard LED.** Each dispatched press POSTs `/api/device/buttons` with `{"button": "forward" | "back" | "trigger"}` before the viewer acts on it — the dashboard flashes a matching chip — and the GPIO 6 LED stays lit for 150 ms. Reporting never blocks navigation: transport errors and non-2xx replies are logged and dropped.

- **Presses are latched across blocking work.** The e-paper refresh and comic downloads block the main loop, and the C++ firmware sampled the buttons only between those windows; a press fully contained in one was lost. Falling-edge GPIO interrupts now latch such presses and the next 50 ms sample dispatches exactly one edge per latched press.

- **HTTP status codes are checked.** A 404 from `/api/comics/current` means "nothing revealed yet". A frame only counts if the status is 200 and exactly 48 000 bytes arrive.
- **The peak meter handles `i16::MIN` (−32768).** In C, negating it overflowed.
- **The JSON parser accepts whitespace around `:`.**
- **WebSocket frames use the 64-bit length form above 64 KiB.** C only had the 16-bit form. Audio chunks never reach that size.
- **Wi-Fi also rotates when joining a network fails,** not only on disconnect.
- **ESP-IDF is v5.5.5** (was 5.3.1), the version esp-idf-svc 0.54 is built and tested against.
- **The app partition is 3 MB** (`partitions.csv`, flashed by espflash). The C build used the IDF's 1.5 MB single-app layout.
