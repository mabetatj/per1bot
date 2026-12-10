"""
Юзербот-репостер для GitHub Actions:
- берёт ТОЛЬКО новые посты из каналов-источников;
- для каждого поста шанс пересылки PROBABILITY (34%);
- перед публикацией ждёт случайные 7–35 минут;
- вырезает ссылки на каналы-источники в последних 4 строках;
- убирает вшитые гиперссылки (текст остаётся обычным);
- добавляет подпись «Обозреватель» со скрытой ссылкой;
- пропускает посты, где одна и та же ссылка встречается 2+ раза
  (вшитые гиперссылки, обычные URL и username-ссылки считаются вместе);
- работает через StringSession, все данные — из переменных окружения;
- локальный bootstrap: BOOTSTRAP=1 python reposter.py → печатает SESSION_STRING.
Библиотека: telethon>=1.36
"""
import asyncio
import logging
import os
import random
import re
import time
from collections import Counter
from urllib.parse import urlparse

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

# ==================== НАСТРОЙКИ (из env; локально можно задать .env-стилем) ====================
# TODO(юзербот): заполните Secrets в GitHub — API_ID, API_HASH, SESSION_STRING,
# SOURCE_CHANNELS, MAIN_CHANNEL, CHANNEL_LINKS, GH_TOKEN.
API_ID = int(os.environ["API_ID"]) if os.environ.get("API_ID") else 0            # TODO(юзербот)
API_HASH = os.environ.get("API_HASH", "")                                        # TODO(юзербот)

SOURCE_CHANNELS = [
    int(x) for x in os.environ.get("SOURCE_CHANNELS", "").replace(" ", "").split(",") if x
]

MAIN_CHANNEL = int(os.environ["MAIN_CHANNEL"]) if os.environ.get("MAIN_CHANNEL") else 0  # TODO(юзербот)

CHANNEL_LINKS = [x.strip() for x in os.environ.get("CHANNEL_LINKS", "").split(",") if x.strip()]

PROBABILITY = float(os.environ.get("PROBABILITY", "0.34"))
DELAY_MIN = int(os.environ.get("DELAY_MIN", str(7 * 60)))     # сек
DELAY_MAX = int(os.environ.get("DELAY_MAX", str(35 * 60)))    # сек
SIGNATURE_URL = os.environ.get("SIGNATURE_URL", "https://t.me/+s_C_UdwWklQzZDBh")
SIGNATURE_WORD = os.environ.get("SIGNATURE_WORD", "Обозреватель")

# GitHub Actions: само-триггер нового job до лимита 6ч
GH_TOKEN = os.environ.get("GH_TOKEN", "")
GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "mabetatj/per1bot")
WORKFLOW_FILE = os.environ.get("WORKFLOW_FILE", "bot.yml")
MAX_LIFETIME = int(os.environ.get("MAX_LIFETIME", str(int(5.5 * 3600))))
BOOTSTRAP = os.environ.get("BOOTSTRAP") == "1"
# ===================================================

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("reposter")

_session_string = os.environ.get("SESSION_STRING", "")
client = TelegramClient(
    StringSession(_session_string) if _session_string else StringSession(),
    API_ID if API_ID else 1,   # заглушка, чтобы клиент создавался до заполнения секретов
    API_HASH or "placeholder",
)

START_TIME = time.time()
SEEN_IDS: set[int] = set()

# ---- чистка ссылок на источники в последних 4 строках ----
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
    tail_start = max(0, len(lines) - 4)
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

# ---- розыгрыш шанса ----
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

# ---- само-перезапуск для GitHub Actions ----
async def trigger_restart() -> bool:
    """Триггерит новый запуск workflow через GitHub API. True — успех."""
    if not GH_TOKEN:
        log.warning("GH_TOKEN не задан — само-перезапуск невозможен")
        return False
    import aiohttp
    url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/actions/workflows/{WORKFLOW_FILE}/dispatches"
    try:
        async with aiohttp.ClientSession() as s:
            r = await s.post(
                url,
                headers={
                    "Authorization": f"Bearer {GH_TOKEN}",
                    "Accept": "application/vnd.github+json",
                },
                json={"ref": os.environ.get("GITHUB_REF_NAME", "main")},
                timeout=aiohttp.ClientTimeout(total=30),
            )
            if r.status in (204, 200):
                log.info("Само-перезапуск триггерен (HTTP %s)", r.status)
                return True
            log.error("GitHub API вернул %s: %s", r.status, await r.text())
    except Exception:
        log.exception("Не удалось триггернуть перезапуск")
    return False

async def restart_timer():
    await asyncio.sleep(MAX_LIFETIME)
    ok = await trigger_restart()
    if ok:
        log.info("Завершаю job: перезапуск уже триггерен")
        await client.disconnect()
    else:
        # попытка позже — резерв перед жёстким лимитом
        await asyncio.sleep(300)
        await trigger_restart()
        log.info("Повторная попытка триггера выполнена; завершаюсь")
        await client.disconnect()

# ---- bootstrap: одноразовый локальный вход ----
async def bootstrap():
    await client.start()
    me = await client.get_me()
    log.info("Вход выполнен как %s", me.username or me.first_name)
    print("\n================ SESSION_STRING (скопируйте в GitHub Secrets) ================")
    print(client.session.save())
    print("================================================================================\n")
    await client.disconnect()

async def main():
    # валидация конфигурации до старта
    missing = [n for n, v in [
        ("API_ID", API_ID), ("API_HASH", API_HASH), ("MAIN_CHANNEL", MAIN_CHANNEL),
    ] if not v]
    if not SOURCE_CHANNELS:
        missing.append("SOURCE_CHANNELS")
    if missing:
        log.error("Не заполнены Secrets/env: %s — бот не может стартовать", ", ".join(missing))
        raise SystemExit(1)

    await client.start()
    me = await client.get_me()
    log.info("Юзербот запущен: %s (шанс %.0f%%, задержка %d–%d мин)",
             me.username or me.first_name, PROBABILITY * 100, DELAY_MIN // 60, DELAY_MAX // 60)
    if os.environ.get("GITHUB_ACTIONS") == "1":
        asyncio.create_task(restart_timer())
    await client.run_until_disconnected()

if __name__ == "__main__":
    if BOOTSTRAP:
        asyncio.run(bootstrap())
    else:
        asyncio.run(main())