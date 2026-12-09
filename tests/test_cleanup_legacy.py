import asyncio
import os

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")

import cleanup
import dictionary_views


def test_old_dictionary_cleanup_buttons_open_the_dictionary_instead_of_failing(monkeypatch):
    opened = []

    async def send_dict_lang(_bot, cid, lang, back="m_learn", q=None, page=0):
        opened.append((cid, lang))

    monkeypatch.setattr(dictionary_views, "send_dict_lang", send_dict_lang)
    for data in ("clt_d_nl_3_0", "clp_d_en_1", "cla_d_nl_0", "cld_d_broken_en_0"):
        asyncio.run(cleanup.handle_cleanup(None, "42", data))

    assert opened == [("42", "nl"), ("42", "en"), ("42", "nl"), ("42", "en")]
