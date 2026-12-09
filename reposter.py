"""
Юзербот-репостер:
- берёт ТОЛЬКО новые посты из каналов-источников;
- для каждого поста шанс пересылки 34%;
- перед публикацией ждёт случайные 7–35 минут;
- вырезает ссылки на каналы-источники в последних 3 строках;
- убирает вшитые гиперссылки (текст остаётся обычным);
- добавляет подпись «Обозреватель» со скрытой ссылкой;
- пропускает посты, где одна и та же ссылка встречается 2+ раза
  (вшитые гиперссылки, обычные URL и username-ссылки считаются вместе).
Библиотека: telethon>=1.36
"""
import asyncio
import logging
import random
import re
import time
from collections import Counter
from urllib.parse import urlparse

from telethon import TelegramClient, events
from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

# ==================== НАСТРОЙКИ ====================
API_ID = 12345                 # https://my.telegram.org → API development tools
API_HASH = "abcdef123456"      # оттуда же

SOURCE_CHANNELS = [
    -1002041552990,
    -1002357785295,
    -1001208526041,
    -1001752992242,
    -1001568170043,
]

MAIN_CHANNEL = -1003638616508

CHANNEL_LINKS = [                   # ссылки на источники для чистки последних строк
    "@channel_one",                 # TODO: впишите реальные username ваших каналов
    "@channel_two",
]

PROBABILITY = 0.34          # шанс переслать каждый пост (34%)
DELAY_MIN = 7 * 60          # мин. задержка, сек
DELAY_MAX = 35 * 60         # макс. задержка, сек
SIGNATURE_URL = "https://t.me/+s_C_UdwWklQzZDBh"
SIGNATURE_WORD = "Обозреватель"
# ===================================================

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("reposter")

client = TelegramClient("reposter_session", API_ID, API_HASH)

START_TIME = time.time()
SEEN_IDS: set[int] = set()

# ---- чистка ссылок на источники в последних 3 строках ----
def _normalize(s: str) -> str:
    s = s.strip().lower()
    s = re.sub(r"^https?://(www\.)?t\.me/", "t.me/", s)
    s = re.sub(r"^@", "", s)
    return s

_LINK_TARGETS = {_normalize(l).replace("t.me/", "") for l in CHANNEL_LINKS}

def is_our_channel_link(line: str) -> bool:
    l = line.strip().lower()
    if not l or len(l) > 60:
        return False
    if not re.match(r"^(@[\w]+|(https?://)?(www\.)?(t|telegram)\.me/[\w]+)$", l):
        return False
    m = re.search(r"(?:t|telegram)\.me/([\w]+)", l) or re.match(r"@([\w]+)", l)
    return bool(m and m.group(1).lower() in _LINK_TARGETS)

_TRASH = ("", "---", "—", "–", "•", "***", "━━━", "═══", "•••")

def clean_text(text: str | None) -> str | None:
    if not text:
        return text
    lines = text.rstrip().split("\n")
    tail_start = max(0, len(lines) - 3)
    for i in range(len(lines) - 1, tail_start - 1, -1):
        if is_our_channel_link(lines[i]):
            del lines[i:]
            break
    while lines and lines[-1].strip().lower() in _TRASH:
        lines.pop()
    return "\n".join(lines).strip() or None

# ---- снятие вшитых гиперссылок ----
def strip_link_entities(entities) -> list | None:
    if not entities:
        return None
    cleaned = [e for e in entities if not isinstance(e, (MessageEntityTextUrl, MessageEntityUrl))]
    return cleaned or None

# ---- подпись «Обозреватель» ----
def add_signature(text: str | None, entities: list | None):
    text = text or ""
    prefix = "\n\n" if text else ""
    new_text = text + prefix + SIGNATURE_WORD
    all_entities = list(entities) if entities else []
    offset = len((text + prefix).encode("utf-16-le")) // 2
    all_entities.append(MessageEntityTextUrl(
        offset=offset, length=len(SIGNATURE_WORD), url=SIGNATURE_URL
    ))
    return new_text, all_entities

# ---- детекция дублирующихся ссылок ----
def _norm_url(url: str) -> str | None:
    """Приводит ссылку к каноническому виду для сравнения."""
    if not url:
        return None
    u = url.strip().lower()
    # username-ссылки: @chan, t.me/chan, telegram.me/chan
    m = re.match(r"^@([\w]+)$", u) or re.match(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/([\w]+)$", u)
    if m:
        return "tg:" + m.group(1)
    if u.startswith("@"):
        return "tg:" + u[1:]
    # обычные URL
    if not re.match(r"^[a-z][a-z0-9+.-]*://", u):
        u = "http://" + u
    try:
        p = urlparse(u)
    except ValueError:
        return u
    host = p.netloc.removeprefix("www.")
    path = p.path.rstrip("/")
    return f"{host}{path}{'?' + p.query if p.query else ''}{'#' + p.fragment if p.fragment else ''}"

_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>()\[\]]+"          # URL со схемой/www
    r"|(?:t|telegram)\.me/[\w]+"                  # t.me/..., telegram.me/...
    r"|@[\w]{3,}"                                 # username-ссылки
    r"|\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+(?:/[^\s<>()\[\]]*)?"  # голый домен с путём
)

def has_duplicate_links(text: str | None, entities) -> bool:
    """True, если какая-либо ссылка (вшитая гиперссылка, обычный URL
    или username-ссылка) встречается в посте 2 и более раз."""
    urls: list[str] = []

    # 1) вшитые гиперссылки
    if entities:
        for e in entities:
            u = getattr(e, "url", None)
            if u:
                n = _norm_url(u)
                if n:
                    urls.append(n)

    # 2) обычные ссылки в тексте
    if text:
        for m in _URL_RE.finditer(text):
            n = _norm_url(m.group(0))
            if n:
                urls.append(n)

    if not urls:
        return False
    dupes = {u for u, c in Counter(urls).items() if c >= 2}
    if dupes:
        log.info("Найдены дублирующиеся ссылки %s — пост будет пропущен", list(dupes))
        return True
    return False

# ---- розыгрыш 34% ----
def should_repost(chat_id: int, msg_id: int) -> bool:
    roll = random.random()
    won = roll < PROBABILITY
    log.info("Пост %s/%s: розыгрыш %.1f%% → %s",
             chat_id, msg_id, roll * 100, "БЕРЁМ" if won else "пропускаем")
    return won

# ---- публикация с задержкой ----
async def publish_with_delay(chat_id: int, msg_id: int, send_coro_factory):
    delay = random.randint(DELAY_MIN, DELAY_MAX)
    log.info("Пост %s/%s: жду %d мин %d сек", chat_id, msg_id, delay // 60, delay % 60)
    await asyncio.sleep(delay)
    try:
        msgs = await client.get_messages(chat_id, ids=msg_id)
        empty = False
        if msgs is None:
            empty = True
        elif isinstance(msgs, list):
            empty = msgs[0] is None or msgs[0].empty
        else:
            empty = msgs.empty
        if empty:
            log.info("Пост %s/%s удалён из источника — пропущен", chat_id, msg_id)
            return
    except Exception:
        log.warning("Не удалось перепроверить пост %s/%s, публикую как есть", chat_id, msg_id)
    try:
        await send_coro_factory()
        log.info("Пост %s/%s опубликован", chat_id, msg_id)
    except Exception:
        log.exception("Ошибка публикации поста %s/%s", chat_id, msg_id)

# ---- хендлеры ----
@client.on(events.Album(chats=SOURCE_CHANNELS))
async def on_album(event):
    first = event.messages[0]
    if first.date.timestamp() < START_TIME:
        return
    key = event.chat_id * 10**12 + first.id
    if key in SEEN_IDS:
        return
    SEEN_IDS.add(key)

    if has_duplicate_links(first.text, first.entities):
        log.info("Альбом id=%s: дублирующиеся ссылки — пропущен", first.id)
        return

    if not should_repost(event.chat_id, first.id):
        return

    medias = [m.media for m in event.messages]
    caption = clean_text(first.text)
    entities = strip_link_entities(first.entities)
    chat_id = event.chat_id

    async def send():
        sig_text, sig_entities = add_signature(caption, entities)
        await client.send_file(MAIN_CHANNEL, medias,
                               caption=sig_text, formatting_entities=sig_entities)

    asyncio.create_task(publish_with_delay(chat_id, first.id, send))

@client.on(events.NewMessage(chats=SOURCE_CHANNELS, incoming=True))
async def on_post(event):
    msg = event.message
    if msg.grouped_id:
        return
    if msg.date.timestamp() < START_TIME:
        return
    key = event.chat_id * 10**12 + msg.id
    if key in SEEN_IDS:
        return
    SEEN_IDS.add(key)

    if has_duplicate_links(msg.text, msg.entities):
        log.info("Пост id=%s: дублирующиеся ссылки — пропущен", msg.id)
        return

    if not should_repost(event.chat_id, msg.id):
        return

    cleaned = clean_text(msg.text)
    entities = strip_link_entities(msg.entities)
    if not cleaned and not msg.media:
        log.info("Пост id=%s пуст после чистки — пропущен", msg.id)
        return
    chat_id = event.chat_id
    media = msg.media

    async def send():
        sig_text, sig_entities = add_signature(cleaned, entities)
        if media:
            await client.send_file(MAIN_CHANNEL, media,
                                   caption=sig_text, formatting_entities=sig_entities)
        else:
            await client.send_message(MAIN_CHANNEL, sig_text,
                                      formatting_entities=sig_entities)

    asyncio.create_task(publish_with_delay(chat_id, msg.id, send))

async def main():
    await client.start()
    me = await client.get_me()
    log.info("Юзербот запущен: %s", me.username or me.first_name)
    await client.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())