from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from adapters.base import BaseAdapter, HTTPFetcher
from core.config import AppConfig, Settings, SourceConfig
from core.engine import AggregationEngine
from core.scheduler import due_sources
from core.storage import JSONStorage
from models.entry import Entry, Platform


class StaticAdapter(BaseAdapter):
    def __init__(self, platform: Platform, *, entries: list[Entry] | None = None, fail: bool = False):
        self.platform = platform
        self.entries = entries or []
        self.fail = fail

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        if self.fail:
            raise RuntimeError("mock upstream unavailable")
        return self.entries


def make_entry(source_name: str, platform: Platform, entry_id: str, url: str) -> Entry:
    return Entry(
        id=entry_id,
        source=source_name,
        platform=platform,
        title="Sample",
        content="Body",
        url=url,
        published_at=datetime(2025, 1, 1, tzinfo=UTC),
        fetched_at=datetime(2025, 1, 2, tzinfo=UTC),
    )


def test_engine_isolates_source_errors_deduplicates_and_persists(tmp_path) -> None:
    first = SourceConfig(name="Good reddit", platform="reddit", url="https://reddit.example/feed.rss")
    second = SourceConfig(name="Duplicate website", platform="website", url="https://news.example/feed")
    third = SourceConfig(name="Broken github", platform="github", url="https://github.com/example.atom")
    config = AppConfig(sources=[first, second, third], settings=Settings(min_request_interval_seconds=0))
    item = make_entry(first.name, Platform.REDDIT, "post-1", "https://story.example/a?utm_source=reddit")
    duplicate = make_entry(second.name, Platform.WEBSITE, "article-9", "https://story.example/a")
    adapters = {
        Platform.REDDIT: StaticAdapter(Platform.REDDIT, entries=[item]),
        Platform.WEBSITE: StaticAdapter(Platform.WEBSITE, entries=[duplicate]),
        Platform.GITHUB: StaticAdapter(Platform.GITHUB, fail=True),
    }

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
            storage = JSONStorage(tmp_path / "entries.json")
            storage.load()
            engine = AggregationEngine(
                config,
                storage,
                HTTPFetcher(client, config.settings),
                tmp_path / "feeds",
                adapters=adapters,
            )
            summary = await engine.fetch(force=True, now=datetime(2025, 2, 1, tzinfo=UTC))
            return summary, storage

    summary, storage = asyncio.run(exercise())

    assert summary.entries_discovered == 2
    assert summary.new_entries == 1
    assert summary.duplicates_skipped == 1
    assert [result.source_name for result in summary.failed_sources] == [third.name]
    assert len(storage.entries) == 1
    assert "good-reddit" in storage.last_fetched
    assert "duplicate-website" in storage.last_fetched
    assert "broken-github" not in storage.last_fetched
    assert (tmp_path / "entries.json").exists()


def test_scheduler_uses_per_source_interval_and_enabled_flag() -> None:
    now = datetime(2025, 2, 1, 12, tzinfo=UTC)
    sources = [
        SourceConfig(name="Due", platform="reddit", url="https://reddit.example/feed", interval_minutes=30),
        SourceConfig(name="Not due", platform="github", url="https://github.example/feed", interval_minutes=60),
        SourceConfig(name="Disabled", platform="website", url="https://site.example", enabled=False),
    ]
    last_fetched = {
        "due": now - timedelta(minutes=30),
        "not-due": now - timedelta(minutes=20),
    }

    assert [source.name for source in due_sources(sources, last_fetched, now=now)] == ["Due"]

