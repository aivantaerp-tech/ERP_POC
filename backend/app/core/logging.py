"""Logging with request id; request id stored in a contextvar."""
from __future__ import annotations

import contextvars
import logging
import sys

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if any(getattr(h, "_erp", False) for h in root.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h._erp = True  # type: ignore[attr-defined]
    h.addFilter(_RequestIdFilter())
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"))
    root.addHandler(h)
    root.setLevel(level)
