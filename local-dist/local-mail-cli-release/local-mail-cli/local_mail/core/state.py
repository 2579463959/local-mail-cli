from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import config_home
from .errors import CliError


class LastResultStore:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or config_home()
        self.path = self.home / "last_result.json"

    def save(self, account: str, items: list[dict[str, Any]]) -> dict[str, Any]:
        indexed: list[dict[str, Any]] = []
        for idx, item in enumerate(items, start=1):
            row = dict(item)
            row["index"] = idx
            indexed.append(row)
        payload = {
            "created_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "account": account,
            "items": indexed,
        }
        self.home.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            raise CliError("last_result_missing", "No last-result is available.", "Run mail search --json first.")
        return json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, index: int) -> dict[str, Any]:
        data = self.load()
        for item in data.get("items", []):
            if int(item.get("index", -1)) == index:
                result = dict(item)
                result["account"] = data["account"]
                return result
        raise CliError("message_not_found", f"No message at last-result index {index}.", "Run mail search again.")

    def update_item(self, index: int, updates: dict[str, Any]) -> dict[str, Any]:
        data = self.load()
        for item in data.get("items", []):
            if int(item.get("index", -1)) == index:
                item.update(updates)
                self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                result = dict(item)
                result["account"] = data["account"]
                return result
        raise CliError("message_not_found", f"No message at last-result index {index}.", "Run mail search again.")
