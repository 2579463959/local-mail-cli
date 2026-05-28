from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable

import click

from .core.config import ConfigStore, default_limits, folder_for, get_account
from .core.errors import CliError, error_payload
from .core.output import emit_json, emit_payload
from .core.refs import display_message
from .core.state import LastResultStore
from .utils.attachment_store import default_download_dir, enforce_size_limit, write_attachment
from .utils.draft_store import DraftStore
from .utils.imap_backend import ImapBackend
from .utils.markdown_body import markdown_to_html
from .utils.mime_parser import extract_attachment, parse_message
from .utils.smtp_backend import SmtpBackend


ImapFactory = Callable[[dict[str, Any]], Any]
SmtpFactory = Callable[[dict[str, Any]], Any]

_imap_factory: ImapFactory = lambda account: ImapBackend(account)
_smtp_factory: SmtpFactory = lambda account: SmtpBackend(account)


def set_backend_factories(imap_factory: ImapFactory, smtp_factory: SmtpFactory) -> None:
    global _imap_factory, _smtp_factory
    _imap_factory = imap_factory
    _smtp_factory = smtp_factory


def _json_error(exc: CliError, json_output: bool) -> None:
    if json_output:
        emit_json(error_payload(exc))
    else:
        click.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        if exc.suggestion:
            click.echo(exc.suggestion, err=True)
    raise click.exceptions.Exit(1)


def _load_account(account_name: str | None = None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    config = ConfigStore().load()
    resolved_name, account = get_account(config, account_name)
    return resolved_name, account, config


def _read_body(body: str | None, body_file: str | None) -> str:
    if body and body_file:
        raise CliError("body_invalid", "Use either --body or --body-file, not both.")
    if body_file:
        return Path(body_file).read_text(encoding="utf-8")
    return body or ""


def _validate_attachments(paths: tuple[str, ...], config: dict[str, Any]) -> list[str]:
    max_single = int(config.get("limits", default_limits()).get("max_single_send_attachment_mb", 25))
    max_total = int(config.get("limits", default_limits()).get("max_total_send_attachment_mb", 50))
    total = 0
    checked: list[str] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists() or not path.is_file():
            raise CliError("attachment_not_found", f"Attachment file not found: {path}")
        size = path.stat().st_size
        enforce_size_limit(size, max_single, "send")
        total += size
        checked.append(str(path))
    enforce_size_limit(total, max_total, "send")
    return checked


def _build_email(account: dict[str, Any], draft: dict[str, Any]) -> EmailMessage:
    message = EmailMessage()
    message["From"] = account.get("email") or account["smtp"]["username"]
    message["To"] = ", ".join(draft.get("to", []))
    if draft.get("cc"):
        message["Cc"] = ", ".join(draft["cc"])
    if draft.get("bcc"):
        message["Bcc"] = ", ".join(draft["bcc"])
    message["Subject"] = draft["subject"]
    if draft.get("in_reply_to"):
        message["In-Reply-To"] = draft["in_reply_to"]
    if draft.get("references"):
        message["References"] = draft["references"]

    body = draft.get("body", "")
    body_format = draft.get("format", "text")
    if body_format == "html":
        message.set_content(_plain_from_html(body))
        message.add_alternative(body, subtype="html")
    elif body_format == "md":
        message.set_content(body)
        message.add_alternative(markdown_to_html(body), subtype="html")
    else:
        message.set_content(body)

    for attachment_path in draft.get("attachments", []):
        path = Path(attachment_path)
        message.add_attachment(path.read_bytes(), maintype="application", subtype="octet-stream", filename=path.name)
    return message


def _plain_from_html(html: str) -> str:
    from .utils.markdown_body import html_to_markdown

    return html_to_markdown(html)


@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx: click.Context) -> None:
    """Local mail CLI."""
    if ctx.invoked_subcommand is None:
        click.echo("Entering local-mail-cli REPL. Type 'help' or 'exit'.")
        while True:
            try:
                line = click.prompt("local-mail-cli> ", prompt_suffix="", default="", show_default=False)
            except (EOFError, KeyboardInterrupt):
                click.echo()
                break
            if line.strip() in {"exit", "quit"}:
                break
            if line.strip() in {"help", ""}:
                click.echo(ctx.get_help())


@cli.group()
def account() -> None:
    """Manage local plaintext accounts."""


@account.command("add")
@click.option("--name", prompt=True)
@click.option("--email", prompt=True)
@click.option("--imap-host", prompt=True)
@click.option("--imap-port", type=int, default=993, show_default=True)
@click.option("--imap-username", prompt=True)
@click.option("--imap-password", prompt=True, hide_input=True)
@click.option("--smtp-host", prompt=True)
@click.option("--smtp-port", type=int, default=465, show_default=True)
@click.option("--smtp-username", prompt=True)
@click.option("--smtp-password", prompt=True, hide_input=True)
@click.option("--default", "make_default", is_flag=True)
@click.option("--json", "json_output", is_flag=True)
def account_add(**kwargs) -> None:
    json_output = kwargs.pop("json_output")
    try:
        store = ConfigStore()
        try:
            config = store.load()
        except CliError as exc:
            if exc.code != "config_missing":
                raise
            config = {"default_account": kwargs["name"], "limits": default_limits(), "accounts": {}}
        name = kwargs["name"]
        config.setdefault("accounts", {})[name] = {
            "display_name": name,
            "email": kwargs["email"],
            "imap": {
                "host": kwargs["imap_host"],
                "port": kwargs["imap_port"],
                "ssl": True,
                "username": kwargs["imap_username"],
                "password": kwargs["imap_password"],
            },
            "smtp": {
                "host": kwargs["smtp_host"],
                "port": kwargs["smtp_port"],
                "ssl": True,
                "starttls": False,
                "username": kwargs["smtp_username"],
                "password": kwargs["smtp_password"],
            },
            "folders": {"inbox": "INBOX", "sent": "Sent", "trash": "Trash", "archive": "Archive"},
            "send": {"save_to_sent": True, "sent_save_failure": "warn"},
        }
        if kwargs["make_default"] or not config.get("default_account"):
            config["default_account"] = name
        store.save(config)
        emit_payload({"ok": True, "account": name}, json_output, f"Account saved: {name}")
    except CliError as exc:
        _json_error(exc, json_output)


@account.command("list")
@click.option("--json", "json_output", is_flag=True)
def account_list(json_output: bool) -> None:
    try:
        config = ConfigStore().load()
        accounts = list(config.get("accounts", {}).keys())
        emit_payload({"accounts": accounts, "default_account": config.get("default_account")}, json_output, "\n".join(accounts))
    except CliError as exc:
        _json_error(exc, json_output)


@account.command("show")
@click.option("--account", "account_name")
@click.option("--reveal-password", is_flag=True)
@click.option("--json", "json_output", is_flag=True)
def account_show(account_name: str | None, reveal_password: bool, json_output: bool) -> None:
    try:
        name, account_data, config = _load_account(account_name)
        payload = account_data if reveal_password else ConfigStore().redacted({"accounts": {name: account_data}})["accounts"][name]
        emit_payload({"account": name, "data": payload}, json_output)
    except CliError as exc:
        _json_error(exc, json_output)


@account.command("remove")
@click.option("--account", "account_name", required=True)
@click.option("--json", "json_output", is_flag=True)
def account_remove(account_name: str, json_output: bool) -> None:
    try:
        store = ConfigStore()
        config = store.load()
        config.get("accounts", {}).pop(account_name, None)
        if config.get("default_account") == account_name:
            config["default_account"] = next(iter(config.get("accounts", {})), None)
        store.save(config)
        emit_payload({"ok": True, "removed": account_name}, json_output, f"Removed account: {account_name}")
    except CliError as exc:
        _json_error(exc, json_output)


@account.command("test")
@click.option("--account", "account_name")
@click.option("--json", "json_output", is_flag=True)
def account_test(account_name: str | None, json_output: bool) -> None:
    try:
        name, account_data, _config = _load_account(account_name)
        imap = _imap_factory(account_data).test()
        smtp = _smtp_factory(account_data).test()
        emit_payload({"account": name, "imap": imap, "smtp": smtp}, json_output, f"Account {name} OK")
    except CliError as exc:
        _json_error(exc, json_output)


@cli.group()
def folder() -> None:
    """Inspect and configure mailbox folders."""


@folder.command("list")
@click.option("--account", "account_name")
@click.option("--json", "json_output", is_flag=True)
def folder_list(account_name: str | None, json_output: bool) -> None:
    try:
        name, account_data, _config = _load_account(account_name)
        folders = _imap_factory(account_data).list_folders()
        emit_payload({"account": name, "folders": folders}, json_output, "\n".join(folders))
    except CliError as exc:
        _json_error(exc, json_output)


@folder.command("detect")
@click.option("--account", "account_name")
@click.option("--json", "json_output", is_flag=True)
def folder_detect(account_name: str | None, json_output: bool) -> None:
    try:
        name, account_data, _config = _load_account(account_name)
        detected = _imap_factory(account_data).detect_folders()
        emit_payload({"account": name, "folders": detected}, json_output)
    except CliError as exc:
        _json_error(exc, json_output)


@folder.command("set")
@click.option("--account", "account_name")
@click.option("--role", required=True)
@click.option("--folder", "folder_name", required=True)
@click.option("--json", "json_output", is_flag=True)
def folder_set(account_name: str | None, role: str, folder_name: str, json_output: bool) -> None:
    try:
        store = ConfigStore()
        config = store.load()
        name, account_data = get_account(config, account_name)
        account_data.setdefault("folders", {})[role] = folder_name
        store.save(config)
        emit_payload({"account": name, "role": role, "folder": folder_name}, json_output, f"{role} = {folder_name}")
    except CliError as exc:
        _json_error(exc, json_output)


@cli.group()
def mail() -> None:
    """Read, send, and manage email."""


@mail.command("search")
@click.option("--account", "account_name")
@click.option("--folder", "folder_name")
@click.option("--unread", is_flag=True)
@click.option("--since")
@click.option("--from", "from_addr")
@click.option("--subject")
@click.option("--limit", type=int, default=20)
@click.option("--json", "json_output", is_flag=True)
def mail_search(account_name, folder_name, unread, since, from_addr, subject, limit, json_output) -> None:
    try:
        name, account_data, _config = _load_account(account_name)
        selected_folder = folder_name or folder_for(account_data, "inbox")
        items = _imap_factory(account_data).search(
            folder=selected_folder,
            unread=unread,
            since=since,
            from_addr=from_addr,
            subject=subject,
            limit=limit,
        )
        result = LastResultStore().save(name, items)
        payload = {
            "account": name,
            "items": result["items"],
            "next_actions": [
                {"description": "Show message 1", "command": "local-mail-cli mail show --last-result 1 --json"},
                {
                    "description": "List attachments for message 1",
                    "command": "local-mail-cli attachment list --last-message 1 --json",
                },
            ],
        }
        emit_payload(payload, json_output, "\n".join(display_message(item) for item in result["items"]))
    except CliError as exc:
        _json_error(exc, json_output)


mail.add_command(mail_search, "list")


def _message_from_last(index: int) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    item = LastResultStore().get(index)
    _name, account_data, _config = _load_account(item["account"])
    raw = _imap_factory(account_data).fetch_raw(item["folder"], int(item["uid"]))
    return item, account_data, raw


@mail.command("show")
@click.option("--last-result", type=int, required=True)
@click.option("--format", "body_format", type=click.Choice(["md", "text", "html", "eml"]), default="md")
@click.option("--full", is_flag=True)
@click.option("--json", "json_output", is_flag=True)
def mail_show(last_result: int, body_format: str, full: bool, json_output: bool) -> None:
    try:
        item, _account_data, raw = _message_from_last(last_result)
        parsed = parse_message(raw)
        body = {
            "md": parsed.body_markdown,
            "text": parsed.body_text,
            "html": parsed.body_html,
            "eml": raw.decode(errors="replace"),
        }[body_format]
        payload = {
            "index": last_result,
            "subject": parsed.subject,
            "from": parsed.from_,
            "to": parsed.to,
            "cc": parsed.cc,
            "date": parsed.date or item.get("date", ""),
            "unread": item.get("unread", False),
            "body_markdown": parsed.body_markdown,
            "body": body,
            "format": body_format,
            "attachments": parsed.attachments,
        }
        if full:
            payload.update({"message_id": parsed.message_id, "references": parsed.references})
        human = f"From: {parsed.from_}\nSubject: {parsed.subject}\n\n{body}"
        emit_payload(payload, json_output, human)
    except CliError as exc:
        _json_error(exc, json_output)


@mail.command("export")
@click.option("--last-result", type=int, required=True)
@click.option("--format", "export_format", type=click.Choice(["eml"]), default="eml")
@click.option("--out", "out_path", required=True)
@click.option("--json", "json_output", is_flag=True)
def mail_export(last_result: int, export_format: str, out_path: str, json_output: bool) -> None:
    try:
        _item, _account_data, raw = _message_from_last(last_result)
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        emit_payload({"ok": True, "path": str(path), "format": export_format}, json_output, f"Wrote {path}")
    except CliError as exc:
        _json_error(exc, json_output)


@mail.command("compose")
@click.option("--account", "account_name")
@click.option("--to", "to_addrs", multiple=True, required=True)
@click.option("--cc", "cc_addrs", multiple=True)
@click.option("--bcc", "bcc_addrs", multiple=True)
@click.option("--subject", required=True)
@click.option("--body")
@click.option("--body-file")
@click.option("--format", "body_format", type=click.Choice(["text", "md", "html"]), default="text")
@click.option("--attach", "attachments", multiple=True)
@click.option("--json", "json_output", is_flag=True)
def mail_compose(account_name, to_addrs, cc_addrs, bcc_addrs, subject, body, body_file, body_format, attachments, json_output):
    try:
        name, _account_data, config = _load_account(account_name)
        checked = _validate_attachments(attachments, config)
        draft_id = DraftStore().create(
            {
                "account": name,
                "to": list(to_addrs),
                "cc": list(cc_addrs),
                "bcc": list(bcc_addrs),
                "subject": subject,
                "body": _read_body(body, body_file),
                "format": body_format,
                "attachments": checked,
            }
        )
        emit_payload({"ok": True, "draft_id": draft_id, "status": "preview_only"}, json_output, f"Draft created: {draft_id}")
    except CliError as exc:
        _json_error(exc, json_output)


@mail.command("send-draft")
@click.option("--draft", "draft_id", required=True)
@click.option("--yes", is_flag=True)
@click.option("--json", "json_output", is_flag=True)
def mail_send_draft(draft_id: str, yes: bool, json_output: bool) -> None:
    try:
        if not yes:
            raise CliError("send_requires_yes", "send-draft requires --yes.", "Show the draft to the user first.")
        drafts = DraftStore()
        drafts.ensure_sendable(draft_id)
        draft = drafts.load(draft_id)
        _name, account_data, _config = _load_account(draft["account"])
        message = _build_email(account_data, draft)
        _smtp_factory(account_data).send_message(message)
        warning = None
        try:
            if account_data.get("send", {}).get("save_to_sent", True):
                _imap_factory(account_data).append_sent(folder_for(account_data, "sent"), message.as_bytes())
        except CliError as exc:
            warning = exc.to_dict()
        drafts.mark_sent(draft_id)
        payload = {"ok": True, "draft_id": draft_id, "sent": True, "saved_to_sent": warning is None}
        if warning:
            payload["warning"] = warning
        emit_payload(payload, json_output, f"Sent draft: {draft_id}")
    except CliError as exc:
        _json_error(exc, json_output)


@cli.group()
def draft() -> None:
    """Review local drafts."""


def _draft_summary(draft_data: dict[str, Any]) -> dict[str, Any]:
    return {
        "draft_id": draft_data.get("draft_id"),
        "status": draft_data.get("status"),
        "account": draft_data.get("account"),
        "to": draft_data.get("to", []),
        "cc": draft_data.get("cc", []),
        "bcc": draft_data.get("bcc", []),
        "subject": draft_data.get("subject", ""),
        "format": draft_data.get("format", "text"),
        "attachments_count": len(draft_data.get("attachments", [])),
        "created_at": draft_data.get("created_at"),
        "sent_at": draft_data.get("sent_at"),
    }


@draft.command("list")
@click.option("--json", "json_output", is_flag=True)
def draft_list(json_output: bool) -> None:
    try:
        drafts = [_draft_summary(item) for item in DraftStore().list_drafts()]
        emit_payload({"drafts": drafts}, json_output, "\n".join(f"{item['draft_id']} {item['subject']}" for item in drafts))
    except CliError as exc:
        _json_error(exc, json_output)


@draft.command("show")
@click.option("--draft", "draft_id", required=True)
@click.option("--json", "json_output", is_flag=True)
def draft_show(draft_id: str, json_output: bool) -> None:
    try:
        draft_data = DraftStore().load(draft_id)
        human = f"To: {', '.join(draft_data.get('to', []))}\nSubject: {draft_data.get('subject', '')}\n\n{draft_data.get('body', '')}"
        emit_payload({"draft": draft_data}, json_output, human)
    except CliError as exc:
        _json_error(exc, json_output)


def _reply_forward_draft(last_result: int, body: str | None, body_file: str | None, body_format: str, attachments: tuple[str, ...], forward_to: tuple[str, ...] | None = None) -> str:
    item, account_data, raw = _message_from_last(last_result)
    parsed = parse_message(raw)
    _name, _account, config = _load_account(item["account"])
    checked = _validate_attachments(attachments, config)
    if forward_to is not None:
        to_addrs = list(forward_to)
        subject = f"Fwd: {parsed.subject}"
        extra: dict[str, Any] = {}
    else:
        to_addrs = [parsed.from_]
        subject = parsed.subject if parsed.subject.lower().startswith("re:") else f"Re: {parsed.subject}"
        refs = " ".join(value for value in [parsed.references, parsed.message_id] if value).strip()
        extra = {"in_reply_to": parsed.message_id, "references": refs}
    return DraftStore().create(
        {
            "account": item["account"],
            "to": to_addrs,
            "cc": [],
            "bcc": [],
            "subject": subject,
            "body": _read_body(body, body_file),
            "format": body_format,
            "attachments": checked,
            **extra,
        }
    )


@mail.command("reply")
@click.option("--last-result", type=int, required=True)
@click.option("--body")
@click.option("--body-file")
@click.option("--format", "body_format", type=click.Choice(["text", "md", "html"]), default="text")
@click.option("--attach", "attachments", multiple=True)
@click.option("--json", "json_output", is_flag=True)
def mail_reply(last_result, body, body_file, body_format, attachments, json_output) -> None:
    try:
        draft_id = _reply_forward_draft(last_result, body, body_file, body_format, attachments)
        emit_payload({"ok": True, "draft_id": draft_id}, json_output, f"Reply draft created: {draft_id}")
    except CliError as exc:
        _json_error(exc, json_output)


@mail.command("forward")
@click.option("--last-result", type=int, required=True)
@click.option("--to", "to_addrs", multiple=True, required=True)
@click.option("--body")
@click.option("--body-file")
@click.option("--format", "body_format", type=click.Choice(["text", "md", "html"]), default="text")
@click.option("--attach", "attachments", multiple=True)
@click.option("--json", "json_output", is_flag=True)
def mail_forward(last_result, to_addrs, body, body_file, body_format, attachments, json_output) -> None:
    try:
        draft_id = _reply_forward_draft(last_result, body, body_file, body_format, attachments, forward_to=to_addrs)
        emit_payload({"ok": True, "draft_id": draft_id}, json_output, f"Forward draft created: {draft_id}")
    except CliError as exc:
        _json_error(exc, json_output)


def _operate_last(index: int, operation: str, target_folder: str | None = None, yes: bool = False, json_output: bool = False) -> None:
    item = LastResultStore().get(index)
    _name, account_data, _config = _load_account(item["account"])
    backend = _imap_factory(account_data)
    if operation == "mark-read":
        backend.set_seen(item["folder"], int(item["uid"]), True)
    elif operation == "mark-unread":
        backend.set_seen(item["folder"], int(item["uid"]), False)
    elif operation == "flag":
        backend.set_flagged(item["folder"], int(item["uid"]), True)
    elif operation == "unflag":
        backend.set_flagged(item["folder"], int(item["uid"]), False)
    elif operation == "move":
        backend.move(item["folder"], int(item["uid"]), target_folder)
    elif operation == "archive":
        backend.move(item["folder"], int(item["uid"]), folder_for(account_data, "archive"))
    elif operation == "delete":
        if not yes:
            raise CliError("delete_requires_yes", "Deleting to Trash requires --yes.")
        backend.move(item["folder"], int(item["uid"]), folder_for(account_data, "trash"))
    emit_payload({"ok": True, "operation": operation, "index": index}, json_output, f"{operation}: {item.get('subject')}")


def _operation_command(name: str):
    @mail.command(name)
    @click.option("--last-result", type=int, required=True)
    @click.option("--json", "json_output", is_flag=True)
    def command(last_result: int, json_output: bool) -> None:
        try:
            _operate_last(last_result, name, json_output=json_output)
        except CliError as exc:
            _json_error(exc, json_output)


for _name in ["mark-read", "mark-unread", "flag", "unflag", "archive"]:
    _operation_command(_name)


@mail.command("move")
@click.option("--last-result", type=int, required=True)
@click.option("--folder", "target_folder", required=True)
@click.option("--json", "json_output", is_flag=True)
def mail_move(last_result: int, target_folder: str, json_output: bool) -> None:
    try:
        _operate_last(last_result, "move", target_folder=target_folder, json_output=json_output)
    except CliError as exc:
        _json_error(exc, json_output)


@mail.command("delete")
@click.option("--last-result", type=int, required=True)
@click.option("--permanent", is_flag=True)
@click.option("--yes", is_flag=True)
@click.option("--json", "json_output", is_flag=True)
def mail_delete(last_result: int, permanent: bool, yes: bool, json_output: bool) -> None:
    try:
        if permanent:
            raise CliError("unsupported", "Permanent delete is not implemented in version 1.")
        _operate_last(last_result, "delete", yes=yes, json_output=json_output)
    except CliError as exc:
        _json_error(exc, json_output)


@cli.group()
def attachment() -> None:
    """Inspect and download attachments."""


@attachment.command("list")
@click.option("--last-message", type=int, required=True)
@click.option("--json", "json_output", is_flag=True)
def attachment_list(last_message: int, json_output: bool) -> None:
    try:
        item, _account_data, raw = _message_from_last(last_message)
        parsed = parse_message(raw)
        emit_payload({"message": item, "attachments": parsed.attachments}, json_output)
    except CliError as exc:
        _json_error(exc, json_output)


@attachment.command("download")
@click.option("--last-message", type=int, required=True)
@click.option("--index", "attachment_index", type=int)
@click.option("--all", "download_all", is_flag=True)
@click.option("--out-dir")
@click.option("--json", "json_output", is_flag=True)
def attachment_download(last_message: int, attachment_index: int | None, download_all: bool, out_dir: str | None, json_output: bool) -> None:
    try:
        item, _account_data, raw = _message_from_last(last_message)
        parsed = parse_message(raw)
        indexes = [att["index"] for att in parsed.attachments] if download_all else [attachment_index]
        if not indexes or indexes == [None]:
            raise CliError("attachment_not_found", "Specify --index or --all.")
        directory = Path(out_dir) if out_dir else default_download_dir()
        downloaded = []
        for idx in indexes:
            metadata, data = extract_attachment(raw, int(idx))
            info = write_attachment(directory, metadata["filename"], data)
            info.update({"index": idx, "content_type": metadata["content_type"]})
            downloaded.append(info)
        emit_payload({"message": item, "downloaded": downloaded}, json_output, "\n".join(d["path"] for d in downloaded))
    except CliError as exc:
        _json_error(exc, json_output)


@cli.group()
def ai() -> None:
    """AI-facing usage helpers."""


@ai.command("guide")
def ai_guide() -> None:
    click.echo(
        """Common workflows:
1. Check unread mail: local-mail-cli mail search --unread --since today --json
2. Show a message: local-mail-cli mail show --last-result 1 --json
3. List attachments: local-mail-cli attachment list --last-message 1 --json
4. Download an attachment: local-mail-cli attachment download --last-message 1 --index 1 --json
   Downloads default to ./mail-attachments in the current project directory.
5. Draft a reply: local-mail-cli mail reply --last-result 1 --body-file reply.md --format md --json
6. Review a draft: local-mail-cli draft show --draft <id> --json
7. Send after user approval: local-mail-cli mail send-draft --draft <id> --yes --json
"""
    )


def main() -> None:
    cli()
