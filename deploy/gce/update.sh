#!/usr/bin/env bash
# Автообновление morning-bot на VM (запускается таймером morning-bot-update от root):
# fetch → при новых коммитах pip (если изменился requirements.txt) → fast-forward → restart → полминуты смотрим, что бот жив;
# упал — возвращаем прошлую версию, плохой коммит больше не ставим и пишем владельцу в Telegram.
# Установлен копией в /usr/local/sbin, чтобы root не исполнял файл, доступный на запись пользователю bot.
set -euo pipefail

REPO=/opt/morning-bot
VENV=/opt/morning-bot-venv
ENV_FILE=/etc/morning-bot.env
BAD=/var/lib/morning-bot-update.bad  # коммит, с которым бот не запустился
WATCH=30
git_bot() { runuser -u bot -- git -C "$REPO" "$@"; }

# Пакеты той версии, на которую переходим, — только если они другие.
packages() {
    git_bot diff --quiet "$1" "$2" -- requirements.txt && return 0
    local tmp
    tmp=$(mktemp)
    git_bot show "$2:requirements.txt" > "$tmp"
    chmod 644 "$tmp"
    runuser -u bot -- "$VENV/bin/pip" install --quiet -r "$tmp" || { rm -f "$tmp"; return 1; }
    rm -f "$tmp"
}

# Перезапуск и наблюдение. Упавшего бота systemd поднимает сам, поэтому смотрим и на число перезапусков.
starts() {
    systemctl restart morning-bot || return 1
    local before second
    before=$(systemctl show -p NRestarts --value morning-bot)
    for ((second = 0; second < WATCH; second++)); do
        sleep 1
        systemctl is-active --quiet morning-bot || return 1
        [ "$(systemctl show -p NRestarts --value morning-bot)" = "$before" ] || return 1
    done
}

# Значение из env-файла: читаем строку, а не выполняем файл.
value() { sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed -E "s/^([\"'])(.*)\1\$/\2/"; }

# Сообщение владельцу. Адрес с токеном уходит через stdin: в списке процессов и в журнале его нет.
tell() {
    local token chat
    token=$(value TELEGRAM_TOKEN)
    chat=$(value ADMIN_CHAT_ID)
    [ -n "$chat" ] || chat=$(value CHAT_ID)
    printf 'url = "https://api.telegram.org/bot%s/sendMessage"\ndata-urlencode = "chat_id=%s"\ndata-urlencode = "text=%s"\n' \
        "$token" "$chat" "$1" | curl --silent --fail --max-time 20 --output /dev/null --config -
}

git_bot fetch --quiet origin
LOCAL=$(git_bot rev-parse HEAD)
REMOTE=$(git_bot rev-parse '@{u}')
[ "$LOCAL" = "$REMOTE" ] && exit 0
[ "$REMOTE" = "$(cat "$BAD" 2>/dev/null || true)" ] && exit 0

# Зависимости ставим до переключения кода: если pip упадёт, бот останется на старой версии,
# а следующий запуск таймера повторит попытку.
packages "$LOCAL" "$REMOTE"
git_bot merge --ff-only --quiet "$REMOTE"
if starts; then
    echo "morning-bot updated ${LOCAL:0:7} -> ${REMOTE:0:7}"
    exit 0
fi

echo "morning-bot ${REMOTE:0:7} does not start, back to ${LOCAL:0:7}"
git_bot reset --keep --quiet "$LOCAL"
packages "$REMOTE" "$LOCAL" || echo "pip: packages of ${LOCAL:0:7} are not restored"
if starts; then
    text="Не получилось обновить бота: версия ${REMOTE:0:7} не запускается. Вернул прошлую версию ${LOCAL:0:7}, бот работает. Поставлю следующий коммит."
else
    text="Не получилось обновить бота: версия ${REMOTE:0:7} не запускается. Прошлая версия тоже не запускается. Посмотри журнал на сервере: journalctl -u morning-bot"
fi
# Telegram недоступен — упасть могла сеть, а не код: коммит не помечаем, таймер попробует ещё раз.
if tell "$text"; then echo "$REMOTE" > "$BAD"; fi
