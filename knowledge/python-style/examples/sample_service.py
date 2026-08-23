"""Tiny reference module: copy these conventions for new Python in this project."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MAX_ENTRIES = 500


class ServiceError(Exception):
    """Raised when an operation cannot be completed safely."""


@dataclass
class Store:
    """In-memory key/value store with a JSON persistence path."""

    path: Path
    entries: dict[str, str] = field(default_factory=dict)

    def load(self) -> "Store":
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ServiceError(f"{self.path}: expected a JSON object")
            self.entries = {str(k): str(v) for k, v in raw.items()}
        return self

    def save(self) -> Path:
        if len(self.entries) > MAX_ENTRIES:
            raise ServiceError(
                f"store has {len(self.entries)} entries (max {MAX_ENTRIES})"
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.entries, indent=2), encoding="utf-8")
        return self.path

    def get(self, key: str, default: str | None = None) -> str | None:
        """Return the value for `key`, or `default` when missing."""
        return self.entries.get(key, default)
