from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
import re
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

_INVALID_XML_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


class Platform(StrEnum):
    WEBSITE = "website"
    YOUTUBE = "youtube"
    REDDIT = "reddit"
    GITHUB = "github"
    MEDIUM = "medium"
    SUBSTACK = "substack"
    X = "x"
    TIKTOK = "tiktok"


class Entry(BaseModel):
    """One source item in the engine's platform-neutral representation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=2048)
    source: str = Field(min_length=1, max_length=160)
    platform: Platform
    author: str = Field(default="", max_length=500)
    title: str = Field(min_length=1, max_length=2048)
    content: str = Field(default="", max_length=50_000)
    url: str = Field(min_length=1, max_length=4096)
    published_at: datetime
    fetched_at: datetime
    media_urls: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("id", "source", "author", "title", "content", mode="before")
    @classmethod
    def remove_xml_invalid_characters(cls, value: str) -> str:
        if isinstance(value, str):
            return _INVALID_XML_CHARACTERS.sub("", value)
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("entry URL must be an HTTP(S) URL")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("entry URL contains an invalid port") from exc
        return value

    @field_validator("published_at", "fetched_at")
    @classmethod
    def normalize_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @field_validator("media_urls")
    @classmethod
    def clean_media_urls(cls, values: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(url.strip() for url in values if url.strip()))
        for value in cleaned:
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("media URLs must use HTTP(S)")
        return cleaned
