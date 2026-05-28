from __future__ import annotations

import json
from datetime import date
from email.message import EmailMessage

import pytest

from local_mail.core.config import ConfigStore
from local_mail.core.errors import CliError
from local_mail.core.state import LastResultStore
from local_mail.utils.attachment_store import enforce_size_limit, sanitize_filename
from local_mail.utils.draft_store import DraftStore
from local_mail.utils.imap_backend import ImapBackend, _decode_imap_utf7, _format_since, _headers_to_row
from local_mail.utils.markdown_body import markdown_to_html
from local_mail.utils.mime_parser import parse_message


def sample_config() -> dict:
    return {
        "default_account": "work",
        "limits": {
            "max_attachment_download_mb": 100,
            "max_single_send_attachment_mb": 25,
            "max_total_send_attachment_mb": 50,
        },
        "accounts": {
            "work": {
                "display_name": "Work Mail",
                "email": "user@example.com",
                "imap": {
                    "host": "imap.example.com",
                    "port": 993,
                    "ssl": True,
                    "username": "user@example.com",
                    "password": "secret",
                },
                "smtp": {
                    "host": "smtp.example.com",
                    "port": 465,
                    "ssl": True,
                    "starttls": False,
                    "username": "user@example.com",
                    "password": "secret",
                },
                "folders": {
                    "inbox": "INBOX",
                    "sent": "Sent",
                    "trash": "Trash",
                    "archive": "Archive",
                },
                "send": {"save_to_sent": True, "sent_save_failure": "warn"},
            }
        },
    }


def make_message() -> bytes:
    message = EmailMessage()
    message["From"] = "Wang <wang@example.com>"
    message["To"] = "user@example.com"
    message["Subject"] = "Quote confirmation"
    message["Message-ID"] = "<msg-1@example.com>"
    message.set_content("Hello AI plain body")
    message.add_alternative("<html><body><p>Hello <b>AI</b></p><a href='https://example.com'>link</a></body></html>", subtype="html")
    message.add_attachment(b"attachment-bytes", maintype="application", subtype="pdf", filename="../quote.pdf")
    return message.as_bytes()


def test_config_round_trips_and_hides_passwords(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MAIL_HOME", str(tmp_path))
    store = ConfigStore()

    store.save(sample_config())

    loaded = store.load()
    assert loaded["accounts"]["work"]["imap"]["password"] == "secret"

    redacted = store.redacted(loaded)
    assert redacted["accounts"]["work"]["imap"]["password"] == "******"
    assert redacted["accounts"]["work"]["smtp"]["password"] == "******"
    assert json.loads(store.config_path.read_text(encoding="utf-8"))["default_account"] == "work"


def test_last_result_store_maps_user_indexes_to_internal_refs(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MAIL_HOME", str(tmp_path))
    store = LastResultStore()

    store.save("work", [{"folder": "INBOX", "uid": 456, "uidvalidity": 123, "subject": "Quote"}])

    item = store.get(1)
    assert item["account"] == "work"
    assert item["folder"] == "INBOX"
    assert item["uid"] == 456
    assert item["index"] == 1


def test_mime_parser_returns_markdown_and_attachment_metadata():
    parsed = parse_message(make_message())

    assert parsed.subject == "Quote confirmation"
    assert parsed.body_markdown
    assert "Hello AI" in parsed.body_markdown
    assert parsed.attachments[0]["filename"] == "quote.pdf"
    assert parsed.attachments[0]["content_type"] == "application/pdf"
    assert parsed.attachments[0]["size"] == len(b"attachment-bytes")


def test_markdown_to_html_renders_common_email_markdown():
    html = markdown_to_html(
        "# Quote\n\n"
        "**Bold** and [link](https://example.com)\n\n"
        "- one\n"
        "- two\n\n"
        "| A | B |\n"
        "| - | - |\n"
        "| 1 | 2 |\n"
    )

    assert "<h1>Quote</h1>" in html
    assert "<strong>Bold</strong>" in html
    assert '<a href="https://example.com">link</a>' in html
    assert "<li>one</li>" in html
    assert "<table>" in html


def test_attachment_filename_sanitization_and_size_limit():
    assert sanitize_filename("../quote.pdf") == "quote.pdf"
    assert sanitize_filename("..\\secret.xlsx") == "secret.xlsx"

    with pytest.raises(CliError) as exc:
        enforce_size_limit(26 * 1024 * 1024, 25, "send")
    assert exc.value.code == "attachment_too_large"


def test_draft_store_marks_sent_and_blocks_duplicate_send(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MAIL_HOME", str(tmp_path))
    store = DraftStore()

    draft_id = store.create(
        {
            "account": "work",
            "to": ["a@example.com"],
            "subject": "Quote",
            "body": "Hello",
            "format": "text",
            "attachments": [],
        }
    )
    assert store.load(draft_id)["status"] == "draft"

    store.ensure_sendable(draft_id)
    store.mark_sent(draft_id)

    with pytest.raises(CliError) as exc:
        store.ensure_sendable(draft_id)
    assert exc.value.code == "draft_already_sent"


def test_imap_search_headers_decode_mime_words_and_flags():
    header_blob = (
        b"From: =?gb18030?B?wcnE/tXxsv3Wx8TctefG+C3N9bXP?= <sender@example.com>\r\n"
        b"Subject: =?gb18030?B?u9i4tKO6Y3M=?=\r\n"
        b"Date: Thu, 28 May 2026 11:17:25 +0800\r\n"
        b"\r\n"
    )

    row = _headers_to_row("INBOX", 20, header_blob, b"FLAGS ()")

    assert row["subject"] == "\u56de\u590d\uff1acs"
    assert row["from"].startswith("\u8fbd\u5b81\u632f\u660c\u667a\u80fd\u7535\u6c14-\u738b\u8fea")
    assert row["unread"] is True


def test_imap_search_converts_today_to_imap_since_date():
    class FakeConn:
        def __init__(self):
            self.search_args = None

        def select(self, folder):
            assert folder == "INBOX"

        def uid(self, command, *args):
            if command == "SEARCH":
                self.search_args = args
                return "OK", [b""]
            raise AssertionError(f"unexpected command: {command}")

    conn = FakeConn()
    backend = ImapBackend({"imap": {"host": "imap.example.com", "username": "user", "password": "secret"}})
    backend._conn = conn

    backend.search(since="today")

    assert _format_since("today", today=date(2026, 5, 29)) == "29-May-2026"
    assert conn.search_args == (None, "SINCE", _format_since("today"))


def test_imap_modified_utf7_folder_names_decode_for_detection():
    assert _decode_imap_utf7("&XfJT0ZABkK5O9g-") == "\u5df2\u53d1\u9001\u90ae\u4ef6"
    assert _decode_imap_utf7("&XfJSIJZkkK5O9g-") == "\u5df2\u5220\u9664\u90ae\u4ef6"
    assert _decode_imap_utf7("&g0l6P3ux-") == "\u8349\u7a3f\u7bb1"
