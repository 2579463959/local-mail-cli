from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from local_mail.core.config import config_home
from local_mail.core.errors import CliError


class DraftStore:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or config_home()
        self.path = self.home / "drafts"

    def _path(self, draft_id: str) -> Path:
        return self.path / f"{draft_id}.json"

    def create(self, payload: dict[str, Any]) -> str:
        self.path.mkdir(parents=True, exist_ok=True)
        draft_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        data = dict(payload)
        data.update({"draft_id": draft_id, "status": "draft", "created_at": datetime.now().isoformat()})
        self._path(draft_id).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return draft_id

    def load(self, draft_id: str) -> dict[str, Any]:
        path = self._path(draft_id)
        if not path.exists():
            raise CliError("draft_missing", f"Draft not found: {draft_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def list_drafts(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        drafts = [json.loads(path.read_text(encoding="utf-8")) for path in self.path.glob("*.json")]
        return sorted(drafts, key=lambda item: item.get("created_at", ""))

    def save(self, draft_id: str, payload: dict[str, Any]) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        self._path(draft_id).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def ensure_sendable(self, draft_id: str) -> None:
        draft = self.load(draft_id)
        if draft.get("status") == "sent":
            raise CliError("draft_already_sent", f"Draft has already been sent: {draft_id}")

    def mark_sent(self, draft_id: str) -> None:
        draft = self.load(draft_id)
        draft["status"] = "sent"
        draft["sent_at"] = datetime.now().isoformat()
        self.save(draft_id, draft)
