"""
The LLM client (any OpenAI-compatible /v1 endpoint, at LLM_URL) and the in-memory log of
every model call that the dashboard's debug view shows.
"""
import json
import time
import logging
from collections import deque
from typing import Dict, Any, Optional
import httpx
from server.config import settings
from server.redaction import mask_url_credentials, redact_logger

logger = logging.getLogger("comack.llm")
redact_logger("httpx")  # it logs the full URL of every request

# Recent model prompts and outputs for the dashboard's debug view. The miner's prompts hold
# the first-pass scrambled transcript, which may not be stored: this lives in memory only.
prompt_log: deque = deque(maxlen=60)
PROMPT_LOG_TTL_S = 15 * 60


def expire_prompt_log():
    """Forget calls made more than PROMPT_LOG_TTL_S ago (entries are in call order)."""
    cutoff = time.time() - PROMPT_LOG_TTL_S
    while prompt_log and prompt_log[0]["at"] < cutoff:
        prompt_log.popleft()


def log_call(model: str, system: str, prompt: str) -> Dict[str, Any]:
    """Log a model call; the caller fills in the entry's "output" when it has one."""
    entry = {"at": time.time(), "model": model, "system": system, "prompt": prompt, "output": None}
    prompt_log.append(entry)
    return entry


def api_url(base_url: str, path: str) -> str:
    """Join an OpenAI-compatible base URL with an API path. A base already
    ending in /v1 is used as-is (http://host:8080/v1), otherwise /v1 is
    inserted (http://host:8080 -> http://host:8080/v1/chat/completions)."""
    base = base_url.rstrip('/')
    return f"{base}/{path}" if base.endswith("/v1") else f"{base}/v1/{path}"


def unsendable_position(api_key: str) -> int | None:
    """1-based position of the first character an HTTP header cannot carry
    (anything but printable ASCII), or None when the key can be sent."""
    return next((at for at, char in enumerate(api_key, 1) if not " " <= char <= "~"), None)


class UnsendableKey(ValueError):
    """An API key no HTTP header can carry. Says where the problem is, never what the key is."""

    def __init__(self, position: int):
        self.position = position
        super().__init__(f"the API key cannot be sent: character {position} is not plain printable ASCII "
                         "(often a stray symbol or line break from copy-paste)")


def bearer_headers(api_key: str) -> Dict[str, str]:
    """The Authorization header for `api_key`, trimmed (a key pasted with a trailing space or
    line break is otherwise refused as an illegal header value); none for an empty key.
    Raises UnsendableKey for a key the transport would refuse: its error quotes the header,
    and callers up the stack log and store the errors they catch."""
    key = api_key.strip()
    if not key:
        return {}
    position = unsendable_position(key)
    if position is not None:
        raise UnsendableKey(position)
    return {"Authorization": f"Bearer {key}"}


def redacted(text: str, secret: str) -> str:
    """`text` with `secret` blanked out, both as written and as repr() escapes it, and with
    URL passwords masked: a transport error can quote the header it refused or the URL it
    asked for, and that must not reach a log."""
    text = mask_url_credentials(text)
    secret = secret.strip()
    if not secret:
        return text
    for form in sorted({secret, repr(secret)[1:-1]}, key=len, reverse=True):
        text = text.replace(form, "***")
    return text


def auth_headers(api_key: str | None = None, *, base_url: str = "") -> Dict[str, str]:
    """Bearer header for OpenAI-compatible providers (OpenRouter, OpenAI, …).
    `None` uses `LLM_API_KEY`; an explicit empty string means no header
    (local llama.cpp / Ollama, or a probe that cleared the key).
    OpenRouter also gets the optional attribution headers it documents."""
    headers = bearer_headers(settings.LLM_API_KEY if api_key is None else api_key)
    base = (base_url or settings.LLM_URL).lower()
    if "openrouter.ai" in base:
        headers.setdefault("HTTP-Referer", "https://github.com/locriani/comack")
        headers.setdefault("X-OpenRouter-Title", "Comack")
    return headers


def _same_origin(a: str, b: str) -> bool:
    """Whether two URLs name the same server: scheme, host and port (read as httpx reads them)."""
    try:
        one, other = httpx.URL(a.strip()), httpx.URL(b.strip())
    except httpx.InvalidURL:
        return False
    return bool(one.host) and (one.scheme, one.host, one.port) == (other.scheme, other.host, other.port)


async def miner_complete_json(system_prompt: str, user_prompt: str) -> Optional[Dict[str, Any]]:
    """Privacy miner passes: MINER_LLM_* with empty fields falling back via complete_json.
    LLM_API_KEY belongs to the story endpoint, so another server gets MINER_LLM_API_KEY."""
    url = settings.MINER_LLM_URL
    other_server = bool(url) and not _same_origin(url, settings.LLM_URL)
    key = {"api_key": settings.MINER_LLM_API_KEY} if other_server else {}
    return await complete_json(system_prompt, user_prompt, url, model=settings.MINER_LLM_MODEL, **key)


async def complete_json(system_prompt: str, user_prompt: str, base_url: str = "",
                        model: str = "", api_key: str | None = None) -> Optional[Dict[str, Any]]:
    """One chat completion asking for JSON (default: the main model). None when the call fails
    or the reply isn't JSON; callers treat that as "no output", never as a reason to fall back.

    `model` overrides LLM_MODEL when set (the miner uses MINER_LLM_MODEL this way).
    `api_key` is as for auth_headers: None is LLM_API_KEY, empty sends no header.
    """
    base = (base_url or settings.LLM_URL).rstrip('/')
    url = api_url(base, "chat/completions")
    shown_url = mask_url_credentials(url)
    key = settings.LLM_API_KEY if api_key is None else api_key
    payload = {
        "model": (model or settings.LLM_MODEL) or "default",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": 0.85,
        "response_format": {"type": "json_object"}
    }
    entry = log_call(shown_url, system_prompt, user_prompt)
    if not base:
        entry["output"] = "error: LLM_URL is not set"
        logger.warning("LLM_URL is not set; skipping the LLM call")
        return None
    try:
        # Reasoning model with thinking on: generation can take minutes.
        async with httpx.AsyncClient(timeout=600.0) as client:
            logger.info(f"Sending prompt to the LLM at {shown_url}")
            resp = await client.post(url, json=payload, headers=auth_headers(key, base_url=base))
        if resp.status_code != 200:
            entry["output"] = f"HTTP {resp.status_code}: {resp.text}"
            logger.warning(f"LLM returned status {resp.status_code}: {resp.text[:200]}")
            return None
        content = entry["output"] = resp.json()["choices"][0]["message"]["content"]
        # Extract JSON block if wrapped in markdown
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        elif "```" in content:
            content = content.split("```")[1].split("```")[0].strip()
        return json.loads(content)
    except Exception as e:
        # The error of a key that cannot be sent quotes the header: blank it in both places.
        entry["output"] = entry["output"] or redacted(f"error: {e!r}", key)
        logger.warning("Failed to query the LLM at %s: %s", shown_url, redacted(str(e), key))
        return None
