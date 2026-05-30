from __future__ import annotations

import base64
from datetime import date
import imaplib
import re
import socket
import time
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from typing import Any

from local_mail.core.errors import CliError


IMAP_TIMEOUT_ERRORS = (TimeoutError, socket.timeout)
DEFAULT_IMAP_TIMEOUT_SECONDS = 20
FETCH_UID_RE = re.compile(rb"\bUID\s+(\d+)")
SEARCH_FETCH_ITEMS = "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] FLAGS BODYSTRUCTURE)"


class ImapBackend:
    def __init__(self, account: dict[str, Any]) -> None:
        self.account = account
        self.imap_config = account["imap"]
        self._conn: imaplib.IMAP4 | None = None

    def _connect(self) -> imaplib.IMAP4:
        if self._conn:
            return self._conn
        timeout = self._timeout_seconds()
        try:
            if self.imap_config.get("ssl", True):
                conn: imaplib.IMAP4 = _open_imap_connection(
                    imaplib.IMAP4_SSL,
                    self.imap_config["host"],
                    int(self.imap_config.get("port", 993)),
                    timeout,
                )
            else:
                conn = _open_imap_connection(
                    imaplib.IMAP4,
                    self.imap_config["host"],
                    int(self.imap_config.get("port", 143)),
                    timeout,
                )
            _set_socket_timeout(conn, timeout)
            conn.login(self.imap_config["username"], self.imap_config["password"])
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_auth_failed", f"IMAP login failed: {exc}", "Check account credentials.") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP connection timed out after {timeout:g} seconds: {exc}") from exc
        except OSError as exc:
            raise CliError("imap_connection_failed", f"IMAP connection failed: {exc}") from exc
        self._conn = conn
        return conn

    def _timeout_seconds(self) -> float:
        return float(self.imap_config.get("timeout_seconds") or self.imap_config.get("timeout") or DEFAULT_IMAP_TIMEOUT_SECONDS)

    def _search_timeout_seconds(self) -> float:
        return float(self.imap_config.get("search_timeout_seconds") or self._timeout_seconds())

    def _select_folder(self, conn: imaplib.IMAP4, folder: str, error_code: str) -> None:
        try:
            status, _ = conn.select(_quote_mailbox(folder))
        except imaplib.IMAP4.error as exc:
            raise CliError(error_code, f"Unable to select folder {folder}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP SELECT timed out for folder {folder}: {exc}") from exc
        if status != "OK":
            raise CliError(error_code, f"Unable to select folder {folder}.")

    def _use_client_side_subject_search(self) -> bool:
        values = [
            str(self.account.get("provider", "")),
            str(self.account.get("email", "")),
            str(self.imap_config.get("host", "")),
            str(self.imap_config.get("username", "")),
        ]
        if str(self.imap_config.get("subject_search", "")).lower() == "client":
            return True
        return any("qq.com" in value.lower() or value.lower() == "qq" for value in values)

    def test(self) -> dict[str, bool]:
        self._connect()
        return {"ok": True}

    def list_folders(self) -> list[str]:
        conn = self._connect()
        try:
            status, rows = conn.list()
        except imaplib.IMAP4.error as exc:
            raise CliError("folder_missing", f"Unable to list IMAP folders: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP LIST timed out: {exc}") from exc
        if status != "OK":
            raise CliError("folder_missing", "Unable to list IMAP folders.")
        folders: list[str] = []
        for row in rows or []:
            text = row.decode(errors="replace")
            folder = text.split(' "/" ')[-1].strip('"')
            folders.append(_decode_imap_utf7(folder))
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
        search_timeout = self._search_timeout_seconds()
        deadline = time.monotonic() + search_timeout
        self._select_folder(conn, folder, "imap_search_failed")
        base_criteria: list[str] = []
        client_filters: dict[str, str] = {}
        if filters.get("unread"):
            base_criteria.append("UNSEEN")
        since = _normalize_since(filters.get("since"))
        if since:
            base_criteria.extend(["SINCE", since])
        if filters.get("from_addr"):
            from_addr = str(filters["from_addr"])
            client_filters["from"] = from_addr
            if _server_safe_search_text(from_addr):
                base_criteria.extend(["FROM", _quote_search_text(from_addr)])
        criteria = list(base_criteria)
        server_subject = False
        if filters.get("subject"):
            subject = str(filters["subject"])
            client_filters["subject"] = subject
            if _server_safe_search_text(subject) and not self._use_client_side_subject_search():
                criteria.extend(["SUBJECT", _quote_search_text(subject)])
                server_subject = True
        if not criteria:
            criteria = ["ALL"]
        rows = self._search_uids(conn, criteria)
        uids = (rows[0] or b"").split()
        fallback_used = False
        if not uids and server_subject:
            fallback_criteria = base_criteria or ["ALL"]
            rows = self._search_uids(conn, fallback_criteria)
            uids = (rows[0] or b"").split()
            fallback_used = True
        limit = int(filters.get("limit") or 20)
        scan_limit = int(filters.get("scan_limit") or self.imap_config.get("client_search_scan_limit") or 200)
        results: list[dict[str, Any]] = []
        use_batch_client_filter = bool(client_filters.get("subject")) and (self._use_client_side_subject_search() or fallback_used)
        if use_batch_client_filter:
            uid_values = [uid.decode() for uid in reversed(uids)][:scan_limit]
            if uid_values:
                if time.monotonic() > deadline:
                    raise CliError("imap_timeout", f"IMAP search timed out after {search_timeout:g} seconds.")
                fetch_rows = self._fetch_headers(conn, uid_values, search_timeout)
                if time.monotonic() > deadline:
                    raise CliError("imap_timeout", f"IMAP search timed out after {search_timeout:g} seconds.")
                for fallback_uid, header_blob, metadata_blob in _iter_fetch_messages(fetch_rows or [], uid_values):
                    uid = _uid_from_fetch_metadata(metadata_blob) or int(fallback_uid)
                    row = _headers_to_row(folder, uid, header_blob, metadata_blob)
                    if _matches_client_filters(row, client_filters):
                        results.append(row)
                    if len(results) >= limit:
                        break
            return results
        scanned = 0
        for uid_bytes in reversed(uids):
            if time.monotonic() > deadline:
                raise CliError("imap_timeout", f"IMAP search timed out after {search_timeout:g} seconds.")
            scanned += 1
            uid = uid_bytes.decode()
            try:
                status, fetch_rows = conn.uid("FETCH", uid, SEARCH_FETCH_ITEMS)
            except imaplib.IMAP4.error as exc:
                raise CliError("imap_search_failed", f"Unable to fetch search result UID {uid}: {exc}") from exc
            except IMAP_TIMEOUT_ERRORS as exc:
                raise CliError("imap_timeout", f"IMAP fetch timed out for search result UID {uid}: {exc}") from exc
            if status != "OK" or not fetch_rows:
                continue
            messages = _iter_fetch_messages(fetch_rows, [uid])
            if not messages:
                continue
            _fallback_uid, header_blob, metadata_blob = messages[0]
            row = _headers_to_row(folder, int(uid), header_blob, metadata_blob)
            if _matches_client_filters(row, client_filters):
                results.append(row)
            if len(results) >= limit:
                break
            if client_filters and scanned >= scan_limit:
                break
        return results

    def _search_uids(self, conn: imaplib.IMAP4, criteria: list[str]):
        try:
            status, rows = conn.uid("SEARCH", None, *criteria)
        except (imaplib.IMAP4.error, UnicodeEncodeError) as exc:
            raise CliError("imap_search_failed", f"IMAP search failed: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP search timed out: {exc}") from exc
        if status != "OK":
            raise CliError("imap_search_failed", "IMAP search failed.")
        return rows

    def _fetch_headers(self, conn: imaplib.IMAP4, uid_values: list[str], search_timeout: float):
        try:
            status, fetch_rows = conn.uid("FETCH", ",".join(uid_values), SEARCH_FETCH_ITEMS)
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_search_failed", f"Unable to fetch search results: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP batched fetch timed out after {search_timeout:g} seconds: {exc}") from exc
        if status != "OK":
            raise CliError("imap_search_failed", "Unable to fetch search results.")
        return fetch_rows

    def fetch_raw(self, folder: str, uid: int) -> bytes:
        conn = self._connect()
        try:
            self._select_folder(conn, folder, "message_not_found")
            status, rows = conn.uid("FETCH", str(uid), "(RFC822)")
        except imaplib.IMAP4.error as exc:
            raise CliError("message_not_found", f"Unable to fetch message UID {uid}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP fetch timed out for message UID {uid}: {exc}") from exc
        if status != "OK":
            raise CliError("message_not_found", f"Unable to fetch message UID {uid}.")
        for row in rows or []:
            if isinstance(row, tuple):
                return row[1]
        raise CliError("message_not_found", f"Message not found: {uid}")

    def append_sent(self, folder: str, raw_message: bytes) -> None:
        conn = self._connect()
        try:
            status, _ = conn.append(_quote_mailbox(folder), None, None, raw_message)
        except imaplib.IMAP4.error as exc:
            raise CliError("sent_append_failed", f"Failed to save sent message to {folder}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP append to {folder} timed out: {exc}") from exc
        if status != "OK":
            raise CliError("sent_append_failed", f"Failed to save sent message to {folder}.")

    def message_id_exists(self, folder: str, message_id: str) -> bool:
        conn = self._connect()
        try:
            self._select_folder(conn, folder, "imap_search_failed")
            status, rows = conn.uid("SEARCH", None, "HEADER", "Message-ID", _quote_search_text(message_id))
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_search_failed", f"Unable to search sent folder {folder}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP sent-folder search timed out for {folder}: {exc}") from exc
        if status != "OK":
            raise CliError("imap_search_failed", f"Unable to search sent folder {folder}.")
        return bool((rows[0] or b"").split())

    def set_seen(self, folder: str, uid: int, seen: bool = True) -> None:
        flag = "+FLAGS" if seen else "-FLAGS"
        conn = self._connect()
        try:
            self._select_folder(conn, folder, "imap_flag_failed")
            status, _ = conn.uid("STORE", str(uid), flag, r"(\Seen)")
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_flag_failed", f"Unable to update seen state for message UID {uid}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP flag update timed out for message UID {uid}: {exc}") from exc
        if status != "OK":
            raise CliError("imap_flag_failed", f"Unable to update seen state for message UID {uid}.")

    def set_flagged(self, folder: str, uid: int, flagged: bool = True) -> None:
        flag = "+FLAGS" if flagged else "-FLAGS"
        conn = self._connect()
        try:
            self._select_folder(conn, folder, "imap_flag_failed")
            status, _ = conn.uid("STORE", str(uid), flag, r"(\Flagged)")
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_flag_failed", f"Unable to update flagged state for message UID {uid}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP flag update timed out for message UID {uid}: {exc}") from exc
        if status != "OK":
            raise CliError("imap_flag_failed", f"Unable to update flagged state for message UID {uid}.")

    def delete_permanent(self, folder: str, uid: int) -> None:
        conn = self._connect()
        try:
            self._select_folder(conn, folder, "imap_delete_failed")
            status, _ = conn.uid("STORE", str(uid), "+FLAGS", r"(\Deleted)")
            if status != "OK":
                raise CliError("imap_delete_failed", f"Unable to mark message UID {uid} as deleted.")
            status, _ = conn.uid("EXPUNGE", str(uid))
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_delete_failed", f"Unable to permanently delete message UID {uid}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP permanent delete timed out for message UID {uid}: {exc}") from exc
        if status != "OK":
            raise CliError("imap_delete_failed", f"Unable to permanently delete message UID {uid}; UID EXPUNGE is not supported.")

    def move(self, folder: str, uid: int, target_folder: str) -> None:
        conn = self._connect()
        target_arg = _quote_mailbox(target_folder)
        try:
            self._select_folder(conn, folder, "imap_move_failed")
            status, _ = conn.uid("MOVE", str(uid), target_arg)
            if status == "OK":
                return
            status, _ = conn.uid("COPY", str(uid), target_arg)
            if status != "OK":
                raise CliError("imap_move_failed", f"Unable to move message to {target_folder}.")
            conn.uid("STORE", str(uid), "+FLAGS", r"(\Deleted)")
            conn.expunge()
        except imaplib.IMAP4.error as exc:
            raise CliError("imap_move_failed", f"Unable to move message to {target_folder}: {exc}") from exc
        except IMAP_TIMEOUT_ERRORS as exc:
            raise CliError("imap_timeout", f"IMAP move timed out for message UID {uid}: {exc}") from exc


def _headers_to_row(folder: str, uid: int, header_blob: bytes, flags_blob: bytes = b"") -> dict[str, Any]:
    message = BytesParser(policy=policy.compat32).parsebytes(header_blob)
    from_ = _decode_header_value(message.get("From", ""))
    subject = _decode_header_value(message.get("Subject", ""))
    date = message.get("Date", "")
    try:
        iso_date = parsedate_to_datetime(date).isoformat() if date else ""
    except (TypeError, ValueError):
        iso_date = date
    normalized_flags = flags_blob.lower()
    return {
        "folder": folder,
        "uid": uid,
        "uidvalidity": 0,
        "subject": subject,
        "from": from_,
        "date": iso_date,
        "unread": b"\\seen" not in normalized_flags if flags_blob else False,
        "flagged": b"\\flagged" in normalized_flags if flags_blob else False,
        "attachments_count": _attachment_count_from_fetch_metadata(flags_blob),
    }


def _iter_fetch_messages(fetch_rows: list[Any], fallback_uids: list[str]) -> list[tuple[str, bytes, bytes]]:
    messages: list[tuple[str, bytes, bytes]] = []
    metadata_parts: list[bytes] = []
    header_blob = b""
    tuple_index = 0
    fallback_uid = "0"

    def flush() -> None:
        nonlocal header_blob, metadata_parts, fallback_uid
        if header_blob:
            messages.append((fallback_uid, header_blob, b" ".join(metadata_parts)))
            metadata_parts = []
        header_blob = b""

    for item in fetch_rows:
        if isinstance(item, tuple):
            if _is_header_fetch_tuple(item[0], item[1]):
                flush()
                fallback_uid = fallback_uids[tuple_index] if tuple_index < len(fallback_uids) else "0"
                tuple_index += 1
                metadata_parts.append(item[0])
                header_blob = item[1]
            else:
                metadata_parts.extend([item[0], item[1]])
        elif isinstance(item, bytes):
            metadata_parts.append(item)
    flush()
    return messages


def _is_header_fetch_tuple(metadata: bytes, payload: bytes) -> bool:
    if _is_header_fetch_metadata(metadata):
        return True
    normalized = metadata.upper()
    if b"BODYSTRUCTURE" in normalized or b"ATTACHMENT" in normalized or b"FILENAME" in normalized:
        return False
    return _looks_like_header_blob(payload)


def _is_header_fetch_metadata(metadata: bytes) -> bool:
    normalized = metadata.upper()
    return b"BODY[HEADER" in normalized or b"BODY.PEEK[HEADER" in normalized or b"RFC822.HEADER" in normalized


def _looks_like_header_blob(payload: bytes) -> bool:
    return b":" in payload and (b"\n" in payload or b"\r" in payload)


def _attachment_count_from_fetch_metadata(metadata_blob: bytes) -> int | None:
    if b"bodystructure" not in metadata_blob.lower():
        return None
    attachment_count = _count_imap_atom(metadata_blob, b"attachment")
    if attachment_count:
        return attachment_count
    filename_count = len(re.findall(rb'(?i)(?<![A-Z0-9_*.-])"?filename\*?"?\s+', metadata_blob))
    if filename_count:
        return filename_count
    name_count = len(re.findall(rb'(?i)(?<![A-Z0-9_*.-])"?name"?\s+', metadata_blob))
    return name_count


def _count_imap_atom(value: bytes, atom: bytes) -> int:
    pattern = rb'(?i)(?<![A-Z0-9_*.-])"?' + re.escape(atom) + rb'"?(?![A-Z0-9_*.-])'
    return len(re.findall(pattern, value))


def _normalize_since(value: Any) -> str | None:
    if not value:
        return None
    if str(value).lower() == "today":
        return date.today().strftime("%d-%b-%Y")
    return str(value)


def _open_imap_connection(factory, host: str, port: int, timeout: float) -> imaplib.IMAP4:
    try:
        return factory(host, port, timeout=timeout)
    except TypeError:
        return factory(host, port)


def _set_socket_timeout(conn: imaplib.IMAP4, timeout: float) -> None:
    sock = getattr(conn, "sock", None)
    if sock and hasattr(sock, "settimeout"):
        sock.settimeout(timeout)


def _server_safe_search_text(value: str) -> bool:
    try:
        value.encode("ascii")
    except UnicodeEncodeError:
        return False
    return True


def _quote_search_text(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _matches_client_filters(row: dict[str, Any], filters: dict[str, str]) -> bool:
    subject = filters.get("subject")
    if subject and subject.casefold() not in str(row.get("subject", "")).casefold():
        return False
    from_addr = filters.get("from")
    if from_addr and from_addr.casefold() not in str(row.get("from", "")).casefold():
        return False
    return True


def _quote_mailbox(folder: str) -> str:
    encoded = folder if _looks_like_modified_utf7(folder) else _encode_imap_utf7(folder)
    if encoded == folder and "&" not in encoded and not any(char.isspace() or char in {'"', "\\", "(", ")", "{", "}"} for char in encoded):
        return encoded
    return '"' + encoded.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _uid_from_fetch_metadata(metadata: bytes) -> int | None:
    match = FETCH_UID_RE.search(metadata)
    if not match:
        return None
    return int(match.group(1))


def _looks_like_modified_utf7(value: str) -> bool:
    return bool(re.search(r"&(?:[A-Za-z0-9+,]+|-)-", value))


def _encode_imap_utf7(value: str) -> str:
    output: list[str] = []
    buffer: list[str] = []

    def flush_buffer() -> None:
        if not buffer:
            return
        data = "".join(buffer).encode("utf-16-be")
        token = base64.b64encode(data).decode("ascii").rstrip("=").replace("/", ",")
        output.append(f"&{token}-")
        buffer.clear()

    for char in value:
        codepoint = ord(char)
        if 0x20 <= codepoint <= 0x7E:
            flush_buffer()
            output.append("&-" if char == "&" else char)
        else:
            buffer.append(char)
    flush_buffer()
    return "".join(output)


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
