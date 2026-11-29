from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from adapters.base import AdapterError, FeedAdapter, HTTPFetcher, RobotsDenied
from adapters.github import GitHubAdapter
from adapters.medium import MediumAdapter
from adapters.reddit import RedditAdapter
from adapters.substack import SubstackAdapter
from adapters.tiktok import TikTokAdapter
from adapters.website import WebsiteAdapter
from adapters.x import XAdapter
from adapters.youtube import YouTubeAdapter
from core.config import Settings, SourceConfig

RSS = b"""<?xml version='1.0'?>
<rss version='2.0'><channel><title>Sample</title><link>https://feed.example</link><description>Sample</description>
<item><guid>item-1</guid><title>Example &amp; news</title><link>https://posts.example/1?utm_source=feed</link>
<description><![CDATA[<p>Body text</p>]]></description><pubDate>Wed, 01 Jan 2025 00:00:00 GMT</pubDate>
<author>author@example.com (A. Writer)</author><enclosure url='https://cdn.example/pic.jpg' type='image/jpeg'/></item>
</channel></rss>"""
ATOM = b"""<?xml version='1.0' encoding='utf-8'?>
<feed xmlns='http://www.w3.org/2005/Atom'><title>Sample Atom</title>
<id>https://github.com/owner/repository/commits/main</id>
<entry><id>tag:github.com,2008:Grit::Commit/abcdef</id><title>Commit title</title>
<link rel='alternate' href='https://github.com/owner/repository/commit/abcdef'/>
<updated>2025-01-10T10:00:00Z</updated><content type='html'>&lt;p&gt;Commit body&lt;/p&gt;</content></entry></feed>"""


def source(platform: str, url: str, **extra) -> SourceConfig:
    return SourceConfig.model_validate({"name": f"Example {platform}", "platform": platform, "url": url, **extra})


async def call_adapter(adapter, configured_source: SourceConfig, handler):
    settings = Settings(max_retries=0, min_request_interval_seconds=0, respect_robots_txt=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        http = HTTPFetcher(client, settings, sleep=lambda _: asyncio.sleep(0))
        return await adapter.fetch(configured_source, http, fetched_at=datetime(2025, 2, 1, tzinfo=UTC))


@pytest.mark.parametrize(
    ("adapter", "platform"),
    [
        (RedditAdapter(), "reddit"),
        (GitHubAdapter(), "github"),
        (MediumAdapter(), "medium"),
        (SubstackAdapter(), "substack"),
    ],
)
def test_native_feed_adapters_normalize_rss(adapter, platform) -> None:
    def handler(request):
        return httpx.Response(200, content=RSS, headers={"Content-Type": "application/rss+xml"})

    entries = asyncio.run(call_adapter(adapter, source(platform, f"https://feeds.example/{platform}.xml"), handler))

    assert len(entries) == 1
    assert entries[0].platform.value == platform
    assert entries[0].id == f"{platform}:item-1"
    assert entries[0].title == "Example & news"
    assert entries[0].content == "Body text"
    assert entries[0].url == "https://posts.example/1"
    assert entries[0].media_urls == ["https://cdn.example/pic.jpg"]
    assert entries[0].author == "A. Writer"


def test_reddit_adapter_reports_official_rss_shutdown_on_404() -> None:
    def handler(request):
        return httpx.Response(404, text="Not Found", request=request)

    with pytest.raises(AdapterError, match="Reddit ended public RSS support on 2026-11-13"):
        asyncio.run(call_adapter(RedditAdapter(), source("reddit", "https://www.reddit.com/r/example/.rss"), handler))


def test_reddit_adapter_detects_empty_not_found_feed() -> None:
    body = b"<rss version='2.0'><channel><title>Not Found</title></channel></rss>"

    def handler(request):
        return httpx.Response(200, content=body, request=request)

    with pytest.raises(AdapterError, match="empty Not Found feed"):
        asyncio.run(call_adapter(RedditAdapter(), source("reddit", "https://www.reddit.com/r/example/.rss"), handler))


def test_youtube_channel_id_and_feed_url_resolution() -> None:
    adapter = YouTubeAdapter()
    configured_source = source("youtube", "UC1234567890123456789012")
    resolved = asyncio.run(adapter.resolve_feed_url(configured_source, None))
    assert resolved == "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890123456789012"

    direct = source("youtube", "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890123456789012")
    assert asyncio.run(adapter.resolve_feed_url(direct, None)) == direct.url


def test_youtube_adapter_discovers_channel_id_from_public_page() -> None:
    adapter = YouTubeAdapter()
    html_source = source("youtube", "https://www.youtube.com/@example")
    html = '<html><meta itemprop="channelId" content="UC1234567890123456789012"></html>'

    async def resolve():
        settings = Settings(max_retries=0, min_request_interval_seconds=0, respect_robots_txt=False)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=html))) as client:
            return await adapter.resolve_feed_url(html_source, HTTPFetcher(client, settings))

    assert asyncio.run(resolve()) == "https://www.youtube.com/feeds/videos.xml?channel_id=UC1234567890123456789012"


def test_youtube_adapter_fetches_channel_atom_feed() -> None:
    configured_source = source("youtube", "UC1234567890123456789012")
    entries = asyncio.run(call_adapter(YouTubeAdapter(), configured_source, lambda request: httpx.Response(200, content=ATOM)))
    assert len(entries) == 1
    assert entries[0].platform.value == "youtube"
    assert entries[0].id == "youtube:tag:github.com,2008:Grit::Commit/abcdef"
    assert entries[0].url == "https://github.com/owner/repository/commit/abcdef"
    assert entries[0].content == "Commit body"


def test_github_adapter_parses_public_repository_atom_feed() -> None:
    entries = asyncio.run(
        call_adapter(
            GitHubAdapter(),
            source("github", "https://github.com/owner/repository/commits/main.atom"),
            lambda request: httpx.Response(200, content=ATOM),
        )
    )
    assert entries[0].title == "Commit title"
    assert entries[0].platform.value == "github"


def test_website_discovers_and_parses_advertised_feed() -> None:
    page = b'<html><head><link rel="alternate" type="application/rss+xml" href="/rss.xml"></head></html>'

    def handler(request):
        if request.url.path == "/news":
            return httpx.Response(200, content=page, headers={"Content-Type": "text/html"})
        return httpx.Response(200, content=RSS, headers={"Content-Type": "application/rss+xml"})

    entries = asyncio.run(call_adapter(WebsiteAdapter(), source("website", "https://news.example/news"), handler))
    assert len(entries) == 1
    assert entries[0].title == "Example & news"


def test_website_parses_common_article_html_as_fallback() -> None:
    html = b"""<html><body><article><h2><a href='/post/a'>A post</a></h2>
    <time datetime='2025-01-04T12:00:00Z'></time><span class='author'>By Kai</span><p>Article text</p>
    <img src='/images/a.jpg'></article></body></html>"""

    def handler(request):
        return httpx.Response(200, content=html, headers={"Content-Type": "text/html"})

    entries = asyncio.run(call_adapter(WebsiteAdapter(), source("website", "https://news.example/"), handler))
    assert len(entries) == 1
    assert entries[0].title == "A post"
    assert entries[0].url == "https://news.example/post/a"
    assert entries[0].author == "By Kai"
    assert entries[0].content == "Article text"
    assert entries[0].media_urls == ["https://news.example/images/a.jpg"]


@pytest.mark.parametrize(
    ("adapter", "platform", "profile_url", "template", "expected"),
    [
        (XAdapter(), "x", "https://x.com/some_user", "https://rss.example/twitter/{username}", "https://rss.example/twitter/some_user"),
        (TikTokAdapter(), "tiktok", "https://www.tiktok.com/@maker", "https://rss.example/tiktok/{handle}", "https://rss.example/tiktok/@maker"),
    ],
)
def test_social_route_templates_return_rss(adapter, platform, profile_url, template, expected) -> None:
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=RSS, headers={"Content-Type": "application/rss+xml"})

    configured_source = source(platform, profile_url, route_template=template)
    entries = asyncio.run(call_adapter(adapter, configured_source, handler))
    assert seen == [expected]
    assert entries[0].platform.value == platform


def test_social_adapters_explain_missing_unauthenticated_route() -> None:
    for adapter, platform in ((XAdapter(), "x"), (TikTokAdapter(), "tiktok")):
        configured_source = source(platform, f"https://{platform}.example/profile")

        def handler(request):
            return httpx.Response(200, text="<html>profile page</html>", headers={"Content-Type": "text/html"})

        with pytest.raises(AdapterError, match="configure a compatible route_template"):
            asyncio.run(call_adapter(adapter, configured_source, handler))


def test_http_fetcher_retries_transient_status_and_does_not_retry_404() -> None:
    attempts = 0

    def retry_handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, request=request)
        return httpx.Response(200, text="ok", request=request)

    async def exercise_retry():
        settings = Settings(max_retries=2, retry_backoff_seconds=0, min_request_interval_seconds=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as client:
            response = await HTTPFetcher(client, settings, sleep=lambda _: asyncio.sleep(0)).get("https://test.example/feed")
            assert response.text == "ok"

    asyncio.run(exercise_retry())
    assert attempts == 2

    attempts = 0

    def missing_handler(request):
        nonlocal attempts
        attempts += 1
        return httpx.Response(404, request=request)

    async def exercise_missing():
        settings = Settings(max_retries=3, min_request_interval_seconds=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(missing_handler)) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await HTTPFetcher(client, settings).get("https://test.example/missing")

    asyncio.run(exercise_missing())
    assert attempts == 1


def test_http_fetcher_respects_robots_txt_for_website_fallback() -> None:
    requested = []

    def handler(request):
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: PersonalRSS\nDisallow: /private", request=request)
        return httpx.Response(200, text="should not be requested", request=request)

    async def exercise():
        settings = Settings(max_retries=0, min_request_interval_seconds=0, user_agent="PersonalRSS/1.0")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(RobotsDenied):
                await HTTPFetcher(client, settings).get("https://site.example/private", check_robots=True)

    asyncio.run(exercise())
    assert requested == ["/robots.txt"]


def test_http_fetcher_fails_closed_when_robots_check_is_blocked() -> None:
    requested = []

    def handler(request):
        requested.append(request.url.path)
        return httpx.Response(403, text="robots unavailable", request=request)

    async def exercise():
        settings = Settings(max_retries=0, min_request_interval_seconds=0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(AdapterError, match="robots.txt returned HTTP 403"):
                await HTTPFetcher(client, settings).get("https://site.example/page", check_robots=True)

    asyncio.run(exercise())
    assert requested == ["/robots.txt"]
