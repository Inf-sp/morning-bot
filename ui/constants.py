UI_EMOJI = {
    "myday": "☀️",
    "cinema": "🎬",
    "books": "📚",
    "music": "🎧",
    "concerts": "🎫",
    "leisure": "🍿",
    "wardrobe": "👔",
    "food": "🥣",
    "recipes": "🍽",
    "version": "🚀",
    "products": "🥕",
    "cook_from": "🥕",
    "learning": "🧠",
    "dictionary": "🗂️",
    "phrases": "🧩",
    "word_trainer": "🎯",
    "game": "🕵️",
    "routes": "🗺",
    "recommendation": "✨",
    "favorite": "❤️",
    "settings": "🎚️",
    "breakfast": "🥐",
    "lunch": "🥗",
    "dinner": "🍲",
    "add": "✅",
    "delete": "❌",
    "find": "🔍",
    "seen": "✅",
    "warning": "⚠️",
    "hot": "🔥",
    "interesting": "💡",
    "system": "📊",
    "users": "👨🏻‍💻",
    "logs": "📈",
    "invite": "🔗",
    "refresh": "🔄",
    "status_ok": "🟢",
    "status_warn": "🟡",
    "status_bad": "🔴",
    "status_unknown": "⚪",
    "admin": "🛠️",
    "welcome": "👋",
    "diagnostics": "📊",
    "api": "🔌",
    "llm": "🤖",
    "notifications": "🔔",
    "tests": "🧪",
    "history": "📜",
    "profile": "👤",
    "broadcasts": "🔔",
    "personalization": "🎛️",
    "preferences": "🎚️",
    "cuisines": "🍽",
    "clothing_style": "🧵",
    "personal_data": "🌀",
    "examples": "💬",
    "sections": "📂",
    "translation": "🤖",
    "usage": "💭",
    "example": "💬",
    "knowledge": "🦉",
    "quote": "💬",
    "summary": "✅",
    "assessment": "🧐",
    "shopping": "🛍️",
    "avoid": "⚠️",
    "potential": "✨",
    "why_today": "☀️",
    "empty_wardrobe": "✂️",
    "when": "🕒",
    "action": "✅",
    "week": "🗓️",
    "reason": "✨",
    "spoken_language": "👩🏻‍🏫",
    "best_time": "🕒",
    "budget": "💶",
    "dont_miss": "❗️",
    "lgbtq": "🌈",
    # Дополнительная семантика разделов и действий. Значения централизованы здесь,
    # даже если конкретный экран пока использует литерал для читаемости разметки.
    "answer": "⌨️", "energy": "⚡", "evening_weather": "🌦️",
    "art": "🎨", "theatre": "🎭", "target": "🎯", "guitar": "🎸",
    "pets": "🐾", "clothes": "👕", "ghost": "👻", "romance": "💕",
    "romance_alt": "💘", "action_movie": "💥", "technology": "💻",
    "clipboard": "📋", "pin": "📌", "signal": "📶", "photo": "📷",
    "knife": "🔪", "speech": "🗣", "route_alt": "🗺️", "comedy": "😂",
    "calm": "😌", "scary": "😱", "surprise": "😲", "tools": "🛠",
    "thinking": "🤔", "disguise": "🥸", "compass": "🧭", "luggage": "🧳",
    "mood": "🫥", "give_up": "🫪", "atmosphere": "🌫️",
}

# Общие подписи навигации и рекомендаций. Новые экраны используют их вместо
# локальных вариантов, чтобы подписи не расходились между разделами.
PREFERENCES_LABEL = "📝 Предпочтения"

# Флаг страны кухни — для заголовка «Кухня дня · Япония».
CUISINE_FLAG = {
    "italian": "🇮🇹", "japanese": "🇯🇵", "thai": "🇹🇭", "mexican": "🇲🇽", "indian": "🇮🇳",
    "chinese": "🇨🇳", "turkish": "🇹🇷", "french": "🇫🇷", "russian": "🇷🇺", "georgian": "🇬🇪",
    "korean": "🇰🇷", "vietnamese": "🇻🇳", "greek": "🇬🇷", "spanish": "🇪🇸", "german": "🇩🇪",
    "american": "🇺🇸", "canadian": "🇨🇦", "british": "🇬🇧", "dutch": "🇳🇱", "european": "🇪🇺",
}

# «Кухня дня · Япония» — страна кухни в заголовке Кухни; нет в списке — «Японская кухня».
CUISINE_COUNTRY = {
    "italian": "Италия", "japanese": "Япония", "thai": "Таиланд", "mexican": "Мексика", "indian": "Индия",
    "chinese": "Китай", "turkish": "Турция", "french": "Франция", "russian": "Россия", "georgian": "Грузия",
    "korean": "Корея", "vietnamese": "Вьетнам", "greek": "Греция", "spanish": "Испания", "german": "Германия",
    "american": "США", "british": "Великобритания", "dutch": "Нидерланды",
}

CUISINE_EMOJI = {
    "european": "🇪🇺",
    "international": "🌍",
    "asian": "🍣",
    "russian": "🥞",
    "italian": "🍕",
    "mediterranean": "🥗",
    "mexican": "🌶️",
    "french": "🥐",
    "japanese": "🍣",
    "korean": "🇰🇷",
    "chinese": "🥢",
    "thai": "🍜",
    "vietnamese": "🇻🇳",
    "indian": "🍛",
    "eastern_european": "🍲",
    "turkish": "🥙",
    "greek": "🇬🇷",
    "spanish": "🇪🇸",
    "german": "🇩🇪",
    "american": "🇺🇸",
    "georgian": "🫓",
}

LANGUAGE_EMOJI = {
    "nl": "🇳🇱",
    "en": "🇬🇧",
}

COUNTRY_EMOJI = {
    "nl": "🇳🇱",
    "be": "🇧🇪",
    "de": "🇩🇪",
    "fr": "🇫🇷",
    "gb": "🇬🇧",
    "es": "🇪🇸",
    "it": "🇮🇹",
    "at": "🇦🇹",
    "ch": "🇨🇭",
    "pl": "🇵🇱",
    "se": "🇸🇪",
    "dk": "🇩🇰",
    "pt": "🇵🇹",
}


def ui_label(key, text):
    emoji = UI_EMOJI.get(key)
    return f"{emoji} {text}" if emoji else text

def delete_label(text):
    """Единая подпись для любой кнопки, удаляющей или убирающей данные."""
    text = str(text or "").strip()
    emoji = UI_EMOJI["delete"]
    return text if text.startswith(emoji) else f"{emoji} {text}"


def cuisine_label(key, text):
    emoji = CUISINE_EMOJI.get(key)
    return f"{emoji} {text}" if emoji else text
