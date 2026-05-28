from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from .errors import CliError


CONFIG_ENV = "LOCAL_MAIL_HOME"


def config_home() -> Path:
    override = os.getenv(CONFIG_ENV)
    if override:
        return Path(override)
    return Path.home() / ".local-mail-cli"


def default_limits() -> dict[str, int]:
    return {
        "max_attachment_download_mb": 100,
        "max_single_send_attachment_mb": 25,
        "max_total_send_attachment_mb": 50,
    }


class ConfigStore:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or config_home()
        self.config_path = self.home / "config.json"

    def load(self) -> dict[str, Any]:
        if not self.config_path.exists():
            raise CliError(
                "config_missing",
                f"Config file not found: {self.config_path}",
                "Run account add first.",
            )
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CliError("config_invalid", f"Invalid config JSON: {exc}") from exc
        data.setdefault("limits", default_limits())
        data.setdefault("accounts", {})
        return data

    def save(self, data: dict[str, Any]) -> None:
        data = copy.deepcopy(data)
        data.setdefault("limits", default_limits())
        data.setdefault("accounts", {})
        self.home.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def redacted(self, data: dict[str, Any]) -> dict[str, Any]:
        redacted = copy.deepcopy(data)
        for account in redacted.get("accounts", {}).values():
            for section in ("imap", "smtp"):
                if account.get(section, {}).get("password"):
                    account[section]["password"] = "******"
        return redacted


def get_account(config: dict[str, Any], account_name: str | None = None) -> tuple[str, dict[str, Any]]:
    name = account_name or config.get("default_account")
    if not name:
        raise CliError("account_missing", "No account specified and no default_account configured.")
    try:
        return name, config["accounts"][name]
    except KeyError as exc:
        raise CliError("account_missing", f"Account not found: {name}") from exc


def folder_for(account: dict[str, Any], role: str) -> str:
    folder = account.get("folders", {}).get(role)
    if not folder:
        raise CliError("folder_missing", f"Folder role is not configured: {role}", f"Run folder set --role {role}.")
    return folder
