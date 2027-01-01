"""Keeping secrets that ride in URLs out of logs: `?token=` values and the password of a
`user:pass@host` URL. Used by the configuration API, the model clients and the log filter."""
import logging
import re
from typing import Any

MASKED = "********"

# Both start at a literal, so a long hostile request path is scanned in linear time.
_URL_PASSWORD = re.compile(r"(://[^\s/?#:@]*):[^/?#\n]*@")
_TOKEN_VALUE = re.compile(r"(token=)[^&\s]+", re.IGNORECASE)  # token=, device_token=


def mask_url_credentials(text: str) -> str:
    """`text` (a URL, or a message quoting some) with the password of each user:pass@host hidden."""
    return _URL_PASSWORD.sub(rf"\1:{MASKED}@", text)


def redact_url_secrets(text: str) -> str:
    return mask_url_credentials(_TOKEN_VALUE.sub(r"\1***", text))


def _redacted_arg(arg: Any) -> Any:
    """The argument itself unless its text holds a secret: %d and the like need the original."""
    if arg is None or isinstance(arg, (int, float)):
        return arg
    text = str(arg)
    clean = redact_url_secrets(text)
    return arg if clean == text else clean


class UrlSecretFilter(logging.Filter):
    """Redacts a record in place, keeping the shape of its arguments (uvicorn's access
    formatter unpacks them). Never drops a record and never raises."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_url_secrets(record.msg)
            if isinstance(record.args, dict):
                record.args = {key: _redacted_arg(arg) for key, arg in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(_redacted_arg(arg) for arg in record.args)
            if record.exc_info and not record.exc_text:
                record.exc_text = redact_url_secrets(logging.Formatter().formatException(record.exc_info))
        except Exception:
            pass  # an argument that cannot be turned into text: the handler reports that itself
        return True


_filter = UrlSecretFilter()


def redact_logger(*names: str) -> None:
    """Filter these loggers from now on. Safe to repeat, and uvicorn's own logging setup
    leaves it in place (it replaces handlers, not filters)."""
    for name in names:
        logging.getLogger(name).addFilter(_filter)
