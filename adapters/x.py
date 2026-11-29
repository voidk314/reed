from __future__ import annotations

from datetime import datetime
from urllib.parse import quote, urlsplit

import httpx

from adapters.base import AdapterError, FeedAdapter, HTTPFetcher
from core.config import SourceConfig
from models.entry import Entry, Platform


class XAdapter(FeedAdapter):
    """Reads an existing X RSS route; it does not authenticate or scrape X."""

    def __init__(self):
        super().__init__(Platform.X)

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        url = self._route_url(source)
        try:
            response = await http.get(url, check_robots=True)
            return self.parse_response(response, source, fetched_at=fetched_at)
        except (AdapterError, httpx.HTTPError) as exc:
            if source.route_template:
                raise AdapterError(
                    f"{source.name}: configured X route did not return RSS/Atom; X routes can require authentication and may stop working: {exc}"
                ) from exc
            raise AdapterError(
                f"{source.name}: X has no dependable unauthenticated feed endpoint; configure a compatible route_template or direct RSS/Atom URL"
            ) from exc

    @staticmethod
    def _route_url(source: SourceConfig) -> str:
        if not source.route_template:
            return source.url
        parts = [part for part in urlsplit(source.url).path.split("/") if part]
        username = (parts[0] if parts else "").removeprefix("@").strip()
        handle = f"@{username}" if username else ""
        return source.route_template.format(url=quote(source.url, safe=""), username=username, handle=handle)
