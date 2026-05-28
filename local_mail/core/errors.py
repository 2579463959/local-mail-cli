from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class CliError(Exception):
    code: str
    message: str
    suggestion: str | None = None
    recoverable: bool = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "recoverable": self.recoverable,
        }
        if self.suggestion:
            payload["suggestion"] = self.suggestion
        return payload


def error_payload(error: CliError) -> dict[str, Any]:
    return {"ok": False, "error": error.to_dict()}
