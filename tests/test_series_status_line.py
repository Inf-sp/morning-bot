from ui import leisure as leisure_ui


def test_series_card_says_when_new_season_or_ended():
    base = {"kind": "tv", "seasons": 2, "episodes": 16}
    new = leisure_ui._detail_line({**base, "status": "Returning Series",
                                   "next_episode": {"air_date": "2027-03-12", "season_number": 3, "episode_number": 1}})
    assert new.startswith("3 сезон — с 12 марта")
    mid = leisure_ui._detail_line({**base, "status": "Returning Series",
                                   "next_episode": {"air_date": "2026-12-10", "season_number": 2, "episode_number": 5}})
    assert mid.startswith("Следующая серия — 10 декабря")
    assert leisure_ui._detail_line({**base, "status": "Returning Series"}).startswith("Новый сезон ожидается")
    assert leisure_ui._detail_line({**base, "status": "Ended"}) == "Завершён · 2 сезона • 16 серий"
    assert leisure_ui._detail_line({**base, "status": "Canceled"}).startswith("Закрыт")
