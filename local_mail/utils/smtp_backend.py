from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Any

from local_mail.core.errors import CliError


class SmtpBackend:
    def __init__(self, account: dict[str, Any]) -> None:
        self.account = account
        self.smtp_config = account["smtp"]

    def _connect(self):
        try:
            if self.smtp_config.get("ssl", True):
                conn = smtplib.SMTP_SSL(self.smtp_config["host"], int(self.smtp_config.get("port", 465)))
            else:
                conn = smtplib.SMTP(self.smtp_config["host"], int(self.smtp_config.get("port", 587)))
                if self.smtp_config.get("starttls", True):
                    conn.starttls()
            conn.login(self.smtp_config["username"], self.smtp_config["password"])
        except smtplib.SMTPException as exc:
            raise CliError("smtp_auth_failed", f"SMTP login failed: {exc}", "Check SMTP credentials.") from exc
        except OSError as exc:
            raise CliError("smtp_connection_failed", f"SMTP connection failed: {exc}") from exc
        return conn

    def test(self) -> dict[str, bool]:
        conn = self._connect()
        conn.quit()
        return {"ok": True}

    def send_message(self, message: EmailMessage) -> None:
        conn = self._connect()
        try:
            conn.send_message(message)
        except smtplib.SMTPException as exc:
            raise CliError("smtp_send_failed", f"SMTP send failed: {exc}") from exc
        finally:
            conn.quit()
