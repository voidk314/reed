from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from adapters.base import BaseAdapter, HTTPFetcher
from core.config import AppConfig, SourceConfig
from core.feed_generator import FeedGeneratorService
from core.scheduler import due_sources
from core.storage import JSONStorage
from models.entry import Entry, Platform

logger = logging.getLogger(__name__)


@dataclass
class SourceOutcome:
    source_name: str
    source_slug: str
    discovered: int = 0
    error: str | None = None


@dataclass
class FetchSummary:
    sources_processed: list[SourceOutcome] = field(default_factory=list)
    entries_discovered: int = 0
    new_entries: int = 0
    duplicates_skipped: int = 0

    @property
    def failed_sources(self) -> list[SourceOutcome]:
        return [outcome for outcome in self.sources_processed if outcome.error]


@dataclass
class RunSummary:
    fetch: FetchSummary
    generated_paths: list[Path]


class AggregationEngine:
    """Orchestrates adapters, storage, scheduling, and feed generation."""

    def __init__(
        self,
        config: AppConfig,
        storage: JSONStorage,
        http: HTTPFetcher,
        output_dir: Path,
        *,
        adapters: dict[Platform, BaseAdapter],
    ):
        self.config = config
        self.storage = storage
        self.http = http
        self.output_dir = output_dir
        self.adapters = adapters

    async def fetch(
        self,
        *,
        force: bool = True,
        now: datetime | None = None,
        sources: list[SourceConfig] | None = None,
    ) -> FetchSummary:
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        candidates = sources if sources is not None else self.config.sources
        candidates = [source for source in candidates if source.enabled]
        if not force:
            candidates = due_sources(candidates, self.storage.last_fetched, now=current)

        semaphore = asyncio.Semaphore(self.config.settings.max_parallel_sources)

        async def fetch_one(source: SourceConfig) -> tuple[SourceOutcome, list[Entry]]:
            async with semaphore:
                try:
                    adapter = self.adapters[source.platform]
                    entries = await adapter.fetch(source, self.http, fetched_at=current)
                    return SourceOutcome(source_name=source.name, source_slug=source.slug, discovered=len(entries)), entries
                except Exception as exc:
                    logger.exception(
                        "Source fetch failed: %s",
                        exc,
                        extra={"source": source.name, "platform": source.platform.value},
                    )
                    return SourceOutcome(source_name=source.name, source_slug=source.slug, error=str(exc)), []

        results = await asyncio.gather(*(fetch_one(source) for source in candidates))
        summary = FetchSummary()
        incoming: list[Entry] = []
        for outcome, entries in results:
            summary.sources_processed.append(outcome)
            if not outcome.error:
                self.storage.mark_source_fetched(outcome.source_slug, current)
            summary.entries_discovered += len(entries)
            incoming.extend(entries)

        added, duplicates = self.storage.add_entries(incoming, deduplicate=self.config.settings.deduplicate)
        summary.new_entries = added
        summary.duplicates_skipped = duplicates
        if candidates:
            self.storage.save()
        logger.info(
            "Fetch completed: %d sources, %d discovered, %d new, %d duplicates, %d failed",
            len(candidates), summary.entries_discovered, summary.new_entries, summary.duplicates_skipped,
            len(summary.failed_sources),
            extra={
                "sources_processed": len(candidates),
                "entries_discovered": summary.entries_discovered,
                "new_entries": summary.new_entries,
                "duplicates_skipped": summary.duplicates_skipped,
                "failed_sources": len(summary.failed_sources),
            },
        )
        return summary

    def generate(self) -> list[Path]:
        generator = FeedGeneratorService(
            self.output_dir,
            max_entries=self.config.settings.max_entries_per_feed,
            public_base_url=self.config.settings.public_base_url,
        )
        paths = generator.generate(self.storage.entries, self.config.sources)
        for path in paths:
            logger.info("Generated feed %s", path, extra={"feed_path": str(path)})
        return paths

    async def run(self, *, force: bool = False, now: datetime | None = None) -> RunSummary:
        fetch_summary = await self.fetch(force=force, now=now)
        return RunSummary(fetch=fetch_summary, generated_paths=self.generate())
