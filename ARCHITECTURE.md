# Architecture

## Caller usage

The CLI loads validated JSON configuration and persistent history, then asks the engine to fetch due sources and regenerate static feeds:

```python
config = load_config(config_path)
storage = JSONStorage(data_path)
storage.load()
adapters = build_adapters()  # Composition happens in the CLI, not in core.
engine = AggregationEngine(config, storage, http_fetcher, output_dir, adapters=adapters)
summary = await engine.run(force=False)
```

Adapters never write storage or RSS files. The engine never interprets platform payloads.

## Public types and contracts

```python
class BaseAdapter(ABC):
    async def fetch(
        self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime
    ) -> list[Entry]: ...

class AggregationEngine:
    async def fetch(*, force: bool = True, now: datetime | None = None) -> FetchSummary: ...
    def generate() -> list[Path]: ...
    async def run(*, force: bool = False, now: datetime | None = None) -> RunSummary: ...

class JSONStorage:
    def load() -> None: ...
    def add_entries(entries: list[Entry], *, deduplicate: bool = True) -> tuple[int, int]: ...
    def mark_source_fetched(source_slug: str, at: datetime | None = None) -> None: ...
    def save() -> None: ...
```

`Entry` is the only item shape passed between the adapter boundary and core. `SourceConfig` contains platform-neutral source identity, URL, enablement, interval, and an optional external route template.

## Module ownership

| Module | Owns |
| --- | --- |
| `models/entry.py` | Validated platform and entry shapes |
| `core/config.py` | Source/settings validation and configuration errors |
| `core/normalizer.py` | Canonical URLs, stable IDs, text, dates, and media URL cleanup |
| `core/deduplicator.py` | ID and canonical URL duplicate policy |
| `core/storage.py` | JSON history, timestamps, and atomic replacement |
| `core/scheduler.py` | Per-source due selection |
| `core/engine.py` | Bounded concurrent fetches, failure isolation, storage updates, and orchestration |
| `core/feed_generator.py` | RSS grouping, sorting, limits, XML validation, and output files |
| `adapters/*.py` | Platform URL resolution and conversion of public feed/page responses into `Entry` |
| `main.py` | CLI, dependency setup, log formatting, and terminal summary |

## Invariants and failure behavior

- A platform adapter returns validated `Entry` values or raises. The engine catches failures per source and continues.
- Platform item IDs are namespaced by platform. Items without native IDs use SHA-256 of their canonical URL.
- Canonical URLs remove fragments and common tracking parameters. Deduplication checks both item ID and canonical URL.
- Source timestamps advance only after a successful fetch. Failed sources remain due for the next run.
- JSON writes use a same-directory temporary file, `fsync`, and atomic replace. GitHub Actions serializes publication and commits this file to the default branch.
- Feed output is RSS 2.0, sorted newest first, bounded by `max_entries_per_feed`, and parsed back as XML before it is written.
- Public HTTP calls have a timeout, bounded retries with exponential backoff, per-host pacing, and robots.txt checks. A denied rule or failed robots check withholds the request; HTTP 404/410 is treated as no published rules.
- X and TikTok adapters do not authenticate, scrape profile HTML, or bypass access controls. They require a public RSS/Atom URL or a user-configured route that returns RSS/Atom.
- Reddit ended public RSS support in November 2026; the adapter detects 404 and empty “Not Found” responses and reports that source as unavailable.

## Decisions

- JSON in the repository is the source of truth for Actions runs. Actions caches are intentionally not the source of truth because cache restore/save is not a transactional history store.
- `feedparser` handles the RSS/Atom variants; `feedgen` writes RSS 2.0. This keeps feed syntax edge cases out of platform adapters.
- Website HTML extraction is deliberately conservative: advertised RSS/Atom feeds are preferred; fallback only handles recognizable article blocks.
- Social profile routes are configurable inputs, not built-in promises. X commonly requires credentials in current RSSHub route documentation; TikTok routes are marked anti-crawler and may change. The project does not store credentials or apply challenge workarounds.
