from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

from click.testing import CliRunner

from local_mail.cli import cli, set_backend_factories
from local_mail.core.config import ConfigStore
from local_mail.core.errors import CliError
from local_mail.utils.draft_store import DraftStore


def make_message() -> bytes:
    message = EmailMessage()
    message["From"] = "Wang <wang@example.com>"
    message["To"] = "user@example.com"
    message["Subject"] = "Quote confirmation"
    message["Message-ID"] = "<msg-1@example.com>"
    message.set_content("Hello AI plain body")
    message.add_alternative("<html><body><p>Hello <b>AI</b></p></body></html>", subtype="html")
    message.add_attachment(b"attachment-bytes", maintype="application", subtype="pdf", filename="quote.pdf")
    return message.as_bytes()


def make_plain_text_message() -> bytes:
    message = EmailMessage()
    message["From"] = "Wang <wang@example.com>"
    message["To"] = "user@example.com"
    message["Subject"] = "Plain text only"
    message["Message-ID"] = "<plain-1@example.com>"
    message.set_content("Plain text body with <angle> & ampersand.")
    return message.as_bytes()


def config() -> dict:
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


class FakeImapBackend:
    def __init__(self):
        self.raw = make_message()
        self.moved = []
        self.flags = []
        self.appended = []
        self.sent_message_exists = False
        self.unread = True
        self.permanently_deleted = []

    def test(self):
        return {"ok": True}

    def list_folders(self):
        return ["INBOX", "Sent", "Trash", "Archive"]

    def detect_folders(self):
        return {"inbox": "INBOX", "sent": "Sent", "trash": "Trash", "archive": "Archive"}

    def search(self, folder="INBOX", **_filters):
        return [
            {
                "folder": folder,
                "uid": 456,
                "uidvalidity": 123,
                "subject": "Quote confirmation",
                "from": "Wang <wang@example.com>",
                "date": "2026-05-28T09:18:00+08:00",
                "unread": self.unread,
                "attachments_count": None,
            }
        ]

    def fetch_raw(self, folder, uid):
        assert folder == "INBOX"
        assert uid == 456
        return self.raw

    def append_sent(self, folder, raw_message):
        self.appended.append((folder, raw_message))

    def message_id_exists(self, folder, message_id):
        return self.sent_message_exists

    def set_seen(self, folder, uid, seen=True):
        self.unread = not seen
        self.flags.append((folder, uid, "seen", seen))

    def set_flagged(self, folder, uid, flagged=True):
        self.flags.append((folder, uid, "flagged", flagged))

    def move(self, folder, uid, target_folder):
        self.moved.append((folder, uid, target_folder))

    def delete_permanent(self, folder, uid):
        self.permanently_deleted.append((folder, uid))


class FakeSmtpBackend:
    def __init__(self):
        self.sent = []

    def test(self):
        return {"ok": True}

    def send_message(self, message):
        self.sent.append(message)


def setup_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
    ConfigStore().save(config())
    fake_imap = FakeImapBackend()
    fake_smtp = FakeSmtpBackend()
    set_backend_factories(lambda _account: fake_imap, lambda _account: fake_smtp)
    return CliRunner(), fake_imap, fake_smtp


def test_search_show_and_download_attachment_workflow(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)

    search = runner.invoke(cli, ["mail", "search", "--account", "work", "--unread", "--since", "today", "--json"])
    assert search.exit_code == 0, search.output
    payload = json.loads(search.output)
    assert payload["items"][0]["index"] == 1
    assert payload["items"][0]["subject"] == "Quote confirmation"
    assert payload["next_actions"]

    show = runner.invoke(cli, ["mail", "show", "--last-result", "1", "--json"])
    assert show.exit_code == 0, show.output
    show_payload = json.loads(show.output)
    assert "Hello AI" in show_payload["body_markdown"]
    assert show_payload["attachments"][0]["filename"] == "quote.pdf"

    attachment_list = runner.invoke(cli, ["attachment", "list", "--last-message", "1", "--json"])
    assert attachment_list.exit_code == 0, attachment_list.output
    attachment_payload = json.loads(attachment_list.output)
    assert attachment_payload["attachments"][0]["filename"] == "quote.pdf"
    assert attachment_payload["message"]["attachments_count"] == 1

    download_dir = tmp_path / "downloads"
    download = runner.invoke(
        cli,
        ["attachment", "download", "--last-message", "1", "--index", "1", "--out-dir", str(download_dir), "--json"],
    )
    assert download.exit_code == 0, download.output
    download_payload = json.loads(download.output)
    assert download_payload["message"]["attachments_count"] == 1
    assert download_payload["downloaded"][0]["path"].endswith("quote.pdf")
    assert (download_dir / "quote.pdf").read_bytes() == b"attachment-bytes"


def test_show_html_format_falls_back_for_plain_text_messages(tmp_path, monkeypatch):
    runner, fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    fake_imap.raw = make_plain_text_message()
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    shown = runner.invoke(cli, ["mail", "show", "--last-result", "1", "--format", "html", "--json"])

    assert shown.exit_code == 0, shown.output
    payload = json.loads(shown.output)
    assert "Plain text body" in payload["body_markdown"]
    assert payload["body"]
    assert "Plain text body" in payload["body"]
    assert "&lt;angle&gt;" in payload["body"]
    assert "&amp; ampersand" in payload["body"]


def test_mark_read_updates_cached_unread_state_for_show(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    marked = runner.invoke(cli, ["mail", "mark-read", "--last-result", "1", "--json"])

    assert marked.exit_code == 0, marked.output
    shown = runner.invoke(cli, ["mail", "show", "--last-result", "1", "--json"])
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.output)["unread"] is False


def test_empty_search_has_no_item_specific_next_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
    ConfigStore().save(config())

    class EmptySearchBackend(FakeImapBackend):
        def search(self, folder="INBOX", **_filters):
            return []

    set_backend_factories(lambda _account: EmptySearchBackend(), lambda _account: FakeSmtpBackend())
    runner = CliRunner()

    search = runner.invoke(cli, ["mail", "search", "--account", "work", "--subject", "missing", "--json"])

    assert search.exit_code == 0, search.output
    payload = json.loads(search.output)
    assert payload["items"] == []
    assert payload["next_actions"] == []


def test_account_remove_reports_missing_account(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)

    removed = runner.invoke(cli, ["account", "remove", "--account", "missing", "--json"])

    assert removed.exit_code != 0
    assert json.loads(removed.output)["error"]["code"] == "account_missing"


def test_ai_guide_supports_json_output():
    runner = CliRunner()

    guide = runner.invoke(cli, ["ai", "guide", "--json"])

    assert guide.exit_code == 0, guide.output
    payload = json.loads(guide.output)
    assert payload["ok"] is True
    assert any("--json" in command for command in payload["commands"])


def test_download_attachment_defaults_to_current_project_folder(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    download = runner.invoke(cli, ["attachment", "download", "--last-message", "1", "--index", "1", "--json"])

    assert download.exit_code == 0, download.output
    download_payload = json.loads(download.output)
    path = Path(download_payload["downloaded"][0]["path"])
    assert path == tmp_path / "mail-attachments" / "quote.pdf"
    assert path.read_bytes() == b"attachment-bytes"


def test_compose_send_draft_requires_yes_and_prevents_duplicate_send(tmp_path, monkeypatch):
    runner, fake_imap, fake_smtp = setup_runner(tmp_path, monkeypatch)
    attachment = tmp_path / "quote.pdf"
    attachment.write_bytes(b"pdf")

    compose = runner.invoke(
        cli,
        [
            "mail",
            "compose",
            "--account",
            "work",
            "--to",
            "a@example.com",
            "--subject",
            "Quote",
            "--body",
            "Hello",
            "--format",
            "text",
            "--attach",
            str(attachment),
            "--json",
        ],
    )
    assert compose.exit_code == 0, compose.output
    draft_id = json.loads(compose.output)["draft_id"]

    no_yes = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--json"])
    assert no_yes.exit_code != 0
    assert json.loads(no_yes.output)["error"]["code"] == "send_requires_yes"

    sent = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])
    assert sent.exit_code == 0, sent.output
    assert len(fake_smtp.sent) == 1
    assert fake_smtp.sent[0]["Date"]
    assert fake_smtp.sent[0]["Message-ID"]
    assert fake_imap.appended[0][0] == "Sent"

    duplicate = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])
    assert duplicate.exit_code != 0
    assert json.loads(duplicate.output)["error"]["code"] == "draft_already_sent"
    assert len(fake_smtp.sent) == 1


def test_send_draft_skips_sent_append_when_message_id_already_exists(tmp_path, monkeypatch):
    runner, fake_imap, fake_smtp = setup_runner(tmp_path, monkeypatch)
    fake_imap.sent_message_exists = True

    compose = runner.invoke(
        cli,
        [
            "mail",
            "compose",
            "--account",
            "work",
            "--to",
            "a@example.com",
            "--subject",
            "Quote",
            "--body",
            "Hello",
            "--json",
        ],
    )
    assert compose.exit_code == 0, compose.output
    draft_id = json.loads(compose.output)["draft_id"]

    sent = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])

    assert sent.exit_code == 0, sent.output
    payload = json.loads(sent.output)
    assert payload["sent_copy_skipped"] is True
    assert len(fake_smtp.sent) == 1
    assert fake_imap.appended == []


def test_zoho_accounts_skip_cli_sent_append_by_default(tmp_path, monkeypatch):
    config_data = config()
    config_data["accounts"]["work"]["email"] = "user@zciee.com"
    config_data["accounts"]["work"]["imap"]["host"] = "imap.zoho.com.cn"
    config_data["accounts"]["work"]["smtp"]["host"] = "smtp.zoho.com.cn"
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
    ConfigStore().save(config_data)
    fake_imap = FakeImapBackend()
    fake_smtp = FakeSmtpBackend()
    set_backend_factories(lambda _account: fake_imap, lambda _account: fake_smtp)
    runner = CliRunner()

    compose = runner.invoke(
        cli,
        [
            "mail",
            "compose",
            "--account",
            "work",
            "--to",
            "a@example.com",
            "--subject",
            "Zoho duplicate guard",
            "--body",
            "Hello",
            "--json",
        ],
    )
    assert compose.exit_code == 0, compose.output
    draft_id = json.loads(compose.output)["draft_id"]

    sent = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])

    assert sent.exit_code == 0, sent.output
    payload = json.loads(sent.output)
    assert payload["sent"] is True
    assert payload["saved_to_sent"] is True
    assert payload["sent_copy_skipped"] is True
    assert payload["sent_copy_status"] == "provider_auto_save"
    assert fake_imap.appended == []


def test_send_draft_detects_provider_saved_copy_after_append_failure(tmp_path, monkeypatch):
    runner, fake_imap, fake_smtp = setup_runner(tmp_path, monkeypatch)
    checks = {"count": 0}

    def message_id_exists(folder, message_id):
        checks["count"] += 1
        return checks["count"] > 1

    def append_sent(folder, raw_message):
        raise CliError("sent_append_failed", "Failed to save sent message to Sent.")

    fake_imap.message_id_exists = message_id_exists
    fake_imap.append_sent = append_sent

    compose = runner.invoke(
        cli,
        [
            "mail",
            "compose",
            "--account",
            "work",
            "--to",
            "a@example.com",
            "--subject",
            "Quote",
            "--body",
            "Hello",
            "--json",
        ],
    )
    assert compose.exit_code == 0, compose.output
    draft_id = json.loads(compose.output)["draft_id"]

    sent = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])

    assert sent.exit_code == 0, sent.output
    payload = json.loads(sent.output)
    assert payload["sent"] is True
    assert payload["saved_to_sent"] is True
    assert payload["sent_copy_status"] == "provider_detected"
    assert "warning" not in payload
    assert len(fake_smtp.sent) == 1


def test_markdown_compose_sends_rendered_html_alternative(tmp_path, monkeypatch):
    runner, _fake_imap, fake_smtp = setup_runner(tmp_path, monkeypatch)
    markdown_body = "# Quote\n\n**Bold** and [link](https://example.com)\n\n- one\n- two"

    compose = runner.invoke(
        cli,
        [
            "mail",
            "compose",
            "--account",
            "work",
            "--to",
            "a@example.com",
            "--subject",
            "Markdown",
            "--body",
            markdown_body,
            "--format",
            "md",
            "--json",
        ],
    )
    assert compose.exit_code == 0, compose.output
    draft_id = json.loads(compose.output)["draft_id"]

    sent = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])

    assert sent.exit_code == 0, sent.output
    message = fake_smtp.sent[0]
    text = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "# Quote" in text
    assert "<h1>Quote</h1>" in html
    assert "<strong>Bold</strong>" in html
    assert '<a href="https://example.com">link</a>' in html
    assert "<li>one</li>" in html


def test_forward_includes_original_message_context(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    forward = runner.invoke(
        cli,
        [
            "mail",
            "forward",
            "--last-result",
            "1",
            "--to",
            "a@example.com",
            "--body",
            "Forward workflow test",
            "--json",
        ],
    )

    assert forward.exit_code == 0, forward.output
    draft = DraftStore().load(json.loads(forward.output)["draft_id"])
    assert "Forward workflow test" in draft["body"]
    assert "Forwarded message" in draft["body"]
    assert "From: Wang <wang@example.com>" in draft["body"]
    assert "Subject: Quote confirmation" in draft["body"]
    assert "Hello AI plain body" in draft["body"]


def test_forward_can_include_original_attachments(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    forward = runner.invoke(
        cli,
        [
            "mail",
            "forward",
            "--last-result",
            "1",
            "--to",
            "a@example.com",
            "--body",
            "Forward with original attachments",
            "--include-original-attachments",
            "--json",
        ],
    )

    assert forward.exit_code == 0, forward.output
    draft = DraftStore().load(json.loads(forward.output)["draft_id"])
    assert len(draft["attachments"]) == 1
    attachment_path = Path(draft["attachments"][0])
    assert attachment_path.name == "quote.pdf"
    assert attachment_path.read_bytes() == b"attachment-bytes"


def test_delete_requires_yes_and_moves_to_trash(tmp_path, monkeypatch):
    runner, fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    no_yes = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--json"])
    assert no_yes.exit_code != 0
    assert json.loads(no_yes.output)["error"]["code"] == "delete_requires_yes"

    deleted = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--yes", "--json"])
    assert deleted.exit_code == 0, deleted.output
    assert fake_imap.moved == [("INBOX", 456, "Trash")]


def test_permanent_delete_requires_yes_and_uses_permanent_backend_action(tmp_path, monkeypatch):
    runner, fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    no_yes = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--permanent", "--json"])
    assert no_yes.exit_code != 0
    assert json.loads(no_yes.output)["error"]["code"] == "delete_requires_yes"

    deleted = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--permanent", "--yes", "--json"])
    assert deleted.exit_code == 0, deleted.output
    payload = json.loads(deleted.output)
    assert payload["operation"] == "delete-permanent"
    assert fake_imap.permanently_deleted == [("INBOX", 456)]
    assert fake_imap.moved == []


def test_flag_commands_return_visible_flag_state(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    flagged = runner.invoke(cli, ["mail", "flag", "--last-result", "1", "--json"])
    assert flagged.exit_code == 0, flagged.output
    assert json.loads(flagged.output)["flagged"] is True

    unflagged = runner.invoke(cli, ["mail", "unflag", "--last-result", "1", "--json"])
    assert unflagged.exit_code == 0, unflagged.output
    assert json.loads(unflagged.output)["flagged"] is False


def test_stale_last_result_errors_include_context(tmp_path, monkeypatch):
    runner, fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    def fetch_raw(folder, uid):
        raise CliError("message_not_found", f"Message not found: {uid}")

    fake_imap.fetch_raw = fetch_raw

    shown = runner.invoke(cli, ["mail", "show", "--last-result", "1", "--json"])

    assert shown.exit_code != 0
    error = json.loads(shown.output)["error"]
    assert error["code"] == "stale_last_result"
    assert "Quote confirmation" in error["message"]
    assert "INBOX" in error["message"]
    assert "search" in error["suggestion"]


def test_folder_detect_updates_config_and_marks_archive_unsupported(tmp_path, monkeypatch):
    monkeypatch.setenv("CLI_ANYTHING_CYPHT_HOME", str(tmp_path))
    ConfigStore().save(config())

    class FakeNoArchiveBackend(FakeImapBackend):
        def list_folders(self):
            return ["INBOX", "Sent", "Deleted Messages"]

        def detect_folders(self):
            return {"inbox": "INBOX", "sent": "Sent", "trash": "Deleted Messages"}

    fake_imap = FakeNoArchiveBackend()
    set_backend_factories(lambda _account: fake_imap, lambda _account: FakeSmtpBackend())
    runner = CliRunner()

    detected = runner.invoke(cli, ["folder", "detect", "--account", "work", "--json"])

    assert detected.exit_code == 0, detected.output
    payload = json.loads(detected.output)
    assert payload["unsupported_roles"] == ["archive"]
    folders = ConfigStore().load()["accounts"]["work"]["folders"]
    assert folders["trash"] == "Deleted Messages"
    assert "archive" not in folders

def test_account_add_does_not_overwrite_invalid_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MAIL_HOME", str(tmp_path))
    config_path = tmp_path / "config.json"
    config_path.write_text("{broken", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(
        cli,
        [
            "account",
            "add",
            "--name",
            "work",
            "--email",
            "user@example.com",
            "--imap-host",
            "imap.example.com",
            "--imap-username",
            "user@example.com",
            "--imap-password",
            "secret",
            "--smtp-host",
            "smtp.example.com",
            "--smtp-username",
            "user@example.com",
            "--smtp-password",
            "secret",
            "--json",
        ],
    )

    assert result.exit_code != 0
    assert json.loads(result.output)["error"]["code"] == "config_invalid"
    assert config_path.read_text(encoding="utf-8") == "{broken"
