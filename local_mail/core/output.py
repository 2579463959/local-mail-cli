from __future__ import annotations

import json
from typing import Any

import click


def emit_json(payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
    click.get_binary_stream("stdout").write(text.encode("utf-8"))


def emit_payload(payload: dict[str, Any], json_output: bool, human: str | None = None) -> None:
    if json_output:
        emit_json(payload)
    elif human is not None:
        click.echo(human)
    else:
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
