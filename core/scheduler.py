from __future__ import annotations

from datetime import UTC, datetime, timedelta
from collections.abc import Iterable, Mapping

from core.config import SourceConfig


def due_sources(
    sources: Iterable[SourceConfig],
    last_fetched: Mapping[str, datetime],
    *,
    now: datetime | None = None,
) -> list[SourceConfig]:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    due: list[SourceConfig] = []
    for source in sources:
        if not source.enabled:
            continue
        previous = last_fetched.get(source.slug)
        if previous is None:
            due.append(source)
            continue
        if previous.tzinfo is None:
            previous = previous.replace(tzinfo=UTC)
        if current >= previous + timedelta(minutes=source.interval_minutes):
            due.append(source)
    return due
