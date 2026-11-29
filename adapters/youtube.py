from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import httpx
from bs4 import BeautifulSoup

from adapters.base import AdapterError, FeedAdapter, HTTPFetcher
from core.config import SourceConfig
from core.normalizer import Normalizer
from models.entry import Entry, Platform

_CHANNEL_ID = re.compile(r"UC[\w-]{22}")


class YouTubeAdapter(FeedAdapter):
    def __init__(self, normalizer: Normalizer | None = None):
        super().__init__(Platform.YOUTUBE, normalizer)

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        feed_url = await self.resolve_feed_url(source, http)
        response = await http.get(feed_url, check_robots=True)
        return self.parse_response(response, source, fetched_at=fetched_at)

    async def resolve_feed_url(self, source: SourceConfig, http: HTTPFetcher) -> str:
        value = source.url
        if _CHANNEL_ID.fullmatch(value):
            return self._feed_url(value)
        parsed = urlsplit(value)
        query_id = parse_qs(parsed.query).get("channel_id", [None])[0]
        if query_id and _CHANNEL_ID.fullmatch(query_id):
            return value
        path_match = re.match(r"^/channel/(UC[\w-]{22})(?:/|$)", parsed.path)
        if path_match:
            return self._feed_url(path_match.group(1))
        if parsed.hostname and parsed.hostname.casefold().endswith("youtube.com"):
            page = await http.get(value, check_robots=True)
            channel_id = self._channel_id_from_html(page.text)
            if channel_id:
                return self._feed_url(channel_id)
        raise AdapterError(
            f"{source.name}: provide a YouTube channel ID, channel RSS URL, or a public channel page that exposes its channel ID"
        )

    @staticmethod
    def _feed_url(channel_id: str) -> str:
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"

    @staticmethod
    def _channel_id_from_html(html: str) -> str | None:
        soup = BeautifulSoup(html, "html.parser")
        meta = soup.select_one('meta[itemprop="channelId"][content]')
        if meta and _CHANNEL_ID.fullmatch(meta.get("content", "")):
            return meta["content"]
        canonical = soup.select_one('link[rel="canonical"][href]')
        if canonical:
            match = re.search(r"/channel/(UC[\w-]{22})(?:/|$)", canonical["href"])
            if match:
                return match.group(1)
        for pattern in (r'"channelId"\s*:\s*"(UC[\w-]{22})"', r'"externalId"\s*:\s*"(UC[\w-]{22})"'):
            match = re.search(pattern, html)
            if match:
                return match.group(1)
        return None
