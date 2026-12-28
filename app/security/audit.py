"""Structured audit logging with automatic secret and PII redaction (T-06)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from app.security.redaction import redact_data, redact_text

AUDIT_LOGGER_NAME = "integrity.audit"

_STANDARD_LOG_RECORD_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "message",
        "module",
        "msecs",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class RedactingFilter(logging.Filter):
    """Mask secrets and PII in log messages, args, and extra attributes before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            try:
                formatted = record.getMessage()
            except (TypeError, ValueError):
                record.msg = redact_data(record.msg)
                record.args = redact_data(record.args)
            else:
                record.msg = redact_text(formatted)
                record.args = None
        elif isinstance(record.msg, str):
            record.msg = redact_text(record.msg)
        elif record.msg is not None:
            record.msg = redact_data(record.msg)

        for key in list(record.__dict__.keys()):
            if key in _STANDARD_LOG_RECORD_ATTRS:
                continue
            redacted = redact_data({key: record.__dict__[key]})
            record.__dict__[key] = redacted[key]

        return True


def attach_redacting_filter(logger: logging.Logger | None = None) -> RedactingFilter:
    """Attach a :class:`RedactingFilter` to *logger* and its handlers (idempotent)."""
    target = logger if logger is not None else logging.getLogger()
    redactor = RedactingFilter()

    if not any(isinstance(f, RedactingFilter) for f in target.filters):
        target.addFilter(redactor)
    for handler in target.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(redactor)
    return redactor


def log_audit_event(
    actor: str,
    action: str,
    *,
    resource: str | None = None,
    client_id: str | None = None,
    outcome: str = "ok",
    metadata: Mapping[str, Any] | None = None,
    logger: logging.Logger | None = None,
    level: int = logging.INFO,
) -> dict[str, Any]:
    """Emit a structured, redacted audit event without mutating caller inputs."""
    event: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "actor": redact_text(actor),
        "action": action,
        "resource": redact_text(resource) if resource is not None else None,
        "client_id": client_id,
        "outcome": outcome,
        "metadata": redact_data(metadata) if metadata is not None else {},
    }
    target = logger if logger is not None else logging.getLogger(AUDIT_LOGGER_NAME)
    target.log(level, json.dumps(event, default=str, sort_keys=True))
    return event
