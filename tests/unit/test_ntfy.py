"""Unit tests for ntfy.py pure helpers."""

from __future__ import annotations

from iwatch_buddy.ntfy import (
    build_notification_headers,
    parse_response_body,
    topic_url,
)


# --- topic_url ------------------------------------------------------------

def test_topic_url_basic():
    assert topic_url("https://ntfy.sh", "mytopic") == "https://ntfy.sh/mytopic"


def test_topic_url_strips_trailing_slash():
    assert topic_url("https://ntfy.sh/", "mytopic") == "https://ntfy.sh/mytopic"


def test_topic_url_escapes_weird_chars():
    # The topic shouldn't usually contain these, but if it does we must escape.
    assert topic_url("https://ntfy.sh", "my topic/path") == "https://ntfy.sh/my%20topic%2Fpath"


# --- build_notification_headers ------------------------------------------

def test_build_notification_headers_basic():
    body, headers = build_notification_headers(
        response_url="https://ntfy.sh/resp",
        prompt_id="abc123",
        tool="Bash",
        hint="rm -rf /tmp/foo",
    )
    assert body == "Bash: rm -rf /tmp/foo"
    assert headers["Title"] == "Claude permission request"
    assert headers["Priority"] == "high"
    # Both buttons present, pointed at the response topic, with id embedded.
    actions = headers["Actions"]
    assert "approve:abc123" in actions
    assert "deny:abc123" in actions
    assert "https://ntfy.sh/resp" in actions
    # Two actions separated by "; "
    assert actions.count("http,") == 2


def test_build_notification_headers_no_hint():
    body, _ = build_notification_headers(
        response_url="https://ntfy.sh/resp",
        prompt_id="abc",
        tool="Write",
        hint="",
    )
    assert body == "Write"


def test_build_notification_headers_long_hint_is_trimmed():
    long_hint = "x" * 500
    body, _ = build_notification_headers(
        response_url="https://ntfy.sh/resp",
        prompt_id="abc",
        tool="Bash",
        hint=long_hint,
    )
    assert len(body) <= 300
    assert body.endswith("...")


# --- parse_response_body --------------------------------------------------

def test_parse_response_body_approve():
    assert parse_response_body("approve:abc123") == ("approve", "abc123")


def test_parse_response_body_deny():
    assert parse_response_body("deny:xyz") == ("deny", "xyz")


def test_parse_response_body_unknown_verb():
    assert parse_response_body("maybe:abc") is None


def test_parse_response_body_no_colon():
    assert parse_response_body("approve") is None


def test_parse_response_body_empty_id():
    assert parse_response_body("approve:") is None


def test_parse_response_body_not_str():
    assert parse_response_body(None) is None  # type: ignore[arg-type]
    assert parse_response_body(123) is None  # type: ignore[arg-type]


def test_parse_response_body_id_with_colons():
    # A paranoid id containing a colon should round-trip fine (we partition).
    assert parse_response_body("approve:abc:123") == ("approve", "abc:123")
