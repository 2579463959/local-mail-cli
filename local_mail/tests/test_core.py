from __future__ import annotations

import imaplib
import json
import re
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

import pytest

from local_mail.cli import _build_email, _html_from_text
from local_mail.core.config import ConfigStore
from local_mail.core.errors import CliError
from local_mail.core.state import LastResultStore
from local_mail.utils.attachment_store import enforce_size_limit, sanitize_filename
from local_mail.utils.draft_store import DraftStore
from local_mail.utils.imap_backend import ImapBackend, _decode_imap_utf7, _headers_to_row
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


def make_header_blob(subject: str, from_: str = "Wang <wang@example.com>") -> bytes:
    message = EmailMessage()
    message["From"] = from_
    message["Subject"] = subject
    message["Date"] = "Fri, 29 May 2026 02:25:57 +0800"
    return message.as_bytes().split(b"\n\n", 1)[0] + b"\r\n\r\n"


def test_config_round_trips_and_hides_passwords(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
    store = ConfigStore()

    store.save(sample_config())

    loaded = store.load()
    assert loaded["accounts"]["work"]["imap"]["password"] == "secret"

    redacted = store.redacted(loaded)
    assert redacted["accounts"]["work"]["imap"]["password"] == "******"
    assert redacted["accounts"]["work"]["smtp"]["password"] == "******"
    assert json.loads(store.config_path.read_text(encoding="utf-8"))["default_account"] == "work"


def test_last_result_store_maps_user_indexes_to_internal_refs(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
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
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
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
        b"From: =?gb18030?B?wcnE/tXxsv3Wx8TctefG+C3N9bXP?= <2579463959@qq.com>\r\n"
        b"Subject: =?gb18030?B?u9i4tKO6Y3M=?=\r\n"
        b"Date: Thu, 28 May 2026 11:17:25 +0800\r\n"
        b"\r\n"
    )

    row = _headers_to_row("INBOX", 20, header_blob, b"FLAGS ()")

    assert row["subject"] == "\u56de\u590d\uff1acs"
    assert row["from"].startswith("\u8fbd\u5b81\u632f\u660c\u667a\u80fd\u7535\u6c14-\u738b\u8fea")
    assert row["unread"] is True


def test_search_header_rows_report_unknown_attachment_count():
    row = _headers_to_row("INBOX", 20, make_header_blob("Quote"), b"FLAGS ()")

    assert row["attachments_count"] is None


def test_imap_seen_flag_parsing_is_case_insensitive():
    row = _headers_to_row("INBOX", 20, make_header_blob("Quote"), b"FLAGS (\\SEEN)")

    assert row["unread"] is False


def test_imap_flag_mutations_select_folder_before_store(monkeypatch):
    calls = []

    class FakeConnection:
        selected_folder = None

        def login(self, username, password):
            calls.append(("login", username, password))

        def select(self, folder):
            calls.append(("select", folder))
            self.selected_folder = folder
            return "OK", []

        def uid(self, command, uid, flag, value):
            calls.append(("uid", command, uid, flag, value))
            if self.selected_folder is None:
                raise AssertionError("STORE called before selecting folder")
            return "OK", []

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.set_seen("INBOX", 456, True)

    assert calls == [
        ("login", "user@example.com", "secret"),
        ("select", "INBOX"),
        ("uid", "STORE", "456", "+FLAGS", r"(\Seen)"),
    ]


def test_imap_search_reads_flags_from_standalone_fetch_rows(monkeypatch):
    header_blob = (
        b"From: Wang <wang@example.com>\r\n"
        b"Subject: HTML email rendering support test\r\n"
        b"Date: Fri, 29 May 2026 02:25:57 +0800\r\n"
        b"\r\n"
    )

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"456"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 456 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {111}", header_blob),
                    b" FLAGS (\\Seen))",
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", limit=1)

    assert rows[0]["unread"] is False


def test_imap_search_reads_seen_flag_from_fetch_tuple_metadata(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"456"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 456 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("Read message")),
                    b")",
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", limit=1)

    assert rows[0]["unread"] is False


def test_imap_search_reads_flagged_state_from_flags(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"456"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 456 FLAGS (\\Flagged) BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("Flagged message")),
                    b")",
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", limit=1)

    assert rows[0]["flagged"] is True


def test_imap_batched_search_preserves_seen_flags(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 2 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("CYPHT-DEEP read")),
                    (b"2 (UID 1 FLAGS () BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("CYPHT-DEEP unread")),
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    account = sample_config()["accounts"]["work"]
    account["email"] = "2579463959@qq.com"
    account["imap"]["host"] = "imap.qq.com"
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(account)

    rows = backend.search("INBOX", subject="CYPHT-DEEP", limit=5)

    assert [(row["subject"], row["unread"]) for row in rows] == [
        ("CYPHT-DEEP read", False),
        ("CYPHT-DEEP unread", True),
    ]


def test_imap_batched_search_reads_seen_flag_from_standalone_fetch_rows(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 2 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("CYPHT-DEEP read")),
                    b" FLAGS (\\Seen))",
                    (b"2 (UID 1 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("CYPHT-DEEP unread")),
                    b" FLAGS ())",
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    account = sample_config()["accounts"]["work"]
    account["email"] = "2579463959@qq.com"
    account["imap"]["host"] = "imap.qq.com"
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(account)

    rows = backend.search("INBOX", subject="CYPHT-DEEP", limit=5)

    assert [(row["subject"], row["unread"]) for row in rows] == [
        ("CYPHT-DEEP read", False),
        ("CYPHT-DEEP unread", True),
    ]


def test_imap_search_populates_attachment_count_from_bodystructure(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"456"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 456 FLAGS () BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("With attachment")),
                    (
                        b' BODYSTRUCTURE (("TEXT" "PLAIN" NIL NIL NIL "7BIT" 12 1)'
                        b'("APPLICATION" "PDF" ("NAME" "quote.pdf") NIL NIL "BASE64" 16 NIL'
                        b' ("ATTACHMENT" ("FILENAME" "quote.pdf")) NIL) "MIXED"))'
                    ),
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", limit=1)

    assert rows[0]["attachments_count"] == 1


def test_imap_search_keeps_bodystructure_literal_chunks_with_header_row(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"456"]
            if command == "FETCH":
                return "OK", [
                    (b"1 (UID 456 BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("Literal filename attachment")),
                    (
                        b' FLAGS () BODYSTRUCTURE (("TEXT" "PLAIN" NIL NIL NIL "7BIT" 12 1 NIL NIL NIL)'
                        b'("APPLICATION" "OCTET-STREAM" ("CHARSET" "utf-8") NIL NIL "BASE64" 16 NIL'
                        b' ("attachment" ("filename*" {24}',
                        b"utf-8''quote%20file.txt",
                    ),
                    b")) NIL) \"MIXED\" NIL NIL NIL))",
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", limit=1)

    assert rows[0]["subject"] == "Literal filename attachment"
    assert rows[0]["attachments_count"] == 1


def test_bodystructure_attachment_count_does_not_match_attachment_in_filename():
    metadata = (
        b'BODYSTRUCTURE (("TEXT" "PLAIN" NIL NIL NIL "7BIT" 12 1 NIL NIL NIL)'
        b'("APPLICATION" "PDF" ("NAME" "attachment-report.pdf") NIL NIL "BASE64" 16 NIL'
        b' ("ATTACHMENT" ("FILENAME" "attachment-report.pdf")) NIL) "MIXED")'
    )

    row = _headers_to_row("INBOX", 456, make_header_blob("Attachment word in filename"), metadata)

    assert row["attachments_count"] == 1


def test_imap_move_quotes_mailbox_names_with_spaces(monkeypatch):
    calls = []

    class FakeConnection:
        def login(self, username, password):
            calls.append(("login", username, password))

        def select(self, folder):
            calls.append(("select", folder))
            return "OK", []

        def uid(self, command, uid, *args):
            calls.append(("uid", command, uid, *args))
            if command == "MOVE":
                return "NO", []
            if command in {"COPY", "STORE"}:
                return "OK", []
            raise AssertionError(f"Unexpected IMAP command: {command}")

        def expunge(self):
            calls.append(("expunge",))

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.move("INBOX", 456, "Deleted Messages")

    assert ("uid", "MOVE", "456", '"Deleted Messages"') in calls
    assert ("uid", "COPY", "456", '"Deleted Messages"') in calls


def test_imap_select_quotes_mailbox_names_with_spaces(monkeypatch):
    selected = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            selected.append(folder)
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b""]
            if command == "FETCH":
                return "OK", [(b"1 (RFC822 {5}", b"hello")]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.search("Sent Messages")
    backend.fetch_raw("Deleted Messages", 456)
    backend.message_id_exists("Sent Messages", "<msg-1@example.com>")

    assert selected == ['"Sent Messages"', '"Deleted Messages"', '"Sent Messages"']


def test_imap_select_quotes_encoded_unicode_mailbox_names(monkeypatch):
    selected = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            selected.append(folder)
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b""]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.search("\u5df2\u5220\u9664\u90ae\u4ef6")

    assert selected == ['"&XfJSIJZkkK5O9g-"']


def test_imap_select_quotes_detected_modified_utf7_mailbox_names(monkeypatch):
    selected = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            selected.append(folder)
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b""]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.search("&XfJSIJZkkK5O9g-")

    assert selected == ['"&XfJSIJZkkK5O9g-"']


def test_imap_move_wraps_protocol_errors(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, uid, *args):
            raise imaplib.IMAP4.error("mailbox does not exist")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    with pytest.raises(CliError) as exc:
        backend.move("INBOX", 456, "Deleted Messages")

    assert exc.value.code == "imap_move_failed"
    assert "Deleted Messages" in exc.value.message


def test_imap_permanent_delete_marks_deleted_and_uid_expunges(monkeypatch):
    calls = []

    class FakeConnection:
        def login(self, username, password):
            calls.append(("login", username, password))

        def select(self, folder):
            calls.append(("select", folder))
            return "OK", []

        def uid(self, command, uid, *args):
            calls.append(("uid", command, uid, *args))
            return "OK", []

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.delete_permanent("INBOX", 456)

    assert calls == [
        ("login", "user@example.com", "secret"),
        ("select", "INBOX"),
        ("uid", "STORE", "456", "+FLAGS", r"(\Deleted)"),
        ("uid", "EXPUNGE", "456"),
    ]


def test_imap_search_wraps_timeout_errors(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            raise TimeoutError("timed out")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    with pytest.raises(CliError) as exc:
        backend.search("INBOX")

    assert exc.value.code == "imap_timeout"


def test_imap_search_filters_subject_client_side(monkeypatch):
    headers = {
        "1": make_header_blob("Wanted quote"),
        "2": make_header_blob("Unrelated newsletter"),
    }

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2"]
            if command == "FETCH":
                uid = args[0]
                return "OK", [(b"1 (FLAGS ())", headers[uid])]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", subject="Wanted", limit=20)

    assert [row["uid"] for row in rows] == [1]


def test_imap_search_uses_client_side_subject_filter_for_qq(monkeypatch):
    search_args = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                search_args.extend(args)
                assert "SUBJECT" not in args
                return "OK", [b"1"]
            if command == "FETCH":
                return "OK", [(b"1 (FLAGS ())", make_header_blob("CYPHT-DEEP-20260529-093521 MD"))]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    account = sample_config()["accounts"]["work"]
    account["email"] = "2579463959@qq.com"
    account["imap"]["host"] = "imap.qq.com"
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(account)

    rows = backend.search("INBOX", subject="CYPHT-DEEP-20260529-093521 MD", limit=5)

    assert rows[0]["subject"] == "CYPHT-DEEP-20260529-093521 MD"
    assert "SUBJECT" not in search_args


def test_imap_search_batches_qq_client_side_subject_fetches(monkeypatch):
    fetch_args = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2"]
            if command == "FETCH":
                fetch_args.append(args[0])
                if args[0] != "2,1":
                    raise TimeoutError("per-message fetch is too slow")
                return "OK", [
                    (b"1 (UID 2 FLAGS () BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("CYPHT-DEEP visible")),
                    (b"2 (UID 1 FLAGS () BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {100}", make_header_blob("Other")),
                ]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    account = sample_config()["accounts"]["work"]
    account["email"] = "2579463959@qq.com"
    account["imap"]["host"] = "imap.qq.com"
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(account)

    rows = backend.search("INBOX", subject="CYPHT-DEEP", limit=5)

    assert [row["subject"] for row in rows] == ["CYPHT-DEEP visible"]
    assert fetch_args == ["2,1"]


def test_imap_subject_search_falls_back_to_client_side_for_reply_prefixes(monkeypatch):
    search_calls = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                search_calls.append(args)
                if "SUBJECT" in args:
                    return "OK", [b""]
                return "OK", [b"1"]
            if command == "FETCH":
                return "OK", [(b"1 (FLAGS ())", make_header_blob("Re: CYPHT-DEEP visible"))]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", subject="CYPHT-DEEP", limit=5)

    assert [row["subject"] for row in rows] == ["Re: CYPHT-DEEP visible"]
    assert any("SUBJECT" in call for call in search_calls)
    assert any("ALL" in call for call in search_calls)


def test_imap_search_times_out_during_client_side_scan(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2 3"]
            if command == "FETCH":
                return "OK", [(b"1 (FLAGS ())", make_header_blob("Unrelated"))]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    account = sample_config()["accounts"]["work"]
    account["email"] = "2579463959@qq.com"
    account["imap"]["host"] = "imap.qq.com"
    account["imap"]["search_timeout_seconds"] = 20
    ticks = iter([0, 0, 21])
    import local_mail.utils.imap_backend as imap_backend

    monkeypatch.setattr(imap_backend, "time", SimpleNamespace(monotonic=lambda: next(ticks, 21)), raising=False)
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(account)

    with pytest.raises(CliError) as exc:
        backend.search("INBOX", subject="CYPHT-DEEP-20260529-093521 MD", limit=5)

    assert exc.value.code == "imap_timeout"


def test_imap_search_handles_non_ascii_subject_by_client_filtering(monkeypatch):
    search_args = []
    headers = {
        "1": make_header_blob("\u62a5\u4ef7\u786e\u8ba4"),
        "2": make_header_blob("Other"),
    }

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                search_args.extend(args)
                for arg in args:
                    if isinstance(arg, str) and not arg.isascii():
                        raise UnicodeEncodeError("ascii", arg, 0, 1, "ordinal not in range")
                return "OK", [b"1 2"]
            if command == "FETCH":
                uid = args[0]
                return "OK", [(b"1 (FLAGS ())", headers[uid])]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    rows = backend.search("INBOX", subject="\u62a5\u4ef7", limit=20)

    assert [row["subject"] for row in rows] == ["\u62a5\u4ef7\u786e\u8ba4"]
    assert "SUBJECT" not in search_args


def test_imap_search_translates_since_today_to_imap_date(monkeypatch):
    search_args = []

    class FakeConnection:
        def login(self, username, password):
            pass

        def select(self, folder):
            return "OK", []

        def uid(self, command, *args):
            if command == "SEARCH":
                search_args.extend(args)
                return "OK", [b""]
            raise AssertionError(f"Unexpected IMAP command: {command}")

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    backend.search("INBOX", since="today")

    assert "SINCE" in search_args
    since_value = search_args[search_args.index("SINCE") + 1]
    assert re.fullmatch(r"\d{1,2}-[A-Z][a-z]{2}-\d{4}", since_value)


def test_build_email_adds_standard_date_and_message_id_headers():
    draft = {
        "to": ["a@example.com"],
        "subject": "Quote",
        "body": "Hello",
        "format": "text",
        "attachments": [],
    }

    message = _build_email(sample_config()["accounts"]["work"], draft)

    assert parsedate_to_datetime(message["Date"])
    assert message["Message-ID"].startswith("<")
    assert message["Message-ID"].endswith(">")


def test_build_email_guesses_common_attachment_mime_types(tmp_path):
    text_file = tmp_path / "quote.txt"
    text_file.write_text("hello", encoding="utf-8")
    csv_file = tmp_path / "quote.csv"
    csv_file.write_text("a,b\n1,2\n", encoding="utf-8")
    draft = {
        "to": ["a@example.com"],
        "subject": "Quote",
        "body": "Hello",
        "format": "text",
        "attachments": [str(text_file), str(csv_file)],
    }

    message = _build_email(sample_config()["accounts"]["work"], draft)

    attachments = list(message.iter_attachments())
    assert [part.get_filename() for part in attachments] == ["quote.txt", "quote.csv"]
    assert [part.get_content_type() for part in attachments] == ["text/plain", "text/csv"]


def test_html_text_fallback_normalizes_crlf_line_breaks():
    html = _html_from_text("Line one\r\nLine two\r\n\r\nLine three")

    assert "\r" not in html
    assert "Line one<br>\nLine two" in html
    assert "<p>Line three</p>" in html


def test_imap_modified_utf7_folder_names_decode_for_detection():
    assert _decode_imap_utf7("&XfJT0ZABkK5O9g-") == "\u5df2\u53d1\u9001\u90ae\u4ef6"
    assert _decode_imap_utf7("&XfJSIJZkkK5O9g-") == "\u5df2\u5220\u9664\u90ae\u4ef6"
    assert _decode_imap_utf7("&g0l6P3ux-") == "\u8349\u7a3f\u7bb1"


def test_imap_list_folders_decodes_modified_utf7_names(monkeypatch):
    class FakeConnection:
        def login(self, username, password):
            pass

        def list(self):
            return "OK", [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren) "/" "&XfJT0ZABkK5O9g-"',
                b'(\\HasNoChildren) "/" "&g0l6P3ux-"',
            ]

    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: FakeConnection())
    backend = ImapBackend(sample_config()["accounts"]["work"])

    assert backend.list_folders() == ["INBOX", "\u5df2\u53d1\u9001\u90ae\u4ef6", "\u8349\u7a3f\u7bb1"]
