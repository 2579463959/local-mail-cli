from __future__ import annotations

import base64
import imaplib
from datetime import date
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from typing import Any

from local_mail.core.errors import CliError


_IMAP_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _format_since(value: str | None, today: date | None = None) -> str | None:
    if not value:
        return None
    if value.lower() != "today":
        return value
    current = today or date.today()
    return f"{current.day:02d}-{_IMAP_MONTHS[current.month - 1]}-{current.year}"


class ImapBackend:
    def __init__(self, account: dict[str, Any]) -> None:
        self.account = account
        self.imap_config = account["imap"]
        self._conn: imaplib.IMAP4 | None = None

    def _connect(self) -> imaplib.IMAP4:
        if self._conn:
            return self._conn
        try:
            if self.imap_config.get("ssl", True):
                conn: imaplib.IMAP4 = imaplib.IMAP4_SSL(self.imap_config["host"], int(self.imap_config.get("port", 993)))
            else:
                conn = imaplib.IMAP4(self.imap_config["host"], int(self.imap_config.get("port", 143)))
            conn.login(self.imap_config["username"], self.imap_config["password"])
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_auth_failed", f"IMAP login failed: {exc}", "Check account credentials.") from exc
        except OSError as exc:
            raise CliError("imap_connection_failed", f"IMAP connection failed: {exc}") from exc
        self._conn = conn
        return conn

    def test(self) -> dict[str, bool]:
        self._connect()
        return {"ok": True}

    def list_folders(self) -> list[str]:
        conn = self._connect()
        status, rows = conn.list()
        if status != "OK":
            raise CliError("folder_missing", "Unable to list IMAP folders.")
        folders: list[str] = []
        for row in rows or []:
            text = row.decode(errors="replace")
            folders.append(text.split(' "/" ')[-1].strip('"'))
        return folders

    def detect_folders(self) -> dict[str, str]:
        folders = self.list_folders()
        roles = {
            "inbox": ["INBOX"],
            "sent": ["Sent", "Sent Messages", "Sent Items", "\u5df2\u53d1\u9001", "\u5df2\u53d1\u9001\u90ae\u4ef6"],
            "trash": ["Trash", "Deleted Messages", "Deleted Items", "\u5df2\u5220\u9664", "\u5df2\u5220\u9664\u90ae\u4ef6"],
            "archive": ["Archive", "All Mail", "\u5f52\u6863"],
            "drafts": ["Drafts", "\u8349\u7a3f", "\u8349\u7a3f\u7bb1"],
            "junk": ["Junk", "Spam", "\u5783\u573e\u90ae\u4ef6"],
        }
        detected: dict[str, str] = {}
        lower_map: dict[str, str] = {}
        for folder in folders:
            lower_map[folder.lower()] = folder
            lower_map[_decode_imap_utf7(folder).lower()] = folder
        for role, candidates in roles.items():
            for candidate in candidates:
                found = lower_map.get(candidate.lower())
                if found:
                    detected[role] = found
                    break
        return detected

    def search(self, folder: str = "INBOX", **filters) -> list[dict[str, Any]]:
        conn = self._connect()
        conn.select(folder)
        criteria: list[str] = []
        if filters.get("unread"):
            criteria.append("UNSEEN")
        since = _format_since(filters.get("since"))
        if since:
            criteria.extend(["SINCE", since])
        if filters.get("from_addr"):
            criteria.extend(["FROM", f'"{filters["from_addr"]}"'])
        if filters.get("subject"):
            criteria.extend(["SUBJECT", f'"{filters["subject"]}"'])
        if not criteria:
            criteria = ["ALL"]
        status, rows = conn.uid("SEARCH", None, *criteria)
        if status != "OK":
            raise CliError("imap_search_failed", "IMAP search failed.")
        uids = (rows[0] or b"").split()
        limit = int(filters.get("limit") or 20)
        results: list[dict[str, Any]] = []
        for uid_bytes in reversed(uids[-limit:]):
            uid = uid_bytes.decode()
            status, fetch_rows = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] FLAGS)")
            if status != "OK" or not fetch_rows:
                continue
            header_blob = b"".join(item[1] for item in fetch_rows if isinstance(item, tuple))
            flags_blob = b" ".join(item[0] for item in fetch_rows if isinstance(item, tuple))
            results.append(_headers_to_row(folder, int(uid), header_blob, flags_blob))
        return results

    def fetch_raw(self, folder: str, uid: int) -> bytes:
        conn = self._connect()
        conn.select(folder)
        status, rows = conn.uid("FETCH", str(uid), "(RFC822)")
        if status != "OK":
            raise CliError("message_not_found", f"Unable to fetch message UID {uid}.")
        for row in rows or []:
            if isinstance(row, tuple):
                return row[1]
        raise CliError("message_not_found", f"Message not found: {uid}")

    def append_sent(self, folder: str, raw_message: bytes) -> None:
        conn = self._connect()
        status, _ = conn.append(folder, None, None, raw_message)
        if status != "OK":
            raise CliError("sent_append_failed", f"Failed to save sent message to {folder}.")

    def set_seen(self, folder: str, uid: int, seen: bool = True) -> None:
        flag = "+FLAGS" if seen else "-FLAGS"
        self._connect().uid("STORE", str(uid), flag, r"(\Seen)")

    def set_flagged(self, folder: str, uid: int, flagged: bool = True) -> None:
        flag = "+FLAGS" if flagged else "-FLAGS"
        self._connect().uid("STORE", str(uid), flag, r"(\Flagged)")

    def move(self, folder: str, uid: int, target_folder: str) -> None:
        conn = self._connect()
        conn.select(folder)
        status, _ = conn.uid("MOVE", str(uid), target_folder)
        if status == "OK":
            return
        status, _ = conn.uid("COPY", str(uid), target_folder)
        if status != "OK":
            raise CliError("imap_move_failed", f"Unable to move message to {target_folder}.")
        conn.uid("STORE", str(uid), "+FLAGS", r"(\Deleted)")
        conn.expunge()


def _headers_to_row(folder: str, uid: int, header_blob: bytes, flags_blob: bytes = b"") -> dict[str, Any]:
    message = BytesParser(policy=policy.compat32).parsebytes(header_blob)
    from_ = _decode_header_value(message.get("From", ""))
    subject = _decode_header_value(message.get("Subject", ""))
    date = message.get("Date", "")
    try:
        iso_date = parsedate_to_datetime(date).isoformat() if date else ""
    except (TypeError, ValueError):
        iso_date = date
    return {
        "folder": folder,
        "uid": uid,
        "uidvalidity": 0,
        "subject": subject,
        "from": from_,
        "date": iso_date,
        "unread": b"\\Seen" not in flags_blob if flags_blob else False,
        "attachments_count": 0,
    }


def _decode_header_value(value: str) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeError, ValueError):
        return value


def _decode_imap_utf7(value: str) -> str:
    output: list[str] = []
    i = 0
    while i < len(value):
        if value[i] != "&":
            output.append(value[i])
            i += 1
            continue
        end = value.find("-", i)
        if end == -1:
            output.append(value[i:])
            break
        token = value[i + 1 : end]
        if token == "":
            output.append("&")
        else:
            try:
                data = token.replace(",", "/")
                data += "=" * ((4 - len(data) % 4) % 4)
                output.append(base64.b64decode(data).decode("utf-16-be"))
            except (ValueError, UnicodeError):
                output.append(value[i : end + 1])
        i = end + 1
    return "".join(output)
