from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections import defaultdict
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import feedparser
import httpx

from core.config import Settings, SourceConfig
from core.normalizer import Normalizer
from models.entry import Entry, Platform

logger = logging.getLogger(__name__)


class AdapterError(RuntimeError):
    """An expected source or adapter failure that can be isolated per source."""


class RobotsDenied(AdapterError):
    pass


class HTTPFetcher:
    """Shared retry, host pacing, and robots policy around an async HTTP client."""

    RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}

    def __init__(
        self,
        client: httpx.AsyncClient,
        settings: Settings,
        *,
        sleep=asyncio.sleep,
    ):
        self.client = client
        self.settings = settings
        self._sleep = sleep
        self._host_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_request_at: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}

    async def get(self, url: str, *, check_robots: bool = False) -> httpx.Response:
        if check_robots and self.settings.respect_robots_txt:
            await self._ensure_allowed(url)
        last_error: Exception | None = None
        for attempt in range(self.settings.max_retries + 1):
            try:
                response = await self._paced_get(url)
            except httpx.RequestError as exc:
                last_error = exc
                if attempt >= self.settings.max_retries:
                    raise
                await self._sleep(self._backoff(attempt))
                continue
            if response.status_code in self.RETRYABLE_STATUS and attempt < self.settings.max_retries:
                await self._sleep(self._retry_after(response) or self._backoff(attempt))
                continue
            response.raise_for_status()
            return response
        assert last_error is not None
        raise last_error

    def _backoff(self, attempt: int) -> float:
        return min(30.0, self.settings.retry_backoff_seconds * (2**attempt))

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        value = response.headers.get("Retry-After", "").strip()
        if not value:
            return None
        try:
            return min(60.0, max(0.0, float(value)))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                return min(60.0, max(0.0, (retry_at - datetime.now(UTC)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                return None

    async def _paced_get(self, url: str) -> httpx.Response:
        parsed = urlsplit(url)
        host = parsed.netloc.casefold()
        async with self._host_locks[host]:
            loop = asyncio.get_running_loop()
            last_at = self._last_request_at.get(host)
            if last_at is not None:
                wait = self.settings.min_request_interval_seconds - (loop.time() - last_at)
                if wait > 0:
                    await self._sleep(wait)
            response = await self.client.get(url)
            self._last_request_at[host] = loop.time()
            return response

    async def _ensure_allowed(self, url: str) -> None:
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            robots_url = f"{origin}/robots.txt"
            try:
                response = await self._paced_get(robots_url)
            except httpx.RequestError as exc:
                raise AdapterError(f"robots.txt could not be checked for {origin}; request withheld") from exc
            else:
                if response.status_code in {404, 410}:
                    self._robots[origin] = None
                elif not 200 <= response.status_code < 300:
                    raise AdapterError(f"robots.txt returned HTTP {response.status_code} from {origin}; request withheld")
                else:
                    parser = RobotFileParser()
                    parser.set_url(robots_url)
                    parser.parse(response.text.splitlines())
                    self._robots[origin] = parser
        parser = self._robots[origin]
        user_agent = self.settings.user_agent.split("/", 1)[0]
        if parser is not None and not parser.can_fetch(user_agent, url):
            raise RobotsDenied(f"robots.txt disallows fetching {url}")


class BaseAdapter(ABC):
    platform: Platform

    @abstractmethod
    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        """Fetch and normalize one source; errors are isolated by the engine."""


class FeedAdapter(BaseAdapter):
    """Parse an RSS or Atom URL and normalize its entries."""

    def __init__(self, platform: Platform, normalizer: Normalizer | None = None):
        self.platform = platform
        self.normalizer = normalizer or Normalizer()

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        response = await http.get(source.url, check_robots=True)
        return self.parse_response(response, source, fetched_at=fetched_at)

    def parse_response(self, response: httpx.Response, source: SourceConfig, *, fetched_at: datetime) -> list[Entry]:
        parsed = feedparser.parse(response.content)
        if not parsed.version:
            raise AdapterError(f"{source.name}: response from {response.url} is not a recognizable RSS or Atom feed")
        entries: list[Entry] = []
        skipped = 0
        for item in parsed.entries:
            # Prefer the publisher's concise summary when it exists. Full-content
            # fields are often entire articles and make reader previews unwieldy.
            content: Any = item.get("summary") or item.get("description") or item.get("content") or ""
            author = (item.get("author_detail") or {}).get("name") or item.get("author") or ""
            media_urls: list[str] = []
            for media in item.get("media_content", []) + item.get("media_thumbnail", []):
                if media.get("url"):
                    media_urls.append(media["url"])
            for enclosure in item.get("enclosures", []):
                if enclosure.get("href"):
                    media_urls.append(enclosure["href"])
            raw = {
                "id": item.get("id") or item.get("guid"),
                "title": item.get("title"),
                "content": content,
                "url": item.get("link") or item.get("id") or item.get("guid"),
                "published_at": item.get("published_parsed") or item.get("updated_parsed")
                or item.get("published") or item.get("updated"),
                "author": author,
                "media_urls": media_urls,
            }
            try:
                entries.append(self.normalizer.normalize(raw, source, fetched_at=fetched_at, platform=self.platform))
            except (ValueError, TypeError) as exc:
                skipped += 1
                logger.warning("Skipping invalid item from %s: %s", source.name, exc)
        if skipped:
            logger.info("Skipped %d invalid feed item(s) from %s", skipped, source.name)
        return entries
