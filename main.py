from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from adapters.base import HTTPFetcher
from adapters.factory import build_adapters
from core.config import AppConfig, load_config
from core.engine import AggregationEngine, FetchSummary
from core.feed_generator import FeedGeneratorService
from core.storage import JSONStorage, StorageError

PROJECT_DIR = Path(__file__).resolve().parent


class JSONLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in (
            "source", "platform", "feed_path", "sources_processed", "entries_discovered", "new_entries",
            "duplicates_skipped", "failed_sources",
        ):
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONLogFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Collect public feeds and generate static RSS 2.0 feeds.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("fetch", "generate", "run", "list", "test"):
        subparser = commands.add_parser(command)
        subparser.add_argument("--config", type=Path, default=PROJECT_DIR / "config" / "sources.json")
        subparser.add_argument("--data", type=Path, default=PROJECT_DIR / "data" / "entries.json")
        subparser.add_argument("--output", type=Path, default=PROJECT_DIR / "public" / "feeds")
        if command == "run":
            subparser.add_argument("--force", action="store_true", help="Fetch all enabled sources, ignoring intervals.")
    return parser


def _with_environment_base_url(config: AppConfig) -> AppConfig:
    base_url = os.environ.get("RSS_BASE_URL", "").strip()
    if not base_url:
        return config
    settings_data = config.settings.model_dump()
    settings_data["public_base_url"] = base_url
    settings = type(config.settings).model_validate(settings_data)
    return config.model_copy(update={"settings": settings})


async def _run_network_command(config: AppConfig, storage: JSONStorage, args: argparse.Namespace) -> FetchSummary:
    settings = config.settings
    timeout = httpx.Timeout(settings.request_timeout)
    limits = httpx.Limits(
        max_connections=settings.max_parallel_sources * 2,
        max_keepalive_connections=settings.max_parallel_sources,
    )
    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        follow_redirects=True,
        headers={"User-Agent": settings.user_agent},
    ) as client:
        http = HTTPFetcher(client, settings)
        engine = AggregationEngine(config, storage, http, args.output, adapters=build_adapters())
        if args.command == "fetch":
            return await engine.fetch(force=True)
        summary = await engine.run(force=args.force)
        _print_summary(summary.fetch, summary.generated_paths)
        return summary.fetch


def _print_summary(summary: FetchSummary, generated_paths: list[Path] | None = None) -> None:
    print(f"Sources processed: {len(summary.sources_processed)}")
    for outcome in summary.sources_processed:
        if outcome.error:
            print(f"  FAILED {outcome.source_name}: {outcome.error}")
        else:
            print(f"  {outcome.source_name}: {outcome.discovered} item(s)")
    print(f"Entries discovered: {summary.entries_discovered}")
    print(f"New entries stored: {summary.new_entries}")
    print(f"Duplicate entries skipped: {summary.duplicates_skipped}")
    print(f"Failed sources: {len(summary.failed_sources)}")
    if generated_paths is not None:
        print("Generated feed paths:")
        for path in generated_paths:
            print(f"  {path}")


def _run_tests() -> int:
    result = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=PROJECT_DIR, check=False)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    configure_logging()
    started = time.perf_counter()
    try:
        if args.command == "test":
            return _run_tests()
        config = _with_environment_base_url(load_config(args.config))
        if args.command == "list":
            print(f"Configured sources: {len(config.sources)}")
            for source in config.sources:
                state = "enabled" if source.enabled else "disabled"
                print(f"  {source.name} [{source.platform.value}, {state}, every {source.interval_minutes} min]")
            return 0

        storage = JSONStorage(args.data)
        storage.load()
        if args.command == "generate":
            generator = FeedGeneratorService(
                args.output,
                max_entries=config.settings.max_entries_per_feed,
                public_base_url=config.settings.public_base_url,
            )
            paths = generator.generate(storage.entries, config.sources)
            print("Generated feed paths:")
            for path in paths:
                print(f"  {path}")
            return 0

        summary = asyncio.run(_run_network_command(config, storage, args))
        if args.command == "fetch":
            _print_summary(summary)
        return 0
    except (ValueError, StorageError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        print(f"Total execution time: {time.perf_counter() - started:.2f}s")


if __name__ == "__main__":
    raise SystemExit(main())
