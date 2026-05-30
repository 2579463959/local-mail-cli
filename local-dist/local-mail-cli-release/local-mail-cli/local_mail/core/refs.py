from __future__ import annotations


def display_message(row: dict) -> str:
    unread = "Unread" if row.get("unread") else "Read"
    attachments = row.get("attachments_count", 0)
    attachment_label = f"{attachments} attachment" if attachments == 1 else f"{attachments} attachments"
    return f"{row.get('index')}. {row.get('from')} | {row.get('date', '')} | {row.get('subject')} | {unread} | {attachment_label}"
