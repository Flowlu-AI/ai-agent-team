"""The shared channel. Everything one agent says to another goes through here and is logged."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Message:
    sender: str
    recipient: str
    kind: str
    text: str
    at: str


class MessageBus:
    def __init__(self, log_path: Path, on_message: Callable[[Message], None] | None = None):
        self.messages: list[Message] = []
        self._log_path = log_path
        self._on_message = on_message

    def post(self, sender: str, recipient: str, kind: str, text: str) -> None:
        message = Message(sender, recipient, kind, text, datetime.now(UTC).isoformat())
        self.messages.append(message)
        with self._log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(asdict(message)) + "\n")
        if self._on_message:
            self._on_message(message)
