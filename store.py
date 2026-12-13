import copy
import threading
import time
import uuid as _uuid
from pathlib import Path
import config
import storage_driver
import runtime_state

_HERE = Path(__file__).parent

_load = storage_driver.load
_save = storage_driver.save
mutate_kv = storage_driver.mutate
_PROFILE_CACHE_TTL = 60
_profile_cache = {}
_profile_generation = {}
_profile_lock = threading.Lock()

# --- helpers ---
def get_settings(chat_id):
    """Город пользователя; код страны — заглавными («NL»), и у старых записей с «nl» от геопозиции."""
    data = _load(config.SETTINGS_FILE).get(str(chat_id)) or dict(config.DEFAULT_CITY)
    cc = data.get("cc")
    return {**data, "cc": cc.upper()} if isinstance(cc, str) and cc != cc.upper() else data

RECENT_CITIES = 3  # последние города — кнопками на экране «📍 Напиши город»


def set_settings(chat_id, lat, lon, city, country="", cc="", *, remember_previous=False):
    """Город пользователя. remember_previous — смена города самим человеком (Настройки, геопозиция): прежний город
    встаёт первым в «recent» (последние RECENT_CITIES города, без текущего) и в «prev» (старые записи); переезды
    отпуска их не трогают."""
    def same(place, name):
        return str((place or {}).get("city") or "").casefold() == str(name or "").casefold()

    def change(data):
        data = data if isinstance(data, dict) else {}
        old = data.get(str(chat_id)) if isinstance(data.get(str(chat_id)), dict) else {}
        recent = [place for place in (old.get("recent") or ([old["prev"]] if old.get("prev") else []))
                  if isinstance(place, dict) and place.get("city")]
        if remember_previous and old.get("city") and not same(old, city):
            recent = [{key: old.get(key) for key in ("lat", "lon", "city", "country", "cc")}, *recent]
        unique = []
        for place in recent:
            if not same(place, city) and not any(same(place, seen["city"]) for seen in unique):
                unique.append(place)
        recent = unique[:RECENT_CITIES]
        data[str(chat_id)] = {
            "lat": lat, "lon": lon, "city": city, "country": country, "cc": str(cc or "").upper(),
            **({"prev": recent[0], "recent": recent} if recent else {}),
        }
        return data, None

    mutate_kv(config.SETTINGS_FILE, change)


def get_last_admin_deploy_notified_version():
    state = _load(config.DEPLOY_REPORT_KEY)
    return str(
        state.get("last_admin_deploy_notified_version", "")
        or state.get("last_sent_version", "")
        or ""
    )


def set_last_admin_deploy_notified_version(version, sent_at):
    def change(state):
        state = state if isinstance(state, dict) else {}
        state["last_admin_deploy_notified_version"] = str(version or "")
        state["last_sent_version"] = str(version or "")
        state["sent_at"] = str(sent_at or "")
        return state, None

    mutate_kv(config.DEPLOY_REPORT_KEY, change)

def get_profile(chat_id):
    """Память пользователя (dict). Пусто -> {}."""
    key = str(chat_id)
    cached = _profile_cache.get(key)
    if cached and time.monotonic() - cached[0] < _PROFILE_CACHE_TTL:
        return copy.deepcopy(cached[1])
    with _profile_lock:
        generation = _profile_generation.get(key, 0)
    profile = _load(config.PROFILE_KEY).get(key, {})
    with _profile_lock:
        # Пока читали, профиль мог измениться в другом потоке: старое значение
        # не кэшируем, иначе запись была бы «не видна» до истечения TTL.
        if _profile_generation.get(key, 0) == generation:
            _profile_cache[key] = (time.monotonic(), copy.deepcopy(profile))
    return copy.deepcopy(profile)


def _forget_profile(key):
    with _profile_lock:
        _profile_generation[key] = _profile_generation.get(key, 0) + 1
        _profile_cache.pop(key, None)

def set_profile(chat_id, prof):
    """Атомарно заменяет профиль пользователя внутри общего KV-ключа."""
    key = str(chat_id)
    profile = copy.deepcopy(dict(prof or {}))

    def change(data):
        data[key] = profile
        return data, None

    try:
        mutate_kv(config.PROFILE_KEY, change)
    finally:
        _forget_profile(key)


def mutate_profile(chat_id, mutator):
    """Атомарно меняет один профиль, не затирая параллельные поля пользователя."""
    key = str(chat_id)

    def change(data):
        current = copy.deepcopy(data.get(key, {}))
        updated, result = mutator(current if isinstance(current, dict) else {})
        updated = dict(updated or {})
        data[key] = updated
        return data, result

    try:
        result = mutate_kv(config.PROFILE_KEY, change)
    finally:
        _forget_profile(key)
    return result


def clear_persisted_transient_message_id(chat_id, expected_message_id=None):
    key = str(chat_id)
    current = _load(config.TRANSIENT_MESSAGES_KEY).get(key)
    if current is None or (expected_message_id is not None and str(current) != str(expected_message_id)):
        return  # нечего чистить: не берём транзакцию в БД на каждом нажатии

    def change(data):
        current = data.get(key)
        if expected_message_id is None or str(current) == str(expected_message_id):
            data.pop(key, None)
        return data, None

    mutate_kv(config.TRANSIENT_MESSAGES_KEY, change)

def get_wardrobe_daylook(chat_id):
    """Кэш дневного образа: {"date","version","item_ids","look_data","text"}.
    Читать напрямую не стоит — используйте get_valid_wardrobe_daylook для проверки
    ссылочной целостности (версия гардероба + существование вещей по id)."""
    return get_profile(chat_id).get("wardrobe_daylook", {})

def set_wardrobe_daylook(chat_id, data):
    mutate_profile(chat_id, lambda prof: (
        {**prof, "wardrobe_daylook": data}, None,
    ))

def clear_wardrobe_daylook(chat_id):
    def change(prof):
        prof.pop("wardrobe_daylook", None)
        return prof, None

    mutate_profile(chat_id, change)


WARDROBE_HISTORY_LIMIT = 14


def get_wardrobe_history(chat_id) -> list:
    """Персистентная история собранных образов (не путать с recent_looks —
    in-memory антиповтор по названиям, не переживающий рестарт). Каждая запись:
    {"date","weather_tags","item_ids"}. Последние WARDROBE_HISTORY_LIMIT записей."""
    hist = get_profile(chat_id).get("wardrobe_history", [])
    return hist if isinstance(hist, list) else []


def add_wardrobe_history_entry(chat_id, date, weather_tags, item_ids):
    entry = {"date": date, "weather_tags": list(weather_tags or []), "item_ids": list(item_ids or [])}

    def change(prof):
        hist = prof.get("wardrobe_history", [])
        hist = list(hist) if isinstance(hist, list) else []
        prof["wardrobe_history"] = [*hist, entry][-WARDROBE_HISTORY_LIMIT:]
        return prof, None

    mutate_profile(chat_id, change)

_LEVEL_MIGRATION = {
    "A1": "simple", "A2": "simple",
    "B1": "hard", "B2": "hard", "C1": "hard", "C2": "hard",
}


def _migrate_level_value(chat_id, language, raw):
    """Одноразовая ленивая миграция старых CEFR-значений (A1-C2) на новую
    двухуровневую шкалу (simple/hard) — конвертирует и сразу перезаписывает."""
    new_value = _LEVEL_MIGRATION.get(raw, "simple")
    set_level(chat_id, language, new_value)
    return new_value


def get_level(chat_id, language):
    raw = _load(config.LEVELS_FILE).get(str(chat_id), {}).get(language, "simple")
    if raw == "medium":
        set_level(chat_id, language, "hard")
        return "hard"
    if raw in ("simple", "hard"):
        return raw
    return _migrate_level_value(chat_id, language, raw)

def set_level(chat_id, language, level):
    if level == "medium":
        level = "hard"
    if level not in ("simple", "hard"):
        return
    def change(data):
        data = data if isinstance(data, dict) else {}
        data.setdefault(str(chat_id), {})[language] = level
        return data, None

    mutate_kv(config.LEVELS_FILE, change)


def ensure_level(chat_id, language, level="simple"):
    if level == "medium":
        level = "hard"
    if level not in ("simple", "hard"):
        level = "simple"
    def change(data):
        data = data if isinstance(data, dict) else {}
        user = data.setdefault(str(chat_id), {})
        user.setdefault(language, level)
        return data, None

    mutate_kv(config.LEVELS_FILE, change)

def get_learning_language(chat_id):
    code = str(get_profile(chat_id).get("learning_language") or "").strip().lower()
    return code if code in ("nl", "en") else ""


def learning_is_enabled(chat_id):
    """Язык показывается только после явного выбора нидерландского или английского."""
    return str(get_profile(chat_id).get("learning_language") or "").strip().lower() in ("nl", "en")


def set_learning_language(chat_id, language):
    code = str(language or "").strip().lower()
    if code not in ("nl", "en", "none"):
        return
    mutate_profile(chat_id, lambda prof: (
        {**prof, "learning_language": code}, None,
    ))

def _empty_wardrobe() -> dict:
    """Новый пустой гардероб. Функция, а не модульная константа — иначе
    вложенный dict "zones" оказался бы общей ссылкой между всеми пользователями."""
    return {"_v": 0, "zones": {}}


def _all_item_ids(w) -> set:
    return {it["id"] for zone in (w or {}).get("zones", {}).values()
            for items in zone.values() for it in items}


def _migrate_legacy_wardrobe(old: dict) -> dict:
    """Старый плоский формат {категория_строка: [вещь_строка,...]} -> новая схема
    с zone/subcategory/id. Без LLM-вызова: zone/subcategory угадываются эвристикой
    (локальный импорт wardrobe_model — избегаем цикла store<->wardrobe на уровне модуля)."""
    import uuid
    import wardrobe_model as _wardrobe_mod
    new = {"_v": 0, "zones": {}}
    for cat, items in (old or {}).items():
        if cat == "_v" or not isinstance(items, list):
            continue
        zone = _wardrobe_mod.zone_of(str(cat))
        for raw_name in items:
            name = str(raw_name).strip()
            if not name:
                continue
            # Название вещи не всегда содержит тип (может быть просто "белая") —
            # старая категория (например "футболки") часто несёт этот смысл, поэтому
            # угадываем сначала по названию вещи, а если не нашлось — по категории.
            subcat = _wardrobe_mod.guess_subcategory(zone, name, fallback_text=str(cat))
            bucket = new["zones"].setdefault(zone, {}).setdefault(subcat, [])
            if any(x["name"].lower() == name.lower() for x in bucket):
                continue
            bucket.append({
                "id": uuid.uuid4().hex, "name": name, "zone": zone, "subcategory": subcat,
                "color": "", "color_secondary": None, "material": None,
                "style": None, "season": None,
            })
    return new


def load_wardrobe(cid=None):
    """Per-user wardrobe. Для CHAT_ID одноразово мигрирует глобальный wardrobe.json.
    Старый плоский формат конвертируется в {"_v","zones"} при первом чтении."""
    if cid is not None:
        key = f"wardrobe_user_{cid}"
        w = _load(key)
        if not w and config.CHAT_ID and str(cid) == str(config.CHAT_ID):
            # Одноразовая миграция: глобальный шкаф владельца → per-user ключ
            global_w = _load(config.WARDROBE_FILE)
            if isinstance(global_w, dict) and any(k != "_v" for k in global_w):
                w = global_w
        if not w:
            return _empty_wardrobe()
        if "zones" not in w:
            w = _migrate_legacy_wardrobe(w)
            _save(key, w)
        if _drop_non_clothing(w) | _move_sweaters(w):
            _save(key, w)
        # В in-memory fallback-режиме _load не делает глубокую копию вложенных dict
        # (только list верхнего уровня) — без неё мутация возвращённого объекта до
        # save_wardrobe могла бы незаметно повлиять на _mem напрямую.
        return copy.deepcopy(w)
    return _load(config.WARDROBE_FILE) or {}

def _drop_non_clothing(w) -> bool:
    """Одноразово убирает из шкафа аксессуары и «Другое»: шкаф — только одежда и обувь."""
    from wardrobe_model import CLOTHING_ZONES
    zones = w.get("zones") or {}
    extra = [zone for zone in zones if zone not in CLOTHING_ZONES]
    if not extra:
        return False
    for zone in extra:
        zones.pop(zone, None)
    w["_v"] = int(w.get("_v", 0)) + 1  # версия меняется — кэш образа с аксессуарами пересоберётся
    return True


def _move_sweaters(w) -> bool:
    """Одноразово переносит худи, свитеры и кардиганы из «Футболок и рубашек» в «Кофты»."""
    from wardrobe_model import SWEATER_MARKERS, SWEATER_SUBCATS, guess_subcategory
    zones = w.setdefault("zones", {})
    moved = False
    for subcategory, items in list((zones.get("Верх") or {}).items()):
        keep = []
        for item in items:
            name = str(item.get("name") or "").casefold()
            if subcategory in SWEATER_SUBCATS or any(marker in name for marker in SWEATER_MARKERS):
                target = subcategory if subcategory in SWEATER_SUBCATS else guess_subcategory("Кофты", name)
                zones.setdefault("Кофты", {}).setdefault(target, []).append(
                    {**item, "zone": "Кофты", "subcategory": target})
                moved = True
            else:
                keep.append(item)
        if keep:
            zones["Верх"][subcategory] = keep
        else:
            zones["Верх"].pop(subcategory, None)
    if moved:
        w["_v"] = int(w.get("_v", 0)) + 1  # образ дня пересоберётся с кофтой поверх футболки
    return moved


def save_wardrobe(w, cid=None):
    if cid is not None:
        _save(f"wardrobe_user_{cid}", w)
    else:
        _save(config.WARDROBE_FILE, w)


def mutate_wardrobe(cid, mutator_fn):
    """Единственный легитимный способ изменить гардероб. mutator_fn(w) мутирует w
    на месте. Всегда: инкремент версии, сохранение, инвалидация зависимых кэшей."""
    # Миграции (легаси-формат, глобальный шкаф владельца) — до атомарной секции:
    # внутри mutate_kv нельзя читать другие ключи.
    seed = load_wardrobe(cid)
    key = f"wardrobe_user_{cid}" if cid is not None else config.WARDROBE_FILE

    def change(data):
        w = data if isinstance(data, dict) and "zones" in data else copy.deepcopy(seed)
        before = _all_item_ids(w)
        result = mutator_fn(w)
        if result is not None:
            w = result
        w["_v"] = int(w.get("_v", 0)) + 1
        return w, (w, before)

    w, before_ids = mutate_kv(key, change)
    after_ids = _all_item_ids(w)
    _invalidate_dependents(cid, removed_ids=before_ids - after_ids,
                           added_ids=after_ids - before_ids)
    return w


def add_wardrobe_items(cid, items: list) -> list:
    """items — нормализованные объекты без id (id генерируется здесь).
    Дедуп по (subcategory, name.lower()) в рамках зоны."""
    import uuid
    added = []

    from wardrobe_model import is_clothing

    def _mut(w):
        for it in items:
            if not is_clothing(it):
                continue  # аксессуары в шкаф не добавляются
            it = dict(it)
            it["id"] = uuid.uuid4().hex
            bucket = w.setdefault("zones", {}).setdefault(it["zone"], {}).setdefault(it["subcategory"], [])
            if not any(existing["name"].lower() == it["name"].lower() for existing in bucket):
                bucket.append(it)
                added.append(it)

    mutate_wardrobe(cid, _mut)
    return added


def remove_wardrobe_items(cid, item_ids) -> int:
    """Удаляет вещи по id. Возвращает число реально удалённых."""
    item_ids = set(item_ids)
    removed = {"n": 0}

    def _mut(w):
        for zone in w.get("zones", {}).values():
            for subcat, lst in list(zone.items()):
                before = len(lst)
                zone[subcat] = [it for it in lst if it.get("id") not in item_ids]
                removed["n"] += before - len(zone[subcat])

    mutate_wardrobe(cid, _mut)
    return removed["n"]


def get_valid_wardrobe_daylook(cid):
    """Читает wardrobe_daylook и валидирует ссылочную целостность: версия должна
    совпадать с текущей версией гардероба, и все item_ids обязаны существовать в
    текущем шкафу. Невалидный кэш = {} (как будто его нет вовсе) — единственная
    точка чтения кэша образа дня, устраняет «призрачные вещи» структурно."""
    cached = get_wardrobe_daylook(cid)
    if not isinstance(cached, dict) or not cached:
        return {}
    w = load_wardrobe(cid)
    if cached.get("version") != w.get("_v", 0):
        return {}
    ids = set(cached.get("item_ids") or [])
    if not ids or not (ids <= _all_item_ids(w)):
        return {}
    return cached


def _invalidate_dependents(cid, removed_ids, added_ids):
    """Единая точка синхронизации кэшей при любой мутации гардероба. Согласно
    текущему скоупу зависимых кэшей — только wardrobe_daylook требует активной
    инвалидации (recent_looks/last_look — текстовые снапшоты на момент показа,
    wardrobe_gaps пересчитывается отдельно в wardrobe._resync_wardrobe_gaps,
    кэш send_improve (w["_analysis"]) самоинвалидируется через хэш состава вещей —
    активная очистка ему не нужна)."""
    if not removed_ids:
        return
    daylook = get_wardrobe_daylook(cid)
    if daylook and (set(daylook.get("item_ids") or []) & removed_ids):
        clear_wardrobe_daylook(cid)


def wardrobe_to_text(w):
    """Текст для LLM-промптов: 'Подкатегория: вещь1, вещь2' построчно."""
    lines = []
    for subs in (w or {}).get("zones", {}).values():
        for subcat, items in subs.items():
            if items:
                lines.append(f"{subcat}: " + ", ".join(it["name"] for it in items))
    return "\n".join(lines)

def _migrate_flat(key, chat_id, d) -> dict:
    """Если данные — плоский список (legacy), мигрируем в per-user dict для CHAT_ID."""
    if isinstance(d, list) and config.CHAT_ID and str(chat_id) == str(config.CHAT_ID):
        new_d = {str(chat_id): d}
        _save(key, new_d)
        return new_d
    return {}

def get_list(key, chat_id):
    d = _load(key)
    if not isinstance(d, dict):
        d = _migrate_flat(key, chat_id, d)
    return d.get(str(chat_id), [])

def add_to_list(key, chat_id, item):
    current = _load(key)
    if not isinstance(current, dict):
        _migrate_flat(key, chat_id, current)

    def change(data):
        data = data if isinstance(data, dict) else {}
        data.setdefault(str(chat_id), []).append(item)
        return data, None

    mutate_kv(key, change)

def set_list(key, chat_id, items):
    current = _load(key)
    if not isinstance(current, dict):
        _migrate_flat(key, chat_id, current)

    def change(data):
        data = data if isinstance(data, dict) else {}
        data[str(chat_id)] = items
        return data, None

    mutate_kv(key, change)

# Ключи с per-user данными вида {str(cid): ...}
_PER_USER_KEYS = {
    config.TRANSIENT_MESSAGES_KEY,
    config.SETTINGS_FILE, config.PROFILE_KEY, config.LEVELS_FILE,
    config.FAVORITE_ARTISTS_KEY, config.FAVORITE_MOVIES_KEY,
    config.FAVORITE_BOOKS_KEY, config.FAVORITE_GAMES_KEY,
    config.BOOK_RECO_CACHE_KEY,
    config.MOVIE_RECO_CACHE_KEY, config.MOVIE_CARD_REFS_KEY,
    config.MOVIE_BLACKLIST_KEY, config.BOOK_BLACKLIST_KEY, config.MUSIC_DISLIKE_KEY,
    config.THOUGHTS_KEY,
    config.MOVIE_SEEN_KEY, config.BOOK_SEEN_KEY, config.MUSIC_SEEN_KEY,
    config.RECOMMENDATION_STOPLIST_KEY,
    config.DICT_KEY, config.DIARY_KEY,
    config.FRIDGE_KEY, config.LEFTOVER_RECIPES_SEEN_KEY, config.QUOTE_AUTHORS_KEY,
    config.CONCERTS_CACHE_KEY, config.CONCERT_ARTIST_CHECKS_KEY,
    # Удалённые сценарии: чистим старые физические ключи только при удалении
    # аккаунта, но обычный код их больше не читает и не записывает.
    "content_records.json", "notes.json", "language_review.json", "thought_reviews.json",
    "data_refresh_backups.json", "lagom.json", "motiv_lagom_seen.json",
    "lifehacks_seen.json", "myday_lifehack_pool.json",
    # Старые главные экраны Кино/Музыки (заменены хабом «Досуг»).
    "movie_now_playing_cache.json", "local_cinema_cache.json", "music_home_cache.json",
}
# При удалении профиля очищаем и старые физические ключи, иначе ленивый перенос
# мог бы снова восстановить уже удалённые пользовательские данные.
_PER_USER_KEYS.update(
    legacy_key
    for keys in config.LEGACY_STORAGE_KEYS.values()
    for legacy_key in keys
)

def purge_user(cid):
    """Удаляет все данные пользователя из БД: per-user ключи + wardrobe_user_{cid}."""
    cid_str = str(cid)

    def change(data):
        data.pop(cid_str, None)
        return data, None

    # Per-user JSON-словари общие для всех пользователей: удаляем атомарно,
    # чтобы параллельная запись другого пользователя не потерялась.
    for key in _PER_USER_KEYS:
        d = _load(key)
        if isinstance(d, dict) and cid_str in d:
            mutate_kv(key, change)
    _forget_profile(cid_str)
    # Отдельный ключ шкафа
    wardrobe_key = f"wardrobe_user_{cid_str}"
    storage_driver.delete(wardrobe_key)

# Совместимые ссылки: владельцем временных состояний является runtime_state.py.
challenge_state = runtime_state.challenge_state
chat_history = runtime_state.chat_history
add_wardrobe_mode = runtime_state.add_wardrobe_mode
game_state = runtime_state.game_state
game_config = runtime_state.game_config
train_state = runtime_state.train_state
train_polls = runtime_state.train_polls
dict_pending_add = runtime_state.dict_pending_add
dict_pending_batch = runtime_state.dict_pending_batch
pending_input = runtime_state.pending_input
last_inline_message = runtime_state.last_inline_message
transient_message = runtime_state.transient_message
last_recos = runtime_state.last_recos
last_action = runtime_state.last_action
last_answer = runtime_state.last_answer
last_recipe = runtime_state.last_recipe
recent_looks = runtime_state.recent_looks
last_word = runtime_state.last_word
game_recent = runtime_state.game_recent
list_sel = runtime_state.list_sel
last_source = runtime_state.last_source
last_surface = runtime_state.last_surface
last_look = runtime_state.last_look
wardrobe_add_queue = runtime_state.wardrobe_add_queue
wardrobe_edit_item = runtime_state.wardrobe_edit_item

# --- ListRecord: стабильный id + revision для списков вне гардероба (PR3a) ---
# Формат элемента: строка -> {"id": uuid4_hex, "value": строка} (обёртка);
# dict -> тот же dict с добавленным полем "id" (без вложенности — существующий
# код, читающий поля записи напрямую, продолжает работать без изменений).
_list_revisions = {}    # "key:chat_id" -> int, версия коллекции (PR3a)


def _revision_slot(key, chat_id):
    return f"{key}:{chat_id}"


def get_list_revision(key, chat_id):
    return _list_revisions.get(_revision_slot(key, chat_id), 0)


def _bump_list_revision(key, chat_id):
    slot = _revision_slot(key, chat_id)
    _list_revisions[slot] = _list_revisions.get(slot, 0) + 1
    return _list_revisions[slot]


def ensure_list_ids_via(getter, setter, key, chat_id):
    """Как ensure_list_ids, но читает/пишет коллекцию через произвольные
    getter(chat_id)/setter(chat_id, items) вместо get_list/set_list — нужно для
    коллекций, хранящихся не отдельным KV-ключом, а через предметный репозиторий.
    `key` используется только как имя слота revision, не как storage-ключ."""
    items = getter(chat_id)
    changed = False
    out = []
    for it in items:
        if isinstance(it, dict):
            if "id" not in it:
                it = {**it, "id": _uuid.uuid4().hex}
                changed = True
            out.append(it)
        else:
            out.append({"id": _uuid.uuid4().hex, "value": it})
            changed = True
    if changed:
        setter(chat_id, out)
        _bump_list_revision(key, chat_id)
    return out


def ensure_list_ids(key, chat_id):
    """Возвращает список для (key, chat_id), лениво проставляя стабильный "id"
    каждому элементу без него. Строковые элементы оборачиваются в
    {"id":..., "value": строка}; dict-элементы получают поле "id" на месте.
    Сохраняет список обратно и бампает revision, только если что-то изменилось."""
    return ensure_list_ids_via(
        lambda cid: get_list(key, cid),
        lambda cid, items: set_list(key, cid, items),
        key, chat_id,
    )


def remove_from_list_by_ids_via(getter, setter, key, chat_id, ids):
    """Как remove_from_list_by_ids, но через произвольные getter/setter — см.
    ensure_list_ids_via."""
    if not ids:
        return 0
    items = ensure_list_ids_via(getter, setter, key, chat_id)
    ids = set(ids)
    kept = [it for it in items if it.get("id") not in ids]
    removed = len(items) - len(kept)
    if removed:
        setter(chat_id, kept)
        _bump_list_revision(key, chat_id)
    return removed


def remove_from_list_by_ids(key, chat_id, ids):
    """Удаляет записи с указанными id из коллекции (key, chat_id). Возвращает
    число реально удалённых записей. Бампает revision, только если что-то
    удалено — устаревший view с прежней revision будет корректно отклонён."""
    return remove_from_list_by_ids_via(
        lambda cid: get_list(key, cid),
        lambda cid, items: set_list(key, cid, items),
        key, chat_id, ids,
    )
