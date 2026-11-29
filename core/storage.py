from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from core.deduplicator import Deduplicator
from models.entry import Entry


class StorageError(RuntimeError):
    pass


class JSONStorage:
    """Small atomic JSON store for history and per-source fetch timestamps."""

    VERSION = 1

    def __init__(self, path: Path):
        self.path = path
        self.entries: list[Entry] = []
        self.last_fetched: dict[str, datetime] = {}
        self._deduplicator = Deduplicator()

    def load(self) -> None:
        if not self.path.exists():
            self.entries = []
            self.last_fetched = {}
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise StorageError(f"Invalid storage in {self.path}: top-level JSON value must be an object")
            if payload.get("version") != self.VERSION:
                raise StorageError(f"Unsupported storage version in {self.path}; expected {self.VERSION}")
            stored_entries = payload.get("entries", [])
            stored_timestamps = payload.get("last_fetched", {})
            if not isinstance(stored_entries, list) or not isinstance(stored_timestamps, dict):
                raise StorageError(f"Invalid storage in {self.path}: entries must be a list and last_fetched an object")
            self.entries = [Entry.model_validate(item) for item in stored_entries]
            self.last_fetched = {
                str(key): self._parse_timestamp(value, key)
                for key, value in stored_timestamps.items()
            }
        except StorageError:
            raise
        except (OSError, json.JSONDecodeError, TypeError, ValueError, AttributeError) as exc:
            raise StorageError(f"Could not load RSS storage {self.path}: {exc}") from exc

        self.entries, _ = self._deduplicator.deduplicate(self.entries)

    @staticmethod
    def _parse_timestamp(value: object, source_slug: object) -> datetime:
        if not isinstance(value, str):
            raise StorageError(f"Invalid last_fetched timestamp for source {source_slug!r}; expected an ISO date string")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)

    def add_entries(self, entries: list[Entry], *, deduplicate: bool = True) -> tuple[int, int]:
        if not deduplicate:
            self.entries.extend(entries)
            return len(entries), 0
        combined, duplicates = self._deduplicator.deduplicate([*self.entries, *entries])
        added = max(0, len(combined) - len(self.entries))
        self.entries = combined
        return added, duplicates

    def mark_source_fetched(self, source_slug: str, at: datetime | None = None) -> None:
        timestamp = at or datetime.now(UTC)
        self.last_fetched[source_slug] = timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp.astimezone(UTC)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.VERSION,
            "entries": [entry.model_dump(mode="json") for entry in self.entries],
            "last_fetched": {key: value.isoformat() for key, value in sorted(self.last_fetched.items())},
        }
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, prefix=f".{self.path.name}.", delete=False
            ) as handle:
                temp_path = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        except OSError as exc:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            raise StorageError(f"Could not save RSS storage {self.path}: {exc}") from exc
