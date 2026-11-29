from adapters.base import FeedAdapter
from models.entry import Platform


class GitHubAdapter(FeedAdapter):
    """Consumes repository Atom feeds and public GitHub user activity feeds."""

    def __init__(self):
        super().__init__(Platform.GITHUB)
