from __future__ import annotations

from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.message import EmailMessage, Message
from typing import Any

from .attachment_store import sanitize_filename
from .markdown_body import html_to_markdown


@dataclass
class ParsedMessage:
    subject: str
    from_: str
    to: list[str]
    cc: list[str]
    date: str
    message_id: str
    references: str
    body_text: str
    body_html: str
    body_markdown: str
    attachments: list[dict[str, Any]]
    raw: bytes


def _addresses(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _payload_text(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def parse_message(raw: bytes) -> ParsedMessage:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    body_text = ""
    body_html = ""
    attachments: list[dict[str, Any]] = []
    part_index = 0

    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        filename = part.get_filename()
        disposition = (part.get_content_disposition() or "").lower()
        payload = part.get_payload(decode=True) or b""
        if filename or disposition == "attachment":
            part_index += 1
            attachments.append(
                {
                    "index": part_index,
                    "filename": sanitize_filename(filename),
                    "content_type": content_type,
                    "size": len(payload),
                }
            )
            continue
        if content_type == "text/plain" and not body_text:
            body_text = _payload_text(part)
        elif content_type == "text/html" and not body_html:
            body_html = _payload_text(part)

    markdown = body_text.strip() or html_to_markdown(body_html)
    return ParsedMessage(
        subject=str(message.get("Subject", "")),
        from_=str(message.get("From", "")),
        to=_addresses(message.get("To")),
        cc=_addresses(message.get("Cc")),
        date=str(message.get("Date", "")),
        message_id=str(message.get("Message-ID", "")),
        references=str(message.get("References", "")),
        body_text=body_text.strip(),
        body_html=body_html.strip(),
        body_markdown=markdown.strip(),
        attachments=attachments,
        raw=raw,
    )


def extract_attachment(raw: bytes, index: int) -> tuple[dict[str, Any], bytes]:
    message = BytesParser(policy=policy.default).parsebytes(raw)
    part_index = 0
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        disposition = (part.get_content_disposition() or "").lower()
        if not filename and disposition != "attachment":
            continue
        part_index += 1
        if part_index != index:
            continue
        data = part.get_payload(decode=True) or b""
        metadata = {
            "index": part_index,
            "filename": sanitize_filename(filename),
            "content_type": part.get_content_type(),
            "size": len(data),
        }
        return metadata, data
    from local_mail.core.errors import CliError

    raise CliError("attachment_not_found", f"No attachment at index {index}.")
