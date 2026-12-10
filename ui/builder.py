from contextlib import contextmanager
from dataclasses import dataclass

from telegram import InlineKeyboardMarkup, MessageEntity


@dataclass
class MessageSpec:
    text: str
    entities: list[MessageEntity] | None = None
    reply_markup: InlineKeyboardMarkup | None = None
    parse_mode: str | None = None
    # Optional Bot API 10.1/10.2 content. ``text``/``entities`` always remain
    # available as the safe fallback for clients or API methods without Rich
    # Message support.
    rich_message: dict | None = None


def u16_len(text: str) -> int:
    return len((text or "").encode("utf-16-le")) // 2


def lower_initial(text: str) -> str:
    """Опускает первую букву фразы, сохраняя пробелы и открывающие кавычки.

    Вызывается только для обычного текста после подписи с двоеточием. Для имён,
    аббревиатур и других значений, где регистр значим, у label()/labeled_line()
    есть явный флаг ``lowercase=False``.
    """
    text = str(text or "")
    for index, char in enumerate(text):
        if char.isalpha():
            return text[:index] + char.lower() + text[index + 1:]
        if char.isdigit():
            break
        if not char.isspace() and char not in "«„\"'([{—–-":
            break
    return text


def from_html(html_text: str) -> MessageSpec:
    """Собирает готовый HTML-текст (составленный из нескольких кусков/эскейпов) в MessageSpec
    с entities — удобно, когда проще склеить строки с тегами, чем звать MessageBuilder по кускам."""
    from util import html_to_entities

    plain, entities = html_to_entities(html_text)
    return MessageSpec(text=plain, entities=entities)


WARNING_EMOJI = "⚠️"
BULLET_MARK = "•"


class MessageBuilder:
    """Низкоуровневый билдер: пишет чанки текста и запоминает entities по UTF-16 offset.

    Поверх него — компонентные методы (section/line/bullet/warning/tip/divider/spacer),
    задающие ЕДИНЫЙ визуальный язык бота: одинаковый отступ вокруг заголовков, одинаковый
    вид предупреждений/советов и т.д. Правь оформление здесь — оно применится сразу во всех
    сообщениях, использующих эти методы, а не в каждой функции ui/*.py по отдельности.
    """

    def __init__(self):
        self._chunks = []
        self._entities = []
        self._has_content = False
        self._label_end = -1  # где кончилась последняя строка «**Подпись:** значение» (символы текста)
        self._header_end = -1  # где кончилась последняя подпись-заголовок без значения («**Утром:**», «**Причины:**»)

    @property
    def text(self) -> str:
        return "".join(self._chunks)

    def _ensure_gap_after_title(self, next_text: str):
        """Добавляет пустую строку после первой жирной строки экрана.

        Срабатывает только перед первым содержательным блоком. Поэтому обычные
        подписи внутри карточки не получают лишний отступ, а старые и новые
        способы сборки заголовка соблюдают одно правило автоматически.
        """
        if not str(next_text or "").strip():
            return
        current = self.text
        if not current.endswith("\n") or current.endswith("\n\n"):
            return
        first_break = current.find("\n")
        if first_break != len(current) - 1:
            return
        first_line_length = u16_len(current[:first_break])
        has_bold_title = any(
            entity.type == MessageEntity.BOLD and entity.offset < first_line_length
            for entity in self._entities
        )
        if has_bold_title:
            self._chunks.append("\n")

    def add(self, text: str, entity_type=None):
        self._ensure_gap_after_title(text)
        offset = u16_len(self.text)
        self._chunks.append(text)
        if entity_type and text:
            self._entities.append(MessageEntity(entity_type, offset, u16_len(text)))
        if text.strip():
            self._has_content = True
        return self

    def text_line(self, text: str):
        return self.add(text)

    def bold(self, text: str):
        return self.add(text, MessageEntity.BOLD)

    def italic(self, text: str):
        return self.add(text, MessageEntity.ITALIC)

    def quote(self, text: str):
        return self.add(text, MessageEntity.BLOCKQUOTE)

    @contextmanager
    def expandable(self):
        """Всё, что добавлено внутри `with b.expandable():`, — сворачиваемая цитата Telegram
        (видны первые строки, остальное — по нажатию). Пробелы и переводы строк по краям не входят."""
        start = len(self.text)
        yield self
        text = self.text
        tail = text[start:]
        begin = start + len(tail) - len(tail.lstrip())
        end = len(text.rstrip())
        if end > begin:
            self._entities.append(MessageEntity(
                MessageEntity.EXPANDABLE_BLOCKQUOTE, u16_len(text[:begin]), u16_len(text[begin:end])))

    def link(self, text: str, url: str):
        self._ensure_gap_after_title(text)
        offset = u16_len(self.text)
        self._chunks.append(text)
        if text:
            entity = MessageEntity(MessageEntity.TEXT_LINK, offset, u16_len(text), url=url)
            self._entities.append(entity)
            self._has_content = True
        return self

    def bold_link(self, text: str, url: str):
        """Жирный текст со спрятанной ссылкой."""
        self._ensure_gap_after_title(text)
        offset = u16_len(self.text)
        self._chunks.append(text)
        if text:
            length = u16_len(text)
            self._entities.append(MessageEntity(MessageEntity.BOLD, offset, length))
            self._entities.append(MessageEntity(MessageEntity.TEXT_LINK, offset, length, url=url))
            self._has_content = True
        return self

    def blank(self):
        return self.add("\n\n")

    def newline(self):
        return self.add("\n")

    def _ensure_blank_line(self):
        """Гарантирует ровно одну пустую строку перед следующим блоком, независимо от того,
        сколько переносов строк уже висит в хвосте буфера (0, 1 или больше)."""
        if not self._has_content:
            return self
        text = self.text
        trailing_newlines = len(text) - len(text.rstrip("\n"))
        needed = 2 - trailing_newlines
        if needed > 0:
            self.add("\n" * needed)
        return self

    # ---------- компоненты: единый визуальный язык бота ----------

    def section(self, title: str):
        """Заголовок раздела: bold-строка. Сама расставляет отступы —
        ровно одну пустую строку перед собой (если после неё уже что-то было) и перевод строки после."""
        self._ensure_blank_line()
        self.bold(title)
        self.newline()
        return self

    def title(self, title: str):
        """Главный заголовок экрана с обязательной пустой строкой после него."""
        self.bold(title)
        self.blank()
        return self

    def label(self, title: str, content=None, *, lowercase: bool = True):
        """Жирная подпись с двоеточием и необязательным текстом в той же строке.

        Это единая точка оформления конструкций вида ``Надень: ...`` во всех
        Telegram-карточках. Двоеточие входит в bold-entity; обычная фраза после
        него по умолчанию начинается со строчной буквы.
        """
        self._gap_after_label()
        title = str(title or "").strip().rstrip(":") + ":"
        self.bold(title)
        if content is not None:
            content = str(content).strip()
            if content:
                if lowercase:
                    content = lower_initial(content)
                self.text_line(f" {content}")
        return self

    def labeled_line(self, title: str, content=None, *, lowercase: bool = True):
        """label(), завершённый переводом строки. Строки с подписью подряд разделяются пустой строкой."""
        self.label(title, content, lowercase=lowercase)
        self.newline()
        self._label_end = len(self.text)
        if content is None or not str(content).strip():
            self._header_end = self._label_end
        return self

    def labeled_list(self, title: str, items, *, lowercase: bool = False):
        """Подпись и список: один элемент — в той же строке («**Не хватает:** зелень»), два и больше — с новой строки
        пунктами «• » («**Популярное рядом:**», ниже «• Kehlani», «• WWE»). Пустой список — ничего."""
        items = [str(item).strip() for item in items or () if str(item or "").strip()]
        if len(items) == 1:
            return self.labeled_line(title, items[0], lowercase=lowercase)
        if items:
            self.labeled_line(title)
            for item in items:
                self.bullet(item)
        return self

    def _gap_after_label(self):
        """Предыдущая строка — тоже «**Подпись:** значение»: одна пустая строка между ними, так читается легче. Под
        подписью-заголовком без значения строки идут одним блоком до пустой строки.
        Значок в начале строки («🚲 ») уже стоит — пустая строка встаёт перед ним, entities после неё сдвигаются."""
        text = self.text
        line_start = text.rfind("\n") + 1
        if self._label_end <= 0 or line_start != self._label_end:
            return
        if self._header_end > 0 and "\n\n" not in text[self._header_end - 1:]:
            return  # строки под подписью-заголовком («🌤️ Утром:» → «Температура:», «Осадки:») — одним блоком
        if line_start == len(text):
            self.add("\n")
            return
        shift_from = u16_len(text[:line_start])
        self._chunks = [text[:line_start], "\n", text[line_start:]]
        self._entities = [
            entity if entity.offset < shift_from else MessageEntity(
                entity.type, entity.offset + 1, entity.length, url=entity.url, user=entity.user,
                language=entity.language, custom_emoji_id=entity.custom_emoji_id)
            for entity in self._entities
        ]

    def line(self, text: str):
        """Обычная строка контента раздела."""
        self.text_line(text)
        self.newline()
        return self

    def bullet(self, text: str):
        """Пункт списка: '• текст'."""
        self.text_line(f"{BULLET_MARK} {text}")
        self.newline()
        return self

    def warning(self, text: str, emoji: str = WARNING_EMOJI):
        """Блок-предупреждение: 'emoji жирный текст' отдельной строкой с отступами вокруг."""
        self._ensure_blank_line()
        self.text_line(f"{emoji} ")
        self.bold(text)
        self.newline()
        return self

    def spacer(self):
        """Явный контроль пустой строки, когда авто-отступов section()/warning() недостаточно."""
        return self._ensure_blank_line()

    def embed(self, msg: MessageSpec):
        """Вставляет уже готовый MessageSpec (text+entities) из другой функции — например
        встроить отдельно собранное штормовое предупреждение внутрь прогноза погоды.
        Сдвигает offset каждой entity на текущую позицию (в UTF-16 units), ничего не
        парсит заново. Сама расставляет отступ перед собой, как section()/warning()."""
        self._ensure_blank_line()
        offset = u16_len(self.text)
        self._chunks.append(msg.text)
        for e in (msg.entities or []):
            self._entities.append(MessageEntity(e.type, e.offset + offset, e.length, url=getattr(e, "url", None)))
        if msg.text.strip():
            self._has_content = True
        return self

    def build(self, reply_markup=None, parse_mode=None) -> MessageSpec:
        return MessageSpec(
            text=self.text,
            entities=self._entities,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )

    def build_stripped(self, reply_markup=None, parse_mode=None) -> MessageSpec:
        """Обрезает края и пересчитывает entities в UTF-16 координатах.

        Некоторые карточки начинают строку с необязательного флага. Если флаг пуст,
        остаётся ведущий пробел; обычный ``str.strip`` удалял его, но прежде не сдвигал
        entities и мог поставить начало bold/link внутрь surrogate pair следующего emoji.
        """
        msg = self.build(reply_markup=reply_markup, parse_mode=parse_mode)
        original = msg.text
        stripped = original.strip()
        leading_text = original[:len(original) - len(original.lstrip())]
        leading = u16_len(leading_text)
        total = u16_len(stripped)
        adjusted = []
        for entity in msg.entities or []:
            start = max(0, entity.offset - leading)
            end = min(total, entity.offset + entity.length - leading)
            if end <= start:
                continue
            adjusted.append(MessageEntity(
                entity.type, start, end - start, url=getattr(entity, "url", None),
            ))
        msg.text = stripped
        msg.entities = adjusted
        return msg
