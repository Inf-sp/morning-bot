import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("GEMINI_API_KEY", "test-key")

import leisure_movies
import movie_discovery


class Bot:
    def __init__(self):
        self.sent = []

    async def send_media_group(self, **kwargs):
        self.sent.append(("gallery", kwargs))

    async def send_photo(self, **kwargs):
        self.sent.append(("photo", kwargs))

    async def send_message(self, **kwargs):
        self.sent.append(("message", kwargs))


