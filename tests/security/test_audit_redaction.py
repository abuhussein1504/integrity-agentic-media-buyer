"""Audit logging and log filters redact secrets and PII before emission (T-06)."""

from __future__ import annotations

import copy
import json
import logging
import sys
import types
from unittest.mock import patch

import pytest

from app.security.audit import (
    AUDIT_LOGGER_NAME,
    RedactingFilter,
    attach_redacting_filter,
    log_audit_event,
)
from app.security.redaction import REDACTED


class _MemoryHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def _make_logger(name: str) -> tuple[logging.Logger, _MemoryHandler]:
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.filters.clear()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    handler = _MemoryHandler()
    logger.addHandler(handler)
    return logger, handler


class TestRedactingFilter:
    @pytest.mark.parametrize(
        ("template", "args", "forbidden"),
        [
            ("OpenAI key=%s", ("sk-proj-fake00001111222233334444",), "sk-proj-fake00001111222233334444"),
            ("Google key=%s", ("AIzaFake000011112222333344445555",), "AIzaFake000011112222333344445555"),
            ("GitHub tok=%s", ("ghp_Fake000011112222333344445555",), "ghp_Fake000011112222333344445555"),
            ("Authorization: Bearer fake.bearer.tok999", (), "fake.bearer.tok999"),
            ("User email %s", ("alice@example.com",), "alice@example.com"),
            ("Callback %s", ("+1 (555) 123-4567",), "555) 123-4567"),
        ],
    )
    def test_masks_secrets_and_pii_in_log_messages_and_args(
        self, template: str, args: tuple[object, ...], forbidden: str
    ) -> None:
        logger, handler = _make_logger("test.redacting.messages")
        logger.addFilter(RedactingFilter())

        logger.info(template, *args)

        assert len(handler.records) == 1
        rendered = handler.records[0].getMessage()
        assert forbidden not in rendered
        assert REDACTED in rendered

    def test_masks_multiline_private_key_block(self) -> None:
        logger, handler = _make_logger("test.redacting.privkey")
        logger.addFilter(RedactingFilter())

        fake_key = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "FAKEKEYBODY1111222233334444\n"
            "-----END OPENSSH PRIVATE KEY-----"
        )
        logger.error("deploy error\n%s\nretrying", fake_key)

        rendered = handler.records[0].getMessage()
        assert "FAKEKEYBODY1111222233334444" not in rendered
        assert rendered == f"deploy error\n{REDACTED}\nretrying"

    def test_masks_extra_fields_while_preserving_benign_metadata(self) -> None:
        logger, handler = _make_logger("test.redacting.extras")
        logger.addFilter(RedactingFilter())

        logger.info(
            "audit step",
            extra={
                "client_id": "client_42",
                "action": "tool.read_webpage",
                "outcome": "ok",
                "prompt_tokens": 120,
                "api_key": "fake_extra_key_123",
                "note": "contact bob@example.com or 555-123-4567",
            },
        )

        record = handler.records[0]
        extras = record.__dict__
        assert extras["client_id"] == "client_42"
        assert extras["action"] == "tool.read_webpage"
        assert extras["outcome"] == "ok"
        assert extras["prompt_tokens"] == 120
        assert extras["api_key"] == REDACTED
        note = extras["note"]
        assert isinstance(note, str)
        assert "bob@example.com" not in note
        assert "555-123-4567" not in note
        assert REDACTED in note

    def test_malformed_format_args_are_redacted_without_crashing(self) -> None:
        logger, handler = _make_logger("test.redacting.badfmt")
        handler.addFilter(RedactingFilter())

        record = logging.LogRecord(
            name="test.redacting.badfmt",
            level=logging.WARNING,
            pathname=__file__,
            lineno=1,
            msg="bad %s format",
            args=("alice@example.com", "sk-proj-fake00001111222233334444"),
            exc_info=None,
        )
        handler.handle(record)

        assert handler.records[0].args is not None
        assert "alice@example.com" not in str(handler.records[0].args)
        assert "sk-proj-fake00001111222233334444" not in str(handler.records[0].args)

    def test_attach_redacting_filter_is_idempotent(self) -> None:
        logger, handler = _make_logger("test.redacting.idempotent")
        attach_redacting_filter(logger)
        attach_redacting_filter(logger)

        assert sum(isinstance(f, RedactingFilter) for f in logger.filters) == 1
        assert sum(isinstance(f, RedactingFilter) for f in handler.filters) == 1

    def test_masks_non_string_dict_message_without_args(self) -> None:
        logger, handler = _make_logger("test.redacting.dictmsg")
        logger.addFilter(RedactingFilter())

        logger.info({"api_key": "fake_key_123", "email": "alice@example.com", "ok": True})

        assert len(handler.records) == 1
        assert handler.records[0].msg == {
            "api_key": REDACTED,
            "email": REDACTED,
            "ok": True,
        }


class TestLogAuditEvent:
    def test_emits_redacted_json_without_mutating_caller_metadata(self) -> None:
        logger, handler = _make_logger(AUDIT_LOGGER_NAME)
        metadata = {
            "prompt_tokens": 250,
            "plan_version": 3,
            "api_key": "fake_secret_api_key",
            "headers": {"Authorization": "Bearer fake_tok_987"},
            "contact": "alice@example.com",
            "wp_app_password": "Ab12 Cd34 Ef56 Gh78 Ij90 Kl12",
        }
        snapshot = copy.deepcopy(metadata)

        event = log_audit_event(
            actor="user:123 (alice@example.com)",
            action="plan.approve",
            resource="https://admin:s3cr3t@example.com/wp-json/wp/v2/posts",
            client_id="client_99",
            outcome="approved",
            metadata=metadata,
            logger=logger,
        )

        # Caller dict must remain untouched.
        assert metadata == snapshot

        # Returned event preserves benign fields and redacts secrets/PII.
        assert event["client_id"] == "client_99"
        assert event["action"] == "plan.approve"
        assert event["outcome"] == "approved"
        assert event["metadata"]["prompt_tokens"] == 250
        assert event["metadata"]["plan_version"] == 3
        assert event["metadata"]["api_key"] == REDACTED
        assert event["metadata"]["headers"]["Authorization"] == REDACTED
        assert event["metadata"]["contact"] == REDACTED
        assert event["metadata"]["wp_app_password"] == REDACTED
        assert "alice@example.com" not in event["actor"]
        assert "admin:s3cr3t" not in event["resource"]

        # Emitted log payload is valid JSON matching the redacted event.
        assert len(handler.records) == 1
        emitted = json.loads(handler.records[0].getMessage())
        assert emitted == event

    def test_handles_missing_metadata(self) -> None:
        logger, handler = _make_logger("test.audit.empty")
        event = log_audit_event(actor="system", action="health.check", logger=logger)
        assert event["metadata"] == {}
        assert event["client_id"] is None
        assert event["outcome"] == "ok"
        assert len(handler.records) == 1


def test_logging_setup_attaches_redacting_filter() -> None:
    fake_config = types.ModuleType("app.config")
    fake_config.get_settings = lambda: types.SimpleNamespace(log_level="INFO")  # type: ignore[attr-defined]

    with patch.dict(sys.modules, {"app.config": fake_config}):
        import importlib

        import app.logging_setup as logging_setup

        importlib.reload(logging_setup)
        root = logging.getLogger()
        original_filters = list(root.filters)
        try:
            root.filters.clear()
            logging_setup.setup_logging()
            assert any(isinstance(f, RedactingFilter) for f in root.filters)
        finally:
            root.filters[:] = original_filters
