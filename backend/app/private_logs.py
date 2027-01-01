"""Nothing private in the logs: every line passes through here on its way out.

We never log phone numbers, keys or codes on purpose. This is the second lock, for what we did not write ourselves, such
as the error of a library that quotes the data it failed on.
"""

import logging
import re
from collections import deque
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path

LINE = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MEGABYTE = 1024 * 1024
MAX_LINES = 50_000  # that one search reads

# A mobile number of the city, such as 01XXX-110234 or 01712-345678: with or without +88, spaces and dashes, and in
# Bangla digits too, which \d includes.
PHONE = re.compile(r"(?<!\d)(?:\+?[8৮]{2}[- ]?)?[0০][1১](?:[- ]?[\dXx]){9}(?![\dXx])")


def hide(text: str, secrets: Iterable[str] = ()) -> str:
    for secret in secrets:
        text = text.replace(secret, "[secret]")
    return PHONE.sub("[phone]", text)


class PrivateFormatter(logging.Formatter):
    """Writes a line as another formatter does, with its traceback, and then hides what is private."""

    def __init__(self, inner: logging.Formatter, secrets: frozenset[str]) -> None:
        super().__init__()
        self.inner = inner
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return hide(self.inner.format(record), self.secrets)


def set_up_logs(log_file: str, secrets: Iterable[str]) -> None:
    """Logs to the console and to a file, which the admin can search. Also covers the loggers of the web server."""
    logging.basicConfig(level=logging.INFO, format=LINE)
    root = logging.getLogger()
    if log_file and not any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        to_file = RotatingFileHandler(log_file, maxBytes=5 * MEGABYTE, backupCount=3, encoding="utf-8", delay=True)
        to_file.setFormatter(logging.Formatter(LINE))
        root.addHandler(to_file)
        for name in ("uvicorn", "uvicorn.access"):  # these do not pass their lines on to the root
            if not logging.getLogger(name).propagate:
                logging.getLogger(name).addHandler(to_file)
    hidden = frozenset(secret for secret in secrets if len(secret) >= 6)
    loggers = [root, *(item for item in logging.Logger.manager.loggerDict.values() if isinstance(item, logging.Logger))]
    for handler in {handler for logger in loggers for handler in logger.handlers}:
        inner = handler.formatter or logging.Formatter()
        if isinstance(inner, PrivateFormatter):
            inner = inner.inner
        handler.setFormatter(PrivateFormatter(inner, hidden))


def read_log(log_file: str) -> list[str]:
    """The newest lines, oldest first, also from before the last restarts."""
    lines: deque[str] = deque(maxlen=MAX_LINES)
    for path in (*(f"{log_file}.{number}" for number in (3, 2, 1)), log_file) if log_file else ():
        if Path(path).exists():
            with open(path, encoding="utf-8", errors="replace") as file:
                lines.extend(line.rstrip("\n") for line in file)
    return list(lines)


def matching(lines: list[str], text: str) -> list[str]:
    """Spaces and dashes do not matter, because people write one phone number in many ways."""
    wanted = _plain(text)
    return [line for line in lines if wanted in _plain(line)]


def _plain(text: str) -> str:
    return re.sub(r"[\s-]", "", text).lower()
