from datetime import datetime

import feedparser
import httpx

from adapters.base import AdapterError, FeedAdapter, HTTPFetcher
from core.config import SourceConfig
from models.entry import Entry
from models.entry import Platform


class RedditAdapter(FeedAdapter):
    def __init__(self):
        super().__init__(Platform.REDDIT)

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        try:
            response = await http.get(source.url, check_robots=True)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {404, 410}:
                raise AdapterError(
                    f"{source.name}: Reddit ended public RSS support on 2026-11-13; no public subreddit/user feed replacement is available"
                ) from exc
            raise
        parsed = feedparser.parse(response.content)
        title = str(parsed.feed.get("title", "")).casefold()
        if not parsed.entries and "not found" in title:
            raise AdapterError(
                f"{source.name}: Reddit ended public RSS support on 2026-11-13; this endpoint returned an empty Not Found feed"
            )
        return self.parse_response(response, source, fetched_at=fetched_at)
