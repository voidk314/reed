from __future__ import annotations

import hashlib
from calendar import timegm
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import struct_time
from typing import Any, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from core.config import SourceConfig
from models.entry import Entry, Platform

_TRACKING_PARAMETERS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref_src", "ref_url"}


def canonicalize_url(value: str) -> str:
    value = value.strip()
    parsed = urlsplit(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("entry URL must be an HTTP(S) URL")
    host = parsed.hostname.casefold()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parsed.port
    if port and not ((parsed.scheme.lower() == "http" and port == 80) or (parsed.scheme.lower() == "https" and port == 443)):
        host = f"{host}:{port}"
    query = [
        (key, val)
        for key, val in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in _TRACKING_PARAMETERS
    ]
    query.sort()
    return urlunsplit((parsed.scheme.lower(), host, parsed.path or "/", urlencode(query, doseq=True), ""))


def _plain_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(_plain_text(item) for item in value)
    if isinstance(value, Mapping):
        return _plain_text(value.get("value") or value.get("content") or "")
    return BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True)


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if isinstance(value, struct_time):
        return datetime.fromtimestamp(timegm(value), tz=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


class Normalizer:
    def normalize(
        self,
        raw: Mapping[str, Any],
        source: SourceConfig,
        *,
        fetched_at: datetime | None = None,
        platform: Platform | None = None,
    ) -> Entry:
        fetched = parse_datetime(fetched_at) or datetime.now(UTC)
        url_value = str(raw.get("url") or raw.get("link") or "").strip()
        if not url_value and str(raw.get("id") or "").startswith(("http://", "https://")):
            url_value = str(raw["id"])
        url = canonicalize_url(url_value)
        native_id = str(raw.get("id") or raw.get("guid") or "").strip()
        platform_value = platform or source.platform
        if native_id:
            stable_id = f"{platform_value.value}:{native_id}"
        else:
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
            stable_id = f"{platform_value.value}:url:{digest}"

        content = raw.get("content") or raw.get("summary") or raw.get("description") or ""
        media_values: list[str] = [str(value) for value in (raw.get("media_urls") or []) if value]
        soup = BeautifulSoup(str(content), "html.parser")
        media_values.extend(
            node.get("src")
            for node in soup.select("img[src], video[src], source[src]")
            if node.get("src")
        )
        media_urls: list[str] = []
        for media_url in media_values:
            try:
                media_urls.append(canonicalize_url(media_url))
            except ValueError:
                continue

        published = parse_datetime(raw.get("published_at") or raw.get("published") or raw.get("updated")) or fetched
        title = _plain_text(raw.get("title")) or url
        author = _plain_text(raw.get("author"))
        return Entry(
            id=stable_id,
            source=source.name,
            platform=platform_value,
            author=author,
            title=title,
            content=_plain_text(content),
            url=url,
            published_at=published,
            fetched_at=fetched,
            media_urls=media_urls,
        )
