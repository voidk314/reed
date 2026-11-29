from __future__ import annotations

import json
import re
from pathlib import Path
from string import Formatter
from urllib.parse import parse_qsl, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from models.entry import Platform

_YOUTUBE_CHANNEL_ID = re.compile(r"UC[\w-]{22}")
_ALLOWED_ROUTE_FIELDS = {"url", "username", "handle"}
_CREDENTIAL_PARAMETERS = {
    "access_token", "api_key", "apikey", "auth", "authorization", "client_secret", "cookie",
    "password", "pass", "secret", "session", "token",
}


def _reject_embedded_credentials(value: str) -> None:
    parsed = urlsplit(value)
    if parsed.username or parsed.password:
        raise ValueError("credentials must not be embedded in source URLs")
    sensitive = sorted(
        {
            key.casefold()
            for key, _ in parse_qsl(parsed.query)
            if key.casefold() in _CREDENTIAL_PARAMETERS
            or key.casefold().endswith(("_token", "_secret"))
        }
    )
    if sensitive:
        raise ValueError(f"credential-like query parameter(s) are not allowed: {', '.join(sensitive)}")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug or "source"


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=160)
    platform: Platform
    url: str = Field(min_length=1)
    enabled: bool = True
    interval_minutes: int = Field(default=30, ge=1, le=525_600)
    route_template: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if any(ord(char) < 32 and char not in "\t\n\r" for char in value):
            raise ValueError("source name contains XML-invalid control characters")
        return value

    @field_validator("url")
    @classmethod
    def validate_source_url(cls, value: str, info) -> str:
        if info.data.get("platform") == Platform.YOUTUBE and _YOUTUBE_CHANNEL_ID.fullmatch(value):
            return value
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("must be an HTTP(S) URL (or a YouTube UC… channel ID)")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("URL contains an invalid port") from exc
        _reject_embedded_credentials(value)
        return value

    @field_validator("route_template")
    @classmethod
    def validate_route_template(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            fields = {field for _, field, _, _ in Formatter().parse(value) if field is not None}
        except ValueError as exc:
            raise ValueError(f"invalid route template: {exc}") from exc
        unknown = fields - _ALLOWED_ROUTE_FIELDS
        if unknown:
            raise ValueError(f"unsupported route template placeholder(s): {', '.join(sorted(unknown))}")
        if not value.startswith(("https://", "http://")):
            raise ValueError("route_template must be an HTTP(S) URL")
        if not urlsplit(value).hostname:
            raise ValueError("route_template must include a host name")
        _reject_embedded_credentials(value)
        return value

    @property
    def slug(self) -> str:
        return slugify(self.name)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    max_entries_per_feed: int = Field(default=500, ge=1, le=100_000)
    request_timeout: float = Field(default=20.0, gt=0, le=300)
    user_agent: str = Field(default="PersonalRSS/1.0 (+self-hosted RSS reader)", min_length=3, max_length=300)
    deduplicate: bool = True
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=60)
    min_request_interval_seconds: float = Field(default=1.0, ge=0, le=60)
    max_parallel_sources: int = Field(default=5, ge=1, le=100)
    respect_robots_txt: bool = True
    public_base_url: str | None = None

    @field_validator("public_base_url")
    @classmethod
    def validate_public_base_url(cls, value: str | None) -> str | None:
        if value is None or not value:
            return None
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("public_base_url must be an HTTP(S) URL")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("public_base_url contains an invalid port") from exc
        _reject_embedded_credentials(value)
        return value.rstrip("/")


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[SourceConfig] = Field(default_factory=list)
    settings: Settings = Field(default_factory=Settings)

    @model_validator(mode="after")
    def validate_source_slugs(self) -> AppConfig:
        slugs = [source.slug for source in self.sources]
        repeated = sorted({slug for slug in slugs if slugs.count(slug) > 1})
        if repeated:
            raise ValueError(f"source names must have unique feed slugs; duplicates: {', '.join(repeated)}")
        return self


def load_config(path: Path) -> AppConfig:
    """Read and validate source configuration with actionable errors."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Configuration file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path} at line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc
    try:
        return AppConfig.model_validate(raw)
    except ValidationError as exc:
        details = []
        for error in exc.errors(include_url=False):
            location = ".".join(str(part) for part in error["loc"]) or "configuration"
            details.append(f"{location}: {error['msg']}")
        raise ValueError("Invalid source configuration:\n- " + "\n- ".join(details)) from exc
