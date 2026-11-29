from __future__ import annotations

import logging
from datetime import datetime
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup, Tag

from adapters.base import AdapterError, BaseAdapter, FeedAdapter, HTTPFetcher
from core.config import SourceConfig
from core.normalizer import Normalizer
from models.entry import Entry, Platform

logger = logging.getLogger(__name__)
_FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/xml", "text/xml"}


class WebsiteAdapter(BaseAdapter):
    platform = Platform.WEBSITE

    def __init__(self, normalizer: Normalizer | None = None):
        self.normalizer = normalizer or Normalizer()
        self.feed_adapter = FeedAdapter(Platform.WEBSITE, self.normalizer)

    async def fetch(self, source: SourceConfig, http: HTTPFetcher, *, fetched_at: datetime) -> list[Entry]:
        response = await http.get(source.url, check_robots=True)
        parsed = feedparser.parse(response.content)
        if parsed.version:
            return self.feed_adapter.parse_response(response, source, fetched_at=fetched_at)

        soup = BeautifulSoup(response.text, "html.parser")
        feed_links: list[str] = []
        for link in soup.select("link[rel~='alternate'][href]"):
            media_type = (link.get("type") or "").split(";", 1)[0].strip().casefold()
            href = link.get("href", "").strip()
            if href and (media_type in _FEED_TYPES or href.casefold().endswith((".rss", ".atom", ".xml"))):
                absolute = urljoin(str(response.url), href)
                if absolute not in feed_links:
                    feed_links.append(absolute)

        for feed_url in feed_links[:4]:
            try:
                feed_response = await http.get(feed_url, check_robots=True)
                if feedparser.parse(feed_response.content).version:
                    return self.feed_adapter.parse_response(feed_response, source, fetched_at=fetched_at)
            except Exception as exc:
                logger.info("Discovered feed %s for %s was unavailable: %s", feed_url, source.name, exc)

        entries = self._parse_article_html(soup, str(response.url), source, fetched_at)
        if entries:
            return entries
        detail = "advertised RSS/Atom feeds failed" if feed_links else "no RSS/Atom feed was advertised"
        raise AdapterError(
            f"{source.name}: {detail}, and the HTML had no recognizable article blocks; configure a feed URL directly"
        )

    def _parse_article_html(
        self,
        soup: BeautifulSoup,
        page_url: str,
        source: SourceConfig,
        fetched_at: datetime,
    ) -> list[Entry]:
        article_bodies = soup.select("[itemprop='articleBody']")
        articles = soup.select("article") or article_bodies
        single_article_page = bool(article_bodies)
        if not articles:
            return []

        page_canonical = soup.select_one("link[rel='canonical'][href]")
        canonical_page_url = urljoin(page_url, page_canonical["href"]) if page_canonical else page_url
        results: list[Entry] = []
        for article in articles:
            heading = article.select_one("h1, h2, h3, [itemprop='headline']")
            if heading is None:
                continue
            title = heading.get_text(" ", strip=True)
            anchor = heading if heading.name == "a" else heading.find("a", href=True)
            if anchor is None:
                anchor = article.find("a", href=True)
            item_url = urljoin(page_url, anchor["href"]) if anchor else (canonical_page_url if single_article_page else "")
            if not title or not item_url:
                continue

            date_node = article.select_one("time[datetime], [itemprop='datePublished'][content]")
            published = ""
            if date_node:
                published = date_node.get("datetime") or date_node.get("content") or date_node.get_text(" ", strip=True)
            author_node = article.select_one("[rel='author'], [itemprop='author'], .author")
            author = author_node.get_text(" ", strip=True) if author_node else ""
            body_node = article.select_one("[itemprop='articleBody']") or article
            paragraphs = body_node.select("p")
            content = " ".join(p.get_text(" ", strip=True) for p in paragraphs) or body_node.get_text(" ", strip=True)
            media_urls = [urljoin(page_url, node["src"]) for node in article.select("img[src], video[src], source[src]")]
            try:
                results.append(
                    self.normalizer.normalize(
                        {
                            "title": title,
                            "content": content,
                            "url": item_url,
                            "published_at": published,
                            "author": author,
                            "media_urls": media_urls,
                        },
                        source,
                        fetched_at=fetched_at,
                        platform=self.platform,
                    )
                )
            except (ValueError, TypeError) as exc:
                logger.warning("Skipping invalid HTML article from %s: %s", source.name, exc)
        return results
