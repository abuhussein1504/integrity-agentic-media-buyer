"""Secrets and personal data are hidden in logs and structured records."""

from __future__ import annotations

import copy

import pytest

from app.security.redaction import REDACTED, redact_data, redact_text


class TestRedactTextSecrets:
    @pytest.mark.parametrize(
        ("label", "secret"),
        [
            ("openai", "sk-proj-fake00001111222233334444"),
            ("groq", "gsk_fake000011112222333344445555"),
            ("google", "AIzaFake000011112222333344445555"),
            ("github_classic", "ghp_Fake000011112222333344445555"),
            ("github_pat", "github_pat_Fake000011112222333344445555"),
            ("slack", "xoxb-00001111-22223333-fakeToken"),
            ("aws", "AKIAIOSFODNN7EXAMPLE"),
            ("telegram", "123456789:AAFakeTelegramBotToken_000011112222333"),
            (
                "jwt",
                "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJmYWtlLXVzZXIifQ.fakeSig0123456789",
            ),
            ("wp_app_password", "Ab12 Cd34 Ef56 Gh78 Ij90 Kl12"),
        ],
    )
    def test_known_secret_formats_are_redacted(self, label: str, secret: str) -> None:
        raw = f"debug {label}={secret} done"
        out = redact_text(raw)
        assert secret not in out
        assert REDACTED in out

    @pytest.mark.parametrize(
        ("raw", "forbidden"),
        [
            ("Authorization: Bearer fake.bearer.token123", "fake.bearer.token123"),
            ("Authorization: Basic ZmFrZTpwYXNz", "ZmFrZTpwYXNz"),
            ("Proxy-Authorization: Bearer proxy_secret_9999", "proxy_secret_9999"),
            ("Header was Bearer standalone_token_abc123", "standalone_token_abc123"),
            ("api_key=fake_key_12345", "fake_key_12345"),
            ('password: "fake_password_123"', "fake_password_123"),
            ("client_secret='fake_client_secret'", "fake_client_secret"),
            ("token=fake_invite_tok_777", "fake_invite_tok_777"),
            (
                'wp_app_password="abcd efgh ijkl mnop qrst uvwx"',
                "abcd efgh ijkl mnop qrst uvwx",
            ),
        ],
    )
    def test_headers_and_kv_secrets_are_redacted(self, raw: str, forbidden: str) -> None:
        out = redact_text(raw)
        assert forbidden not in out
        assert REDACTED in out

    @pytest.mark.parametrize(
        "key_header",
        [
            "RSA PRIVATE KEY",
            "OPENSSH PRIVATE KEY",
            "EC PRIVATE KEY",
            "PRIVATE KEY",
        ],
    )
    def test_private_key_blocks_are_redacted_preserving_surrounding_text(
        self, key_header: str
    ) -> None:
        fake_key = (
            f"-----BEGIN {key_header}-----\n"
            "FAKEKEYLINE100001111222233334444\n"
            "FAKEKEYLINE255556666777788889999\n"
            f"-----END {key_header}-----"
        )
        raw = f"before key\n{fake_key}\nafter key"
        out = redact_text(raw)
        assert out == f"before key\n{REDACTED}\nafter key"
        assert "FAKEKEYLINE1" not in out
        assert "BEGIN" not in out
        assert "END" not in out

    def test_multiple_private_key_blocks_preserve_middle_text(self) -> None:
        raw = (
            "start\n"
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "FAKEBLOCKONE\n"
            "-----END RSA PRIVATE KEY-----\n"
            "middle benign line\n"
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "FAKEBLOCKTWO\n"
            "-----END OPENSSH PRIVATE KEY-----\n"
            "end"
        )
        out = redact_text(raw)
        assert out == f"start\n{REDACTED}\nmiddle benign line\n{REDACTED}\nend"


class TestRedactTextPiiAndUrls:
    def test_credentialed_urls_are_redacted(self) -> None:
        out = redact_text("Connect to https://admin:s3cr3t@example.com/wp-json/wp/v2/posts")
        assert "admin:s3cr3t" not in out
        assert "s3cr3t" not in out
        assert out == f"Connect to https://{REDACTED}@example.com/wp-json/wp/v2/posts"

    @pytest.mark.parametrize(
        "email",
        [
            "alice@example.com",
            "first.last+tag@client-domain.org",
        ],
    )
    def test_emails_are_redacted(self, email: str) -> None:
        out = redact_text(f"Contact {email} for approval")
        assert email not in out
        assert REDACTED in out

    @pytest.mark.parametrize(
        "phone",
        [
            "+1 (555) 123-4567",
            "555-123-4567",
            "+44 20 7946 0958",
            "555.123.4567",
        ],
    )
    def test_phone_numbers_are_redacted(self, phone: str) -> None:
        out = redact_text(f"Call {phone} today")
        assert phone not in out
        assert REDACTED in out


class TestBenignTextUnchanged:
    @pytest.mark.parametrize(
        "text",
        [
            "",
            "Stage Approve bound to plan_version=3 and before_hash=abc123def",
            "Audit date: 2026-12-27, schema version 1.2.3",
            "See https://example.com/docs/aeo-guide?page=2 for details",
            "that book from john will work",
            "LLM usage: prompt_tokens=120, completion_tokens=45, max_tokens=500",
        ],
    )
    def test_benign_text_is_not_corrupted(self, text: str) -> None:
        assert redact_text(text) == text


class TestRedactDataNestedAndNonMutation:
    def test_nested_dicts_and_lists_are_redacted(self) -> None:
        payload = {
            "stage": "Approve",
            "plan_version": 2,
            "prompt_tokens": 120,
            "max_tokens": 500,
            "token_count": 620,
            "headers": {
                "Authorization": "Bearer fake_header_token_123",
                "X-API-Key": "fake_header_key_456",
                "Accept": "application/json",
            },
            "config": {
                "api_key": "fake_nested_key",
                "wp_app_password": "abcd efgh ijkl mnop qrst uvwx",
                "client_secret": "fake_secret",
                "invite_token": "fake_invite",
            },
            "contacts": [
                {"name": "Alex", "note": "Email alex@example.com or call 555-123-4567"},
                ("https://user:pass@example.com/api", 42, True, None),
            ],
            "tags": {"seo", "geo"},
        }
        snapshot = copy.deepcopy(payload)

        cleaned = redact_data(payload)

        # Original input must not be mutated.
        assert payload == snapshot

        # Benign metadata and token counters remain intact.
        assert cleaned["stage"] == "Approve"
        assert cleaned["plan_version"] == 2
        assert cleaned["prompt_tokens"] == 120
        assert cleaned["max_tokens"] == 500
        assert cleaned["token_count"] == 620
        assert cleaned["headers"]["Accept"] == "application/json"
        assert cleaned["tags"] == {"seo", "geo"}

        # Sensitive keys are redacted.
        assert cleaned["headers"]["Authorization"] == REDACTED
        assert cleaned["headers"]["X-API-Key"] == REDACTED
        assert cleaned["config"]["api_key"] == REDACTED
        assert cleaned["config"]["wp_app_password"] == REDACTED
        assert cleaned["config"]["client_secret"] == REDACTED
        assert cleaned["config"]["invite_token"] == REDACTED

        # Nested strings in lists/tuples are redacted.
        assert "alex@example.com" not in cleaned["contacts"][0]["note"]
        assert "555-123-4567" not in cleaned["contacts"][0]["note"]
        assert cleaned["contacts"][0]["name"] == "Alex"
        assert cleaned["contacts"][1] == (f"https://{REDACTED}@example.com/api", 42, True, None)

    def test_circular_reference_does_not_recurse_infinitely(self) -> None:
        node: dict[str, object] = {"name": "root", "api_key": "fake"}
        node["self"] = node

        cleaned = redact_data(node)
        assert cleaned["name"] == "root"
        assert cleaned["api_key"] == REDACTED
        assert cleaned["self"] == REDACTED

    def test_empty_key_and_frozenset_and_edge_patterns(self) -> None:
        import re

        from app.security.redaction import _replace_phone

        # Line 133: empty/whitespace dict key is treated as non-sensitive.
        # Line 213: frozenset elements are redacted into a new frozenset.
        cleaned = redact_data({"   ": "keep", "tags": frozenset({"alice@example.com", "seo"})})
        assert cleaned["   "] == "keep"
        assert cleaned["tags"] == frozenset({REDACTED, "seo"})

        # Line 152: Authorization header without an explicit auth scheme.
        assert redact_text("Authorization: raw_custom_token_123") == f"Authorization: {REDACTED}"

        # Line 162: phone-shaped string with fewer than 9 digits (no leading +) is kept.
        assert redact_text("Code 12-345-678 ready") == "Code 12-345-678 ready"

        # Line 158: ISO date guard in _replace_phone returns the date unchanged.
        date_match = re.match(r"2026-12-27", "2026-12-27")
        assert date_match is not None
        assert _replace_phone(date_match) == "2026-12-27"
