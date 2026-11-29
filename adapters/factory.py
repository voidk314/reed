from adapters.base import BaseAdapter
from adapters.github import GitHubAdapter
from adapters.medium import MediumAdapter
from adapters.reddit import RedditAdapter
from adapters.substack import SubstackAdapter
from adapters.tiktok import TikTokAdapter
from adapters.website import WebsiteAdapter
from adapters.x import XAdapter
from adapters.youtube import YouTubeAdapter
from models.entry import Platform


def build_adapters() -> dict[Platform, BaseAdapter]:
    return {
        Platform.WEBSITE: WebsiteAdapter(),
        Platform.YOUTUBE: YouTubeAdapter(),
        Platform.REDDIT: RedditAdapter(),
        Platform.GITHUB: GitHubAdapter(),
        Platform.MEDIUM: MediumAdapter(),
        Platform.SUBSTACK: SubstackAdapter(),
        Platform.X: XAdapter(),
        Platform.TIKTOK: TikTokAdapter(),
    }
