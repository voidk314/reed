from adapters.base import FeedAdapter
from models.entry import Platform


class MediumAdapter(FeedAdapter):
    def __init__(self):
        super().__init__(Platform.MEDIUM)
