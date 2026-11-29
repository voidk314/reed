from datetime import UTC, datetime
import json
import xml.etree.ElementTree as ET

import pytest

from core.config import AppConfig, SourceConfig, load_config
from core.deduplicator import Deduplicator
from core.feed_generator import FeedGeneratorService
from core.normalizer import Normalizer, canonicalize_url
from core.storage import JSONStorage
from models.entry import Entry, Platform


def source_config(**overrides) -> SourceConfig:
    values = {"name": "Example", "platform": "website", "url": "https://example.com"}
    values.update(overrides)
    return SourceConfig.model_validate(values)


def make_entry(item_id: str, url: str, *, published_at: datetime | None = None, content: str = "Hello") -> Entry:
    return Entry(
        id=item_id,
        source="Example",
        platform=Platform.WEBSITE,
        title=f"Item {item_id}",
        content=content,
        url=url,
        published_at=published_at or datetime(2025, 1, 1, tzinfo=UTC),
        fetched_at=datetime(2025, 1, 2, tzinfo=UTC),
    )


def test_normalizer_uses_platform_id_and_canonicalizes_url() -> None:
    source = source_config(platform="youtube")
    normalizer = Normalizer()
    first = normalizer.normalize(
        {
            "id": "vid-123",
            "title": "  A <b>title</b> ",
            "content": "<p>Some <em>HTML</em></p><img src=\"https://cdn.example/image.png\">",
            "url": "https://EXAMPLE.com/watch?v=1&utm_source=newsletter#fragment",
            "published_at": "2025-01-01T00:00:00Z",
        },
        source,
        fetched_at=datetime(2025, 1, 3, tzinfo=UTC),
    )
    second = normalizer.normalize(
        {"id": "vid-123", "title": "Other title", "url": "https://example.com/watch?v=1"},
        source,
    )

    assert first.id == "youtube:vid-123"
    assert second.id == first.id
    assert first.title == "A title"
    assert first.content == "Some HTML"
    assert first.url == "https://example.com/watch?v=1"
    assert first.media_urls == ["https://cdn.example/image.png"]
    assert first.published_at == datetime(2025, 1, 1, tzinfo=UTC)


def test_normalizer_uses_stable_url_hash_without_native_id() -> None:
    normalizer = Normalizer()
    source = source_config()
    entry_a = normalizer.normalize({"title": "Post", "url": "https://example.com/post?utm_medium=rss"}, source)
    entry_b = normalizer.normalize({"title": "Post", "url": "https://example.com/post"}, source)

    assert entry_a.id == entry_b.id
    assert entry_a.id.startswith("website:url:")
    assert canonicalize_url("https://example.com/post?gclid=123#top") == "https://example.com/post"


def test_normalizer_removes_xml_invalid_control_characters() -> None:
    entry = Normalizer().normalize(
        {"title": "Safe\x00 title", "content": "Body\x01 text", "url": "https://example.com/post"},
        source_config(),
    )
    assert entry.title == "Safe title"
    assert entry.content == "Body text"


def test_deduplicator_detects_same_id_or_canonical_url() -> None:
    items = [
        make_entry("one", "https://example.com/a?utm_campaign=x"),
        make_entry("two", "https://example.com/a"),
        make_entry("one", "https://example.com/b"),
        make_entry("three", "https://example.com/c"),
    ]

    unique, duplicate_count = Deduplicator().deduplicate(items)

    assert [item.id for item in unique] == ["one", "three"]
    assert duplicate_count == 2


def test_storage_persists_entries_and_source_timestamps(tmp_path) -> None:
    path = tmp_path / "data" / "entries.json"
    storage = JSONStorage(path)
    storage.load()
    timestamp = datetime(2025, 1, 2, tzinfo=UTC)
    storage.mark_source_fetched("example", timestamp)
    assert storage.add_entries([make_entry("one", "https://example.com/a")]) == (1, 0)
    assert storage.add_entries([make_entry("two", "https://example.com/a?utm_source=x")]) == (0, 1)
    storage.save()

    restored = JSONStorage(path)
    restored.load()
    assert [entry.id for entry in restored.entries] == ["one"]
    assert restored.last_fetched == {"example": timestamp}
    assert json.loads(path.read_text())['version'] == JSONStorage.VERSION


def test_invalid_config_reports_field_and_source_name_collisions(tmp_path) -> None:
    path = tmp_path / "sources.json"
    path.write_text('{"sources":[{"name":"Bad","platform":"reddit","url":"file:///etc/passwd"}]}')
    with pytest.raises(ValueError, match="sources.0.url"):
        load_config(path)

    with pytest.raises(ValueError, match="unique feed slugs"):
        AppConfig.model_validate(
            {
                "sources": [
                    {"name": "Same Name", "platform": "website", "url": "https://a.example"},
                    {"name": "Same-Name", "platform": "website", "url": "https://b.example"},
                ]
            }
        )


def test_config_rejects_embedded_credentials() -> None:
    with pytest.raises(ValueError, match="credentials must not be embedded"):
        source_config(url="https://reader:password@example.com/feed.xml")
    with pytest.raises(ValueError, match="credential-like query parameter"):
        source_config(url="https://example.com/feed.xml?access_token=secret")


def test_feed_generation_emits_valid_rss_with_stable_guid_and_date(tmp_path) -> None:
    entries = [
        make_entry("older", "https://example.com/old", published_at=datetime(2024, 1, 1, tzinfo=UTC)),
        make_entry("newer", "https://example.com/new", published_at=datetime(2025, 1, 1, tzinfo=UTC), content="News & updates"),
    ]
    sources = [source_config()]
    generator = FeedGeneratorService(tmp_path / "feeds", max_entries=1, public_base_url="https://reader.example")
    paths = generator.generate(entries, sources)
    all_feed = tmp_path / "feeds" / "all.xml"
    root = ET.parse(all_feed).getroot()

    assert {path.name for path in paths} == {
        "all.xml", "youtube.xml", "reddit.xml", "github.xml", "x.xml", "tiktok.xml", "websites.xml", "source-example.xml"
    }
    assert root.tag == "rss"
    assert root.attrib["version"] == "2.0"
    items = root.findall("./channel/item")
    assert len(items) == 1
    assert items[0].findtext("guid") == "newer"
    assert items[0].findtext("title") == "Item newer"
    assert items[0].findtext("description") == (
        '<p>News &amp; updates</p>'
        '<p><small><a href="https://example.com/new">Read the original at Example</a></small></p>'
    )
    assert items[0].findtext("pubDate")
    assert root.findtext("./channel/lastBuildDate")
    atom_link = root.find("./channel/{http://www.w3.org/2005/Atom}link[@rel='self']")
    assert atom_link is not None
    assert root.findtext("./channel/link") == "https://reader.example"

