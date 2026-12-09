"""Firecrawl: поиск на API v2 (v1 отвечает 410 с 10.12.2026); ответ v2 — data.web / data.news."""
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import research


class _Response:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def _search(monkeypatch, body):
    calls = []
    monkeypatch.setattr(research.config, "FIRECRAWL_API_KEY", "key")
    monkeypatch.setattr(research.requests, "post", lambda url, **kw: calls.append((url, kw)) or _Response(body))
    return research.firecrawl_search("muse tour", max_results=2), calls


def test_firecrawl_uses_v2_and_reads_web_and_news(monkeypatch):
    rows, calls = _search(monkeypatch, {"success": True, "data": {
        "web": [{"title": "Muse", "url": "https://a", "description": "Tour 2027"}],
        "news": [{"title": "News", "url": "https://b", "snippet": "Dates", "date": "2026-12-01"},
                 {"title": "Extra", "url": "https://c", "snippet": "x"}],
    }})
    assert calls[0][0] == "https://api.firecrawl.dev/v2/search"
    assert calls[0][1]["json"] == {"query": "muse tour", "limit": 2}
    assert rows == [
        {"title": "Muse", "url": "https://a", "content": "Tour 2027", "published_date": ""},
        {"title": "News", "url": "https://b", "content": "Dates", "published_date": "2026-12-01"},
    ]


def test_firecrawl_still_reads_list_response(monkeypatch):
    rows, _calls = _search(monkeypatch, {"data": [{"title": "Old", "url": "https://a", "snippet": "s"}]})
    assert rows == [{"title": "Old", "url": "https://a", "content": "s", "published_date": ""}]
