from __future__ import annotations

from datetime import UTC, datetime
import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

from feedgen.feed import FeedGenerator

from core.config import SourceConfig
from models.entry import Entry

PLATFORM_FEEDS = ("youtube", "reddit", "github", "x", "tiktok")
FEED_TITLES = {
    "all": "Personal RSS — All Sources",
    "websites": "Websites & Learning",
    "youtube": "YouTube",
    "reddit": "Reddit",
    "github": "GitHub",
    "x": "X",
    "tiktok": "TikTok",
}
MAX_PREVIEW_CHARACTERS = 700


def feed_groups(entries: list[Entry]) -> dict[str, list[Entry]]:
    groups: dict[str, list[Entry]] = {"all": list(entries)}
    groups.update({name: [] for name in (*PLATFORM_FEEDS, "websites")})
    for entry in entries:
        platform = entry.platform.value
        if platform in PLATFORM_FEEDS:
            groups[platform].append(entry)
        if platform in {"website", "medium", "substack"}:
            groups["websites"].append(entry)
    return groups


class FeedGeneratorService:
    def __init__(self, output_dir: Path, *, max_entries: int = 500, public_base_url: str | None = None):
        self.output_dir = output_dir
        self.max_entries = max_entries
        self.public_base_url = public_base_url.rstrip("/") if public_base_url else None

    def generate(self, entries: list[Entry], sources: list[SourceConfig] | None = None) -> list[Path]:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        groups = feed_groups(entries)
        paths: list[Path] = []
        for feed_name, grouped_entries in groups.items():
            path = self.output_dir / f"{feed_name}.xml"
            self._write_feed(path, FEED_TITLES.get(feed_name, feed_name.replace("-", " ").title()), grouped_entries)
            paths.append(path)

        if sources:
            for source in sources:
                if not source.enabled:
                    continue
                matching = [entry for entry in entries if entry.source == source.name]
                filename = f"source-{source.slug}.xml"
                path = self.output_dir / filename
                self._write_feed(path, source.name, matching)
                paths.append(path)
        expected_paths = set(paths)
        for old_path in self.output_dir.glob("*.xml"):
            if old_path not in expected_paths:
                old_path.unlink()
        return paths

    def _write_feed(self, path: Path, title: str, entries: list[Entry]) -> None:
        feed_url = f"{self.public_base_url}/feeds/{quote(path.name)}" if self.public_base_url else None
        channel_link = self.public_base_url or (entries[0].url if entries else "https://github.com/")
        ordered = sorted(entries, key=lambda item: (item.published_at, item.fetched_at), reverse=True)[: self.max_entries]

        feed = FeedGenerator()
        feed.id(feed_url or channel_link)
        feed.title(title)
        if feed_url:
            feed.link(href=feed_url, rel="self")
        feed.link(href=channel_link, rel="alternate")
        feed_origin = {
            "Personal RSS — All Sources": "all enabled sources",
            "Websites & Learning": "your subscribed websites and learning publications",
        }.get(title, title)
        feed.description(f"Recent posts from {feed_origin}, with short previews and links to the original publications.")
        feed.language("en")
        feed.ttl(30)
        feed.updated(datetime.now(UTC))
        for item in ordered:
            rss_item = feed.add_entry()
            rss_item.id(item.id)
            rss_item.guid(item.id, permalink=False)
            rss_item.title(item.title)
            rss_item.link(href=item.url)
            preview = _preview_paragraphs(item.content)
            description = "".join(f"<p>{html.escape(paragraph, quote=False)}</p>" for paragraph in preview)
            if not description:
                description = "<p>No preview is available for this item.</p>"
            item_url = html.escape(item.url, quote=True)
            source_name = html.escape(item.source, quote=False)
            attribution = f'<a href="{item_url}">Read the original at {source_name}</a>'
            if item.author:
                attribution += f" · By {html.escape(item.author, quote=False)}"
            description += f"<p><small>{attribution}</small></p>"
            rss_item.description(description)
            rss_item.pubDate(item.published_at)

        xml_bytes = feed.rss_str(pretty=True)
        try:
            ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            raise ValueError(f"Generated invalid RSS XML for {path}: {exc}") from exc
        path.write_bytes(xml_bytes)


def _preview_paragraphs(content: str) -> list[str]:
    """Return a compact, readable plain-text preview for RSS readers."""
    paragraphs = [
        re.sub(r"\s+", " ", part).strip()
        for part in re.split(r"\n\s*\n+", content.strip())
    ]
    paragraphs = [paragraph for paragraph in paragraphs if paragraph]
    if not paragraphs:
        return []

    flattened = " ".join(paragraphs)
    if len(flattened) <= MAX_PREVIEW_CHARACTERS:
        return paragraphs

    excerpt = flattened[:MAX_PREVIEW_CHARACTERS]
    sentence_end = max(
        (match.end() for match in re.finditer(r"[.!?](?:[\"'’”)]*)?(?=\s|$)", excerpt)),
        default=0,
    )
    if sentence_end >= MAX_PREVIEW_CHARACTERS * 0.55:
        excerpt = excerpt[:sentence_end].rstrip()
    else:
        excerpt = excerpt.rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return [excerpt]
