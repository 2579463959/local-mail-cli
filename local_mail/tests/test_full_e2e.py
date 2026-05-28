from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

from click.testing import CliRunner

from local_mail.cli import cli, set_backend_factories
from local_mail.core.config import ConfigStore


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
                "unread": True,
                "attachments_count": 1,
            }
        ]

    def fetch_raw(self, folder, uid):
        assert folder == "INBOX"
        assert uid == 456
        return self.raw

    def append_sent(self, folder, raw_message):
        self.appended.append((folder, raw_message))

    def set_seen(self, folder, uid, seen=True):
        self.flags.append((folder, uid, "seen", seen))

    def set_flagged(self, folder, uid, flagged=True):
        self.flags.append((folder, uid, "flagged", flagged))

    def move(self, folder, uid, target_folder):
        self.moved.append((folder, uid, target_folder))


class FakeSmtpBackend:
    def __init__(self):
        self.sent = []

    def test(self):
        return {"ok": True}

    def send_message(self, message):
        self.sent.append(message)


def setup_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_MAIL_HOME", str(tmp_path))
    ConfigStore().save(config())
    fake_imap = FakeImapBackend()
    fake_smtp = FakeSmtpBackend()
    set_backend_factories(lambda _account: fake_imap, lambda _account: fake_smtp)
    return CliRunner(), fake_imap, fake_smtp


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

    download_dir = tmp_path / "downloads"
    download = runner.invoke(
        cli,
        ["attachment", "download", "--last-message", "1", "--index", "1", "--out-dir", str(download_dir), "--json"],
    )
    assert download.exit_code == 0, download.output
    download_payload = json.loads(download.output)
    assert download_payload["downloaded"][0]["path"].endswith("quote.pdf")
    assert (download_dir / "quote.pdf").read_bytes() == b"attachment-bytes"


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
    assert fake_imap.appended[0][0] == "Sent"

    duplicate = runner.invoke(cli, ["mail", "send-draft", "--draft", draft_id, "--yes", "--json"])
    assert duplicate.exit_code != 0
    assert json.loads(duplicate.output)["error"]["code"] == "draft_already_sent"
    assert len(fake_smtp.sent) == 1


def test_draft_list_and_show_support_review_before_send(tmp_path, monkeypatch):
    runner, _fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)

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

    shown = runner.invoke(cli, ["draft", "show", "--draft", draft_id, "--json"])
    assert shown.exit_code == 0, shown.output
    shown_payload = json.loads(shown.output)
    assert shown_payload["draft"]["draft_id"] == draft_id
    assert shown_payload["draft"]["to"] == ["a@example.com"]
    assert shown_payload["draft"]["subject"] == "Quote"
    assert shown_payload["draft"]["body"] == "Hello"

    listed = runner.invoke(cli, ["draft", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    listed_payload = json.loads(listed.output)
    assert [item["draft_id"] for item in listed_payload["drafts"]] == [draft_id]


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


def test_delete_requires_yes_and_moves_to_trash(tmp_path, monkeypatch):
    runner, fake_imap, _fake_smtp = setup_runner(tmp_path, monkeypatch)
    runner.invoke(cli, ["mail", "search", "--account", "work", "--json"])

    no_yes = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--json"])
    assert no_yes.exit_code != 0
    assert json.loads(no_yes.output)["error"]["code"] == "delete_requires_yes"

    deleted = runner.invoke(cli, ["mail", "delete", "--last-result", "1", "--yes", "--json"])
    assert deleted.exit_code == 0, deleted.output
    assert fake_imap.moved == [("INBOX", 456, "Trash")]
