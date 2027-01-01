"""
Comack Main Server.
FastAPI application with WebSocket audio streaming, real-time VAD, the comic
scheduler (one comic per device every COMIC_MIN_MINUTES to COMIC_MAX_MINUTES,
paced by the room notes collected), sneaky silence dispatcher, and REST API.

Also the composition root: the use cases in server/application are built here,
per call, from this module's globals and the selected generation stages
(server/generation), so a test or an operator can swap any one of them.
"""
import re
import time
import json
import socket
import asyncio
import logging
from functools import lru_cache
from pathlib import Path
from typing import Set, Dict, Any, List, NamedTuple
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel
from contextlib import asynccontextmanager

from server.devices import (
    AUDIO_STREAMER,
    EVENT_SUBSCRIBER,
    MAX_NAME_LENGTH,
    device_registry,
    display_name,
    generate_device_token,
    hash_device_token,
    public_device,
    resolve_device,
    unique_device_id,
)
from server.auth import authorized
from server.config import settings, warn_on_unknown_env, COMICS_DIR, STATIC_DIR
from server.config_api import router as config_router
from server.config_test import router as config_test_router
from server.events import EventHub
from server.tasks import spawn
from server.storage import DEFAULT_DEVICE_ID, db
from server.pipelines import pipelines
from server.redaction import redact_logger
from server.privacy import pos_scrambler
from server.privacy.pos_scrambler import pools
from server.llm import prompt_log, expire_prompt_log
from server.application import pacing
from server.application.comic_pipeline import ComicPipeline
from server.application.demo import seed_demo_notes
from server.application.intake import Intake
from server.generation import composition, registry, runtime
from server.story.narrative_engine import engine_for
from server.render.comic_compositor import comic_compositor

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("comack.main")
# Browsers and devices present their token in the URL, which uvicorn logs. Here rather than in
# the launcher, so a plain `uvicorn server.main:app` is covered too.
redact_logger("uvicorn.access", "uvicorn.error")

# Active /ws/events connections: the hub owns delivery, the set is its membership.
event_hub = EventHub()
event_subscribers: Set[WebSocket] = event_hub.subscribers


def broadcast_event(event_data: Dict[str, Any]):
    """Broadcast an event to all connected web UI and hardware clients."""
    event_hub.publish(event_data)


async def mine_sentences(scrambled: str) -> List[str]:
    """Scrambled text -> the rows to store, by the selected miner stage (MINER_BACKEND)."""
    miner = await asyncio.to_thread(lambda: runtime.stages().miner)  # may have to build it
    return await miner.mine(scrambled)


class _SelectedMiner:
    """Intake's miner: this module's `mine_sentences`, looked up per call."""

    async def mine(self, scrambled: str) -> List[str]:
        return await mine_sentences(scrambled)


def _scramble(text: str) -> str:
    """The privacy gate's scrambler: core behaviour, never a plugin."""
    return pos_scrambler.scramble_text(text, settings.POS_SCRAMBLE_RATE)


def _intake() -> Intake:
    return Intake(scramble=_scramble, miner=_SelectedMiner(), notes=db, events=broadcast_event)


async def mine_and_store(scrambled: str, timestamp: float, duration: float, device_id: str):
    """Scrambled transcript -> mined rows (for the LLM miner: content per sentence, then a
    second swap) -> the only thing stored. Rows carry the device whose pipeline heard the
    speech (spec V1 attribution)."""
    await _intake().ingest_scrambled(scrambled, timestamp, duration, device_id)


generation_lock = asyncio.Lock()  # one comic at a time: FLUX can't share the GPU, and issue numbers must not collide


async def run_comic_generation_cycle(device_id: str = DEFAULT_DEVICE_ID) -> Dict[str, Any]:
    """One comic for one device. The device's engine scopes the arc, the comic
    inherits its arc's device, and the queued issue waits in that device's own
    dispatcher slot. The lock stays house-global: FLUX can't share the GPU, and
    issue numbers are one sequence whatever the device."""
    async with generation_lock:
        comic = await _generation_cycle(device_id)
    _backoffs.pop(device_id, None)
    return comic


def _comic_pipeline() -> ComicPipeline:
    """The generation use case over today's collaborators (all swappable module globals)."""
    return ComicPipeline(
        notes=db, comics=db, state=db,
        script_for=engine_for,
        renderer=comic_compositor,
        publisher_for=lambda device_id: pipelines.for_device(device_id).dispatcher,
        events=broadcast_event,
        default_lines_wanted=settings.DEFAULT_LINES_WANTED,
    )


async def _generation_cycle(device_id: str) -> Dict[str, Any]:
    """Execute a comic generation cycle for one device: notes -> script -> page -> queued."""
    return await _comic_pipeline().generate(device_id)


def _lines_wanted(device_id: str) -> int:
    """How many room notes this device's next issue consumes."""
    return pacing.LinesWanted(db, settings.DEFAULT_LINES_WANTED).get(device_id)


_trigger_running: Dict[str, bool] = {}  # per device: one refresh per phrase burst


async def _trigger_cycle_and_dispatch(device_id: str = DEFAULT_DEVICE_ID):
    """Refresh this device's display now: reveal a held comic instantly, otherwise generate one and reveal it."""
    if _trigger_running.get(device_id):  # the phrase often lands in several segments; one refresh is enough
        return
    _trigger_running[device_id] = True
    try:
        async with generation_lock:  # a comic mid-generation is the one to reveal
            pass
        dispatcher = pipelines.for_device(device_id).dispatcher
        if dispatcher.force_dispatch():
            logger.info("⚡ Held comic revealed immediately.")
            return
        logger.info("⚡ Nothing held; generating a comic for immediate display...")
        await run_comic_generation_cycle(device_id)
        dispatcher.force_dispatch()
        logger.info("⚡ Immediate comic generation completed and dispatched to display!")
    except Exception as e:
        logger.error(f"Error executing immediate comic cycle: {e}")
    finally:
        _trigger_running[device_id] = False


def handle_secret_trigger(device_id: str, phrase: str):
    """A device's TriggerListener heard a phrase: refresh THAT device's display now."""
    logger.warning(f"🚨 [SECRET TRIGGER ACTIVATED on '{device_id}'] '{phrase.upper()}' detected in speech! "
                   f"Generating new frame immediately.")
    broadcast_event({
        "event": "SECRET_TRIGGER_ACTIVATED",
        "device_id": device_id,
        "phrase": phrase,
        "message": f"Secret phrase '{phrase}' recognized! Generating new comic frame immediately."
    })
    spawn(_trigger_cycle_and_dispatch(device_id), name=f"trigger-cycle:{device_id}")


# The pipeline registry's two side effects live here: sneaky releases broadcast
# to every event subscriber; a heard phrase refreshes the hearing device's display.
pipelines.on_dispatch = broadcast_event
pipelines.handle_trigger = handle_secret_trigger


def comic_due(since_last_s: float, have_lines: int, wanted_lines: int) -> bool:
    """Generate once the requested room notes are in, bounded by the min/max gap between comics."""
    return pacing.comic_due(since_last_s, have_lines, wanted_lines,
                            min_minutes=settings.COMIC_MIN_MINUTES, max_minutes=settings.COMIC_MAX_MINUTES)


async def periodic_comic_scheduler():
    """Checks every 30s whether each connected device's next comic is due (see comic_due)."""
    started = time.time()
    logger.info(f"Comic scheduler started: {settings.COMIC_MIN_MINUTES}-{settings.COMIC_MAX_MINUTES} min between comics.")
    while True:
        try:
            await asyncio.sleep(30)
            await scheduler_tick(started)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in periodic comic scheduler: {e}")


BACKOFF_FIRST_S, BACKOFF_MAX_S = 60, 3600  # doubled after each failure in a row
_backoff_clock = time.monotonic


class _Backoff(NamedTuple):
    """Scheduled cycles of one device that failed in a row, and when the next may run."""
    failures: int
    until: float
    conditions: Any


_backoffs: Dict[str, _Backoff] = {}


def _generation_conditions() -> Any:
    """What a retry could turn out differently for: the stages and the settings."""
    return runtime.current(), settings.model_dump()


def _backing_off(device_id: str) -> bool:
    backoff = _backoffs.get(device_id)
    if backoff is None:
        return False
    if backoff.conditions != _generation_conditions():  # something was changed: start afresh
        del _backoffs[device_id]
        return False
    return _backoff_clock() < backoff.until


def _back_off(device_id: str, conditions: Any) -> None:
    """A scheduled cycle that began under `conditions` failed, perhaps after paying for a script:
    wait before the next. What was changed while it ran (a render can retry for minutes) did not
    get its chance yet, so the next pass still counts that as a change."""
    previous = _backoffs.get(device_id)
    failures = previous.failures + 1 if previous else 1
    delay = min(BACKOFF_FIRST_S * 2 ** min(failures - 1, 10), BACKOFF_MAX_S)
    _backoffs[device_id] = _Backoff(failures, _backoff_clock() + delay, conditions)
    logger.warning(f"No comic for device '{device_id}' (failure {failures} in a row): the scheduler tries "
                   f"again in {delay / 60:g} min, or as soon as a setting changes.")


async def scheduler_tick(started: float) -> None:
    """One scheduler pass: every connected device's due-ness, in one loop.

    Due-ness is per device — that device's last comic, that device's
    unprocessed room lines, that device's lines_wanted pacing key — but
    generation still funnels through the house-global generation_lock: the GPU
    is shared and issue numbers are one sequence, so two devices due at the
    same moment serialize rather than race.

    A device whose cycle failed sits out a growing back-off; only this scheduler
    heeds it, a trigger or a manual generate does not.
    """
    for pipe in pipelines.active():
        device_id = pipe.device_id
        last = db.get_recent_comics(device_id=device_id, limit=1)
        since = time.time() - (last[0]["created_at"] if last else started)
        have = db.count_unprocessed_transcripts(device_id)
        if (not generation_lock.locked() and comic_due(since, have, _lines_wanted(device_id))
                and not _backing_off(device_id)):
            conditions = _generation_conditions()
            try:
                await run_comic_generation_cycle(device_id=device_id)
            except Exception:
                _back_off(device_id, conditions)
                raise


async def periodic_prompt_log_expiry():
    """Debug prompt log entries are gone within 30s of turning 15 minutes old."""
    while True:
        await asyncio.sleep(30)
        expire_prompt_log()


async def periodic_transcription():
    """Every PROCESS_INTERVAL_MINUTES: drain each device's batch, transcribe, scramble, mine and store."""
    while True:
        try:
            await asyncio.sleep(settings.PROCESS_INTERVAL_MINUTES * 60)
            for pipe in pipelines.all():
                try:
                    batch = pipe.transcriber.take()
                    if not batch:
                        continue
                    result = await asyncio.to_thread(pipe.transcriber.transcribe_batch, *batch)
                    del batch
                    if result:
                        await mine_and_store(*result, device_id=pipe.device_id)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    # One device's failed batch never starves another room's lines.
                    logger.error(f"Transcription failed for device '{pipe.device_id}': {e}")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in periodic transcription: {e}")


def stt_will_fabricate(stt: Any) -> bool:
    """Whether this speech-to-text stage makes speech up instead of transcribing it.
    Asks the stage when it can tell ahead of time, else reads what it has done so far."""
    probe = getattr(stt, "will_fabricate", None)
    if callable(probe):
        return bool(probe())
    return bool(getattr(stt, "fabricating", False))


# The latest probe's answer, and the stage it was asked of: /api/status reads this
# instead of probing (a probe may load the speech model).
_stt_probe: tuple[Any, bool] | None = None
_stt_checks = 0  # checks started: the last one started is the one whose answer is kept


def stt_fabricating(stt: Any) -> bool:
    """Cheap: the stage's own flag, or what the last probe of this same stage found."""
    if getattr(stt, "fabricating", False):
        return True
    return _stt_probe is not None and _stt_probe[0] is stt and _stt_probe[1]


async def _check_stt(stt: Any) -> None:
    """Say so, loudly, when canned phrases stand in for Whisper. The probe may load the
    Whisper model, so it runs in a worker thread."""
    global _stt_probe, _stt_checks
    _stt_checks += 1
    mine = _stt_checks
    fabricates = await asyncio.to_thread(stt_will_fabricate, stt)
    if mine != _stt_checks:  # the stages changed again meanwhile: that check answers
        return
    _stt_probe = (stt, fabricates)
    if fabricates:
        logger.warning(
            "Speech is NOT being transcribed: no Whisper model could be loaded, so the speech-to-text "
            "stage is substituting canned phrases for what was said, and comics will be drawn from those. "
            "Set STT_BACKEND=whisper to hear nothing rather than invent speech (and install the "
            "local-inference extra), or DEMO_MODE=true if canned input is what you want.")
    _announce_checked()


def _announce_checked() -> None:
    """Pages re-read /api/status on this: its `stages` and `stage_errors` are up to date now."""
    broadcast_event({"event": "STAGES_CHECKED"})


def _usable_stt() -> Any:
    """The speech-to-text stage, or None when it cannot be built. May build the stages."""
    try:
        return runtime.stages().stt
    except Exception:
        return None


def _report_stage_problems() -> None:
    """One error per stage that cannot run, naming the setting to change. Never raises:
    the server has to stay up for /api/config to repair it."""
    for stage, problem in runtime.problems().items():
        logger.error(
            "The %s stage cannot run: %s Change it in the dashboard's Settings (PATCH /api/config) "
            "or in the env file; everything else keeps working meanwhile.", stage, problem)


async def _check_stages() -> None:
    """After a hot stage change: report what cannot run and probe the new speech-to-text
    stage. Building the stages happens in a worker thread (a plugin factory may be slow)."""
    stt = await asyncio.to_thread(_usable_stt)
    await asyncio.to_thread(_report_stage_problems)
    if stt is not None:
        await _check_stt(stt)
    else:
        _announce_checked()


def _has_story_content(device_id: str) -> bool:
    """Notes waiting or a comic made: this device is not a fresh install."""
    return bool(db.count_unprocessed_transcripts(device_id) or db.get_recent_comics(limit=1, device_id=device_id))


async def _seed_demo_notes(device_id: str, pools_ready: asyncio.Future | None = None) -> None:
    """DEMO_MODE on a fresh install: the invented transcript goes in through the privacy gate.
    `pools_ready` is startup's build of the scrambler word pools: seeding scrambles, and a
    scramble beside that build would read the corpus a second time."""
    try:
        if pools_ready is not None:
            await pools_ready
        seeded = await seed_demo_notes(_intake(), device_id, has_content=lambda: _has_story_content(device_id))
    except Exception as e:
        logger.error(f"Could not seed the demo transcript: {e}")
        return
    if seeded:
        logger.info(f"DEMO_MODE: seeded {len(seeded)} room notes from the canned demo transcript.")


async def _first_comic(device_id: str = DEFAULT_DEVICE_ID, pools_ready: asyncio.Future | None = None) -> None:
    """Issue #1, generated and revealed at once; in DEMO_MODE, from the canned transcript."""
    if composition.demo_mode(settings):
        await _seed_demo_notes(device_id, pools_ready)
    await _trigger_cycle_and_dispatch(device_id)


def _announce_stages() -> None:
    """Build the selected stages and name them. A mistyped *_BACKEND is an error in the log,
    not a failed boot: the dashboard has to come up for it to be repaired there."""
    stages = runtime.stages()
    names = ", ".join(f"{stage}={name}" for stage, name in stages.names.items())
    mode = " (DEMO_MODE: no LLM, GPU or network needed)" if composition.demo_mode(settings) else ""
    logger.info(f"Generation stages: {names}{mode}")
    _report_stage_problems()
    stt = _usable_stt()
    if stt is not None:
        spawn(_check_stt(stt), name="stt-check")


def _recheck_stages_on_reset(loop: asyncio.AbstractEventLoop) -> Any:
    """From now on a runtime.reset() (a hot selector or DEMO_MODE change) re-runs the stage
    checks on `loop`, whichever thread reset. Returns the function that stops it."""
    def recheck() -> None:
        spawn(_check_stages(), name="stage-check")

    return runtime.on_reset(lambda: loop.call_soon_threadsafe(recheck))


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 0. Surface config drift before anything reads a setting
    warn_on_unknown_env()
    _announce_stages()
    stop_stage_rechecks = _recheck_stages_on_reset(asyncio.get_running_loop())

    # Open-by-default appliance: loud so strangers cloning for OSS don't miss it.
    if not settings.WEB_TOKEN and settings.HOST in ("0.0.0.0", "::"):
        logger.warning(
            "WEB_TOKEN is unset while binding %s — every HTTP/WS surface is open "
            "to the network. Set WEB_TOKEN (or bind 127.0.0.1) before exposing "
            "this host beyond a trusted LAN/tailnet. See SECURITY.md.",
            settings.HOST,
        )

    # Pipelines are created per device on first use. The default device's lane
    # exists from boot, so a tokenless deployment behaves exactly as before —
    # and any comic held in stealth when the server last stopped re-enters its
    # queue here (server/pipelines.py).
    pipelines.for_device(DEFAULT_DEVICE_ID)

    pools_ready = spawn(asyncio.to_thread(pools), name="scrambler-pools")  # build scrambler word pools off the event loop

    # Ensure at least one initial comic exists so the screen is never blank; in the background,
    # so the API serves while it renders. The default device until identity-aware delivery lands.
    if not db.get_current_displayed_comic(DEFAULT_DEVICE_ID) and not db.get_stealth_hold_comic(DEFAULT_DEVICE_ID):
        logger.info("No existing comic found. Generating initial comic Issue #001...")
        spawn(_first_comic(pools_ready=pools_ready), name="initial-comic")

    cycle_task = asyncio.create_task(periodic_comic_scheduler())
    transcribe_task = asyncio.create_task(periodic_transcription())
    expiry_task = asyncio.create_task(periodic_prompt_log_expiry())

    yield

    # Teardown
    stop_stage_rechecks()
    for pipe in pipelines.all():
        pipe.dispatcher.stop()
    transcribe_task.cancel()  # ponytail: up to one interval of unprocessed speech is dropped on restart
    expiry_task.cancel()
    if cycle_task:
        cycle_task.cancel()
    db.close()  # reopens on use, should anything still write


app = FastAPI(title="Comack", lifespan=lifespan)
app.include_router(config_router)
app.include_router(config_test_router)


@app.middleware("http")
async def bearer_auth_middleware(request: Request, call_next):
    """Optional WEB_TOKEN gate for browser-facing surfaces (server/auth.py owns the split:
    device audio, comic reads and static assets stay tokenless)."""
    if not authorized(request.url.path, request.headers.get("authorization"), request.query_params.get("token")):
        return JSONResponse(
            {"detail": "Unauthorized: this server requires the WEB_TOKEN bearer token."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await call_next(request)


# --- Static and Web UI ---
# "no-cache" means "ask before using your copy", not "do not store": every load revalidates
# by ETag (a 304 when nothing changed), so a browser can never run a stale module next to
# a fresh one, whether or not the pages' ?v= tags were bumped.
REVALIDATE = {"Cache-Control": "no-cache"}


class RevalidatedStaticFiles(StaticFiles):
    """Static files that are revalidated on every load (see REVALIDATE)."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response


app.mount("/static", RevalidatedStaticFiles(directory=str(STATIC_DIR)), name="static")

@app.get("/", response_class=HTMLResponse)
async def index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file, headers=REVALIDATE)
    return HTMLResponse("<h1>Comack is running</h1><p>Static UI not yet written.</p>")


@app.get("/reader", response_class=HTMLResponse)
async def reader():
    return FileResponse(STATIC_DIR / "reader.html", headers=REVALIDATE)


# --- WebSocket Endpoints ---

@app.websocket("/ws/audio")
async def ws_audio_stream(websocket: WebSocket):
    """
    Receives continuous 16kHz 16-bit mono PCM stream from a reTerminal (E1001/E1002) or simulator.

    Identity gate (spec D1/D2): the stream resolves before accept — a valid
    ?device_id=&device_token= pair binds it to that device, absent identity binds
    the auto 'default' device, and identity presented but wrong is closed with
    4401 (the same code /ws/events uses). Never a silent fallback: a mistyped
    token must not quietly route one room's audio into another room's story.
    """
    device_id_param = websocket.query_params.get("device_id")
    device_token_param = websocket.query_params.get("device_token")
    device = resolve_device(device_id_param, device_token_param)
    if device is None:
        await websocket.close(code=4401)
        return
    presented_identity = bool(device_id_param or device_token_param)
    await websocket.accept()
    # Identified connections wear the registry name (server-verified beats
    # client-supplied); tokenless connections keep the ?name=/role label.
    device_registry.connect(
        websocket,
        device["name"] if presented_identity else display_name(websocket.query_params.get("name"), AUDIO_STREAMER),
        ip=websocket.client.host,
        now=time.time(),
        device_id=device["id"],
    )
    # This device's audio lane: its own VAD, trigger window, transcript batch,
    # and dispatcher slot. One stream per device in practice; a second would
    # interleave into the same room's lane (and VAD), undefined by design.
    pipeline = pipelines.for_device(device["id"])
    pipeline.connected = True
    logger.info(f"reTerminal audio streamer connected: device '{device['id']}'.")
    last_seen_write = time.time()
    db.touch_device(device["id"])
    try:
        while True:
            data = await websocket.receive_bytes()
            now = time.time()
            device_registry.touch(websocket, now=now)
            if now - last_seen_write >= 60:  # throttled: chunks arrive continuously, the DB must not
                db.touch_device(device["id"])
                last_seen_write = now
            if data:
                is_speech, silence_duration = pipeline.vad.process_chunk(data)
                pipeline.trigger_listener.feed(data, is_speech)
    except WebSocketDisconnect:
        logger.info("reTerminal audio stream disconnected.")
    except Exception as e:
        logger.warning(f"Audio stream error: {e}")
    finally:
        pipeline.connected = False
        device_registry.disconnect(websocket)


@app.websocket("/ws/events")
async def ws_events(websocket: WebSocket):
    """
    Subscribes reTerminal and Web UI to status updates and sneaky refresh events.
    With WEB_TOKEN set, the browser event feed appends ?token= (WebSocket clients
    cannot send headers); the tokenless hardware uses /ws/audio instead.
    """
    if not authorized(websocket.url.path, websocket.headers.get("authorization"), websocket.query_params.get("token")):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    event_hub.subscribe(websocket)
    device_registry.connect(
        websocket,
        display_name(websocket.query_params.get("name"), EVENT_SUBSCRIBER),
        ip=websocket.client.host,
        now=time.time(),
    )
    try:
        # Send initial snapshot
        await websocket.send_text(json.dumps({
            "event": "INIT_SNAPSHOT",
            "sneaky_status": pipelines.for_device(DEFAULT_DEVICE_ID).dispatcher.get_status(),
            # House-global surfaces show the default device until per-device
            # delivery and UI land (spec: delivery, web UI).
            "current_comic": db.get_current_displayed_comic(DEFAULT_DEVICE_ID),
            "active_arc": db.get_active_arc(DEFAULT_DEVICE_ID)
        }))
        while True:
            # Handle client heartbeats or incoming commands
            msg = await websocket.receive_text()
            device_registry.touch(websocket, now=time.time())
            data = json.loads(msg)
            if data.get("cmd") == "PING":
                await websocket.send_text(json.dumps({
                    "event": "PONG",
                    "sneaky_status": pipelines.for_device(DEFAULT_DEVICE_ID).dispatcher.get_status()
                }))
    except WebSocketDisconnect:
        pass
    except Exception as e:  # a bad frame or a dead socket ends this subscription, nothing else
        logger.debug(f"Event stream closed: {e}")
    finally:
        # The snapshot send is inside the try so a failed first push still
        # reaps both the hub subscription and the registry entry.
        event_hub.unsubscribe(websocket)
        device_registry.disconnect(websocket)


# --- REST Endpoints ---

def _panel_art(comic: Dict[str, Any]) -> List[int]:
    """The 1-based panels of this issue whose raw model art was kept, i.e. the N for which
    /api/comics/{issue}/panelN.png answers 200 (a procedural panel has none)."""
    stem = f"issue_{comic['issue_number']:04d}_panel"
    return [n for n in range(1, (comic.get("panel_count") or 0) + 1)
            if (COMICS_DIR / f"{stem}{n}.png").exists()]


def _with_panel_art(comic: Dict[str, Any] | None) -> Dict[str, Any] | None:
    """The comic row plus `panel_art`, so a view need not probe for 404s. None stays None."""
    return None if comic is None else {**comic, "panel_art": _panel_art(comic)}


@lru_cache(maxsize=1)
def hostname() -> str:
    """This machine's name; it does not change while the server runs."""
    return socket.gethostname()


STAGE_BUILD_GRACE_S = 1.0  # built-in stages take milliseconds; a slow plugin is not waited for


async def _stages_now() -> Any:
    """The stages for a handler that reports on them, without holding the event loop: starts
    their build if need be and gives it a moment. A stage still being built then has a name
    but no error yet; STAGES_CHECKED tells the page to ask again."""
    stages = runtime.current()
    if isinstance(stages, composition.IsolatedStages):
        stages.build_in_background()
        deadline = time.monotonic() + STAGE_BUILD_GRACE_S
        while not stages.settled and time.monotonic() < deadline:
            await asyncio.sleep(0.005)
    return stages


def _stage_status(stages: Any) -> Dict[str, Any]:
    """The plugin each stage is running, and whether speech is being made up."""
    # Asking a broken or unfinished stage for itself would build it here.
    stt = stages.peek("stt") if isinstance(stages, composition.IsolatedStages) else stages.stt
    return {**stages.names, "stt_fabricating": stt is not None and stt_fabricating(stt)}


def _audio_status() -> Dict[str, float]:
    """Speech discarded by MAX_BUFFERED_SPEECH_SECONDS, over every device's lane: what is
    missing from the batch now waiting, and the running total since the server started."""
    lanes = [pipe.transcriber for pipe in pipelines.all()]
    return {
        "dropped_seconds": sum(lane.dropped_seconds for lane in lanes),
        "dropped_seconds_total": sum(lane.dropped_seconds_total for lane in lanes),
    }


@app.get("/api/plugins")
async def get_plugins():
    """Per generation stage: the setting that selects its plugin, that setting's value,
    the plugin it resolves to, and every plugin installed for it. `stage_errors` names each
    stage that cannot run (a plugin that is not installed, or one that failed to start)."""
    return {
        "demo_mode": composition.demo_mode(settings),
        "stage_errors": composition.problems(await _stages_now()),
        "stages": {
            stage: {
                "setting": setting,
                "selected": composition.selected(stage, settings),
                "resolved": composition.resolve_name(stage, settings),
                "available": registry.available(stage),
            }
            for stage, setting in composition.SELECTORS.items()
        },
    }


@app.get("/api/status")
async def get_system_status():
    # Default device until per-device delivery and UI land (spec: delivery, web UI).
    arc = db.get_active_arc(DEFAULT_DEVICE_ID)
    current = _with_panel_art(db.get_current_displayed_comic(DEFAULT_DEVICE_ID))
    sneaky = pipelines.for_device(DEFAULT_DEVICE_ID).dispatcher.get_status()
    stages = await _stages_now()

    return {
        "status": "online",
        "timestamp": time.time(),
        "identity": {
            "hostname": hostname(),
            "port": settings.PORT,
            "display": f"{settings.DISPLAY_WIDTH}×{settings.DISPLAY_HEIGHT} e-paper",
        },
        "active_arc": arc,
        "current_comic": current,
        "sneaky": sneaky,
        "settings": {
            "silence_threshold_seconds": settings.SNEAKY_SILENCE_SECONDS,
            "lines_wanted": _lines_wanted(DEFAULT_DEVICE_ID),
            "lines_collected": db.count_unprocessed_transcripts(DEFAULT_DEVICE_ID),
            "pos_scramble_rate": settings.POS_SCRAMBLE_RATE
        },
        "stages": _stage_status(stages),
        "stage_errors": composition.problems(stages),
        "audio": _audio_status(),
    }


@app.get("/api/devices")
async def get_devices():
    """The device registry (server/devices.py) plus live visibility.

    `devices` lists every registered device — id, name, created_at,
    last_seen_at, its live `connections` (the audio stream attributed to
    it), and its story state (`active_arc`, `current_comic`: the issue its
    display is showing). `unregistered_connections` holds live sockets that present no device
    identity — dashboard event subscribers. The first check when a device
    seems unreachable (docs/troubleshooting.md). Gated by WEB_TOKEN like every
    other /api route: unlike the device-critical paths this one is
    browser-facing, so it is never tokenless when a token is set."""
    connections = device_registry.snapshot()
    devices = []
    for row in db.get_devices():
        device = public_device(row)
        device["connections"] = [c for c in connections if c["device_id"] == row["id"]]
        # This device's story state for the dashboard's per-device cards: its
        # own active arc and the issue its display is showing (spec V8 — the
        # UI groups by device, never by house).
        device["active_arc"] = db.get_active_arc(row["id"])
        device["current_comic"] = _with_panel_art(db.get_current_displayed_comic(row["id"]))
        devices.append(device)
    return {
        "devices": devices,
        "unregistered_connections": [c for c in connections if c["device_id"] is None],
    }


class DeviceCreate(BaseModel):
    """Body of a device-registration request. The token is generated here and
    returned exactly once — only its hash is stored (server/devices.py)."""

    name: str


class DeviceRename(BaseModel):
    """Body of a rename: the user-visible label only — ids are immutable (they
    travel in device credentials and are attributed to stored rows)."""

    name: str


def _validated_device_name(raw_name: str) -> str:
    name = raw_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Device name must not be blank.")
    if len(name) > MAX_NAME_LENGTH:
        raise HTTPException(status_code=400, detail=f"Device name must be at most {MAX_NAME_LENGTH} characters.")
    return name


@app.post("/api/devices")
async def create_device(body: DeviceCreate):
    """Register a device: server-issued id derived from the name, a per-device
    token shown once in this response (the hash is stored, never the token)."""
    name = _validated_device_name(body.name)
    device_id = unique_device_id(name)
    token = generate_device_token()
    db.create_device(device_id, name, hash_device_token(token))
    logger.info(f"Device registered: '{name}' (id: {device_id}).")
    return {"id": device_id, "name": name, "token": token}


@app.patch("/api/devices/{device_id}")
async def rename_device(device_id: str, body: DeviceRename):
    """Rename a registered device. Returns the public row, token never."""
    name = _validated_device_name(body.name)
    if not db.rename_device(device_id, name):
        raise HTTPException(status_code=404, detail=f"Unknown device: {device_id}")
    return public_device(db.get_device(device_id))


@app.post("/api/trigger")
async def trigger_secret_phrase(request: Request, payload: dict = None):
    """Manually invoke secret trigger (e.g. 'alpha protocol') to generate a new frame
    immediately. Identity-aware (spec D2): the refresh is attributed to the asking
    device; identity presented but wrong is a 401, never a fallback to default."""
    device = requesting_device(request)
    phrase = (payload or {}).get("phrase", "alpha protocol")
    logger.warning(f"🚨 Manual trigger invoked on '{device['id']}': '{phrase}'")
    broadcast_event({
        "event": "SECRET_TRIGGER_ACTIVATED",
        "device_id": device["id"],
        "phrase": phrase,
        "message": f"Secret trigger '{phrase}' activated. Generating immediate comic frame!"
    })
    spawn(_trigger_cycle_and_dispatch(device["id"]), name=f"trigger-cycle:{device['id']}")
    return {"status": "ok", "message": f"Trigger '{phrase}' activated. Frame generation started."}


class ButtonPress(BaseModel):
    """Body of a device button-press report. The empty default (a missing field)
    fails the whitelist below with the same 400 as an unknown button."""

    button: str = ""


@app.post("/api/device/buttons")
async def device_buttons(body: ButtonPress):
    """A device press reports itself here (fire-and-forget) so the dashboard can
    show it. Tokenless like the other device-critical paths (server/auth.py):
    the firmware has no token capability. Single device today, so the report
    carries no device identity."""
    if body.button not in {"forward", "back", "trigger"}:
        raise HTTPException(status_code=400, detail="unknown button")
    logger.info(f"Device button press: {body.button}")
    broadcast_event({"event": "BUTTON_PRESSED", "button": body.button})
    return {"ok": True}


def requesting_device(request: Request):
    """The asking device for an HTTP request (spec D2): a valid
    ?device_id=&device_token= pair binds that device, absent identity binds the auto
    'default' device (browsers, legacy firmware), and identity presented but wrong is
    a 401 — the HTTP twin of the WebSocket 4401 gate. Never a silent fallback: a
    mistyped token must not route one room's display to another room's comic."""
    device = resolve_device(request.query_params.get("device_id"),
                            request.query_params.get("device_token"))
    if device is None:
        raise HTTPException(status_code=401, detail="Unknown device_id or invalid device_token")
    return device


@app.get("/api/comics/current")
async def get_current_comic(request: Request):
    device = requesting_device(request)
    comic = db.get_current_displayed_comic(device["id"])
    if not comic:
        raise HTTPException(status_code=404, detail="No displayed comic yet")
    return _with_panel_art(comic)


def _displayed_issue(device_id: str) -> int:
    comic = db.get_current_displayed_comic(device_id)
    if not comic:
        raise HTTPException(status_code=404, detail="No displayed comic yet")
    return comic["issue_number"]


@app.get("/api/comics/current.png")
async def get_current_comic_png(request: Request):
    return await get_issue_png(_displayed_issue(requesting_device(request)["id"]))


@app.get("/api/comics/current.bin")
async def get_current_comic_bin(request: Request):
    return await get_issue_bin(_displayed_issue(requesting_device(request)["id"]))


@app.get("/api/comics/history")
async def get_comic_history(limit: int = 20):
    return [_with_panel_art(comic) for comic in db.get_recent_comics(limit=limit)]


@app.get("/api/arcs")
async def get_arcs():
    return [{**arc, "comics": [_with_panel_art(comic) for comic in arc["comics"]]} for arc in db.get_arcs()]


@app.get("/api/comics/{issue_number}/png")
async def get_issue_png(issue_number: int):
    path = COMICS_DIR / f"issue_{issue_number:04d}.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Issue #{issue_number} PNG not found")
    return FileResponse(path, media_type="image/png")


@app.get("/api/comics/{issue_number}/{original}.png")
async def get_issue_original(issue_number: int, original: str):
    """The saved originals: the color page before halftoning, and each panel's raw model art."""
    path = COMICS_DIR / f"issue_{issue_number:04d}_{original}.png"
    if not re.fullmatch(r"color|panel\d", original) or not path.exists():
        raise HTTPException(status_code=404, detail=f"Issue #{issue_number} has no {original} image")
    return FileResponse(path, media_type="image/png")


@app.get("/api/comics/{issue_number}/bin")
async def get_issue_bin(issue_number: int):
    path = COMICS_DIR / f"issue_{issue_number:04d}.bin"
    try:
        data = await asyncio.to_thread(_read_bin, path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Issue #{issue_number} BIN not found")
    return Response(content=data, media_type="application/octet-stream")


COLOR_BIN_PART_BYTES = 48_000  # one quarter of the 192,000-byte Spectra 6 image


def _read_bin(path: Path, offset: int = 0, size: int = -1) -> bytes:
    """`size` bytes of `path` from `offset` (all of it by default). Blocking:
    handlers call it through asyncio.to_thread so audio keeps flowing."""
    with open(path, "rb") as f:
        f.seek(offset)
        return f.read(size)


async def _color_bin_path(issue_number: int) -> Path:
    """Spectra 6 image path (192,000 bytes); built on first request when missing."""
    path = COMICS_DIR / f"issue_{issue_number:04d}_color.bin"
    if not await asyncio.to_thread(path.exists):
        try:
            path = await asyncio.to_thread(comic_compositor.write_color_bin, issue_number)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Issue #{issue_number} not found")
    return path


@app.get("/api/comics/{issue_number}/color.bin")
async def get_issue_color_bin(issue_number: int):
    """Full Spectra 6 image for the E1002 (4 bits per pixel, 192,000 bytes)."""
    path = await _color_bin_path(issue_number)
    data = await asyncio.to_thread(_read_bin, path)
    return Response(content=data, media_type="application/octet-stream")


@app.get("/api/comics/{issue_number}/color.bin/{part}")
async def get_issue_color_bin_part(issue_number: int, part: int):
    """One 48,000-byte quarter of the Spectra 6 image (`part` 0..3).

    The E1002 pulls colour in four GETs: a single 192 KB transfer often stalls
    on MicroLink/WireGuard and the device falls back to black-and-white.
    """
    if part < 0 or part > 3:
        raise HTTPException(status_code=404, detail=f"color.bin part {part} out of range")
    path = await _color_bin_path(issue_number)
    data = await asyncio.to_thread(_read_bin, path, part * COLOR_BIN_PART_BYTES, COLOR_BIN_PART_BYTES)
    return Response(content=data, media_type="application/octet-stream")


@app.get("/api/transcripts/recent")
async def get_recent_transcripts():
    return db.get_unprocessed_transcripts()


@app.get("/api/prompts")
async def get_prompts():
    """LLM and image prompts from the last 15 minutes with their outputs, newest first (memory only)."""
    expire_prompt_log()
    return list(reversed(prompt_log))


@app.post("/api/comics/generate")
async def trigger_generate():
    """Manually trigger comic generation right now."""
    comic = await run_comic_generation_cycle()
    return {"status": "generated", "comic": comic}


@app.post("/api/comics/{issue_number}/regenerate")
async def regenerate_issue(issue_number: int, reuse_panels: bool = True):
    """Re-render an issue from its saved script.

    When saved `panelN.png` originals exist (default), rebuilds the page from
    those without calling FLUX — keeps aspect-ratio fixes cheap. Pass
    `reuse_panels=false` to generate fresh panel art.
    A displayed issue is redrawn on the device only when it next fetches that issue.
    """
    comic = db.get_comic(issue_number)
    if not comic:
        raise HTTPException(status_code=404, detail=f"Issue #{issue_number} not found")
    script = {**json.loads(comic["script_json"]), "issue_number": issue_number,
              "series_issue": comic["series_issue"]}
    panel_count = len(script.get("panels") or [])
    arts = (
        comic_compositor.load_saved_panel_arts(issue_number, panel_count)
        if reuse_panels and panel_count
        else None
    )

    async def rerender():
        async with generation_lock:
            try:
                await asyncio.to_thread(
                    comic_compositor.compose_comic, script, panel_arts=arts)
                how = "reused panel originals" if arts else "new panel art"
                logger.info(f"Issue #{issue_number} regenerated ({how}).")
            except Exception as e:
                logger.error(f"Regenerating issue #{issue_number} failed: {e}")

    spawn(rerender(), name=f"regenerate:{issue_number}")
    return {
        "status": "regenerating",
        "issue_number": issue_number,
        "reuse_panels": arts is not None,
    }


@app.post("/api/comics/force_reveal")
async def trigger_force_reveal():
    """Bypass silence countdown and reveal pending comic immediately."""
    comic = pipelines.for_device(DEFAULT_DEVICE_ID).dispatcher.force_dispatch()
    if not comic:
        return {"status": "none_pending", "message": "No comic was waiting in stealth queue."}
    return {"status": "dispatched", "comic": comic}


@app.post("/api/test/simulate_speech")
async def simulate_speech_dialogue(payload: Dict[str, Any]):
    """Inject a test phrase into the pipeline for validation."""
    text = payload.get("text", "The quick brown fox jumps over the lazy dog.")
    duration = float(payload.get("duration", 2.5))
    
    pipelines.for_device(DEFAULT_DEVICE_ID).vad.reset_silence()

    # Same gate as real speech: scramble, then mine; only mined rows are stored
    await _intake().ingest_text(text, time.time(), duration, DEFAULT_DEVICE_ID)
    return {"status": "simulated"}
