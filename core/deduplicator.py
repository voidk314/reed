from __future__ import annotations

from collections.abc import Iterable

from core.normalizer import canonicalize_url
from models.entry import Entry


class Deduplicator:
    """Keep the first occurrence of an item ID or canonical URL."""

    @staticmethod
    def key(entry: Entry) -> tuple[str, str]:
        return entry.id, canonicalize_url(entry.url)

    def deduplicate(self, entries: Iterable[Entry]) -> tuple[list[Entry], int]:
        unique: list[Entry] = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()
        duplicates = 0
        for entry in entries:
            canonical_url = canonicalize_url(entry.url)
            if entry.id in seen_ids or canonical_url in seen_urls:
                duplicates += 1
                continue
            seen_ids.add(entry.id)
            seen_urls.add(canonical_url)
            unique.append(entry)
        return unique, duplicates
