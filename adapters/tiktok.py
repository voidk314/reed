from __future__ import annotations

from datetime import datetime
from urllib.parse import quote, urlsplit

import httpx

from adapters.base import AdapterError, FeedAdapter, HTTPFetcher
from core.config import SourceConfig
from models.entry import Entry, Platform


class TikTokAdapter(FeedAdapter):
    """Reads direct RSS or a configured public route; it does not bypass access controls."""

    def __init__(self):
        super().__init__(Platform.TIKTOK)

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        url = self._route_url(source)
        try:
            response = await http.get(url, check_robots=True)
            return self.parse_response(response, source, fetched_at=fetched_at)
        except (AdapterError, httpx.HTTPError) as exc:
            if source.route_template:
                raise AdapterError(
                    f"{source.name}: configured TikTok route did not return RSS/Atom; public profile extraction may be blocked or change: {exc}"
                ) from exc
            raise AdapterError(
                f"{source.name}: TikTok does not provide a dependable native profile feed; configure a compatible route_template or direct RSS/Atom URL"
            ) from exc

    @staticmethod
    def _route_url(source: SourceConfig) -> str:
        if not source.route_template:
            return source.url
        parts = [part for part in urlsplit(source.url).path.split("/") if part]
        handle = parts[0] if parts else ""
        username = handle.removeprefix("@").strip()
        return source.route_template.format(url=quote(source.url, safe=""), username=username, handle=handle)
