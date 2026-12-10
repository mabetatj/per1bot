# per1bot

Юзербот-репостер на Telethon: копирует новые посты из ваших Telegram-каналов
в основной канал без плашки «Переслано». Работает на GitHub Actions 24/7.

## Возможности

- Только **новые** посты (вышедшие после запуска);
- Шанс пересылки каждого поста — **34%** (`PROBABILITY`);
- Случайная задержка **7–35 минут** перед публикацией каждого поста;
- Вырезание ссылок на каналы-источники в последних **4** строках поста;
- Снятие вшитых гиперссылок (текст остаётся, ссылки не кликабельны);
- Пропуск постов с **дублирующимися ссылками** (одна и та же ссылка 2+ раз
  в любых формах: вшитая гиперссылка, обычный URL, @username, t.me);
- Подпись «Обозреватель» со скрытой ссылкой в конце каждого поста;
- Альбомы копируются целиком; проверка поста на удаление перед публикацией.

## Запуск на GitHub Actions

1. Репозиторий — публичный (обязательное условие: на Free-тарифе приватные
   репо имеют всего 2000 минут Actions в месяц, а 24/7 требует ~43 000).
   Секреты при этом не раскрываются — GitHub их маскирует в логах.

2. **Secrets** (Settings → Secrets and variables → Actions → New repository secret):

   | Secret | Значение |
   |---|---|
   | `API_ID` | id с https://my.telegram.org (API development tools) |
   | `API_HASH` | hash оттуда же |
   | `SESSION_STRING` | строка сессии (получить через bootstrap, см. ниже) |
   | `SOURCE_CHANNELS` | id каналов-источников через запятую: `-1002041552990,-1002357785295,...` |
   | `MAIN_CHANNEL` | id основного канала: `-1003638616508` |
   | `CHANNEL_LINKS` | ссылки источников через запятую: `@chan1,t.me/chan2` (для чистки хвостов) |
   | `GH_TOKEN` | Personal Access Token с правом `workflow` (для само-перезапуска job'а) |
   | `PROBABILITY` *(опц.)* | по умолчанию `0.34` |
   | `DELAY_MIN` / `DELAY_MAX` *(опц.)* | секунды, по умолчанию `420` / `2100` |

3. **Bootstrap — получить SESSION_STRING локально, один раз:**

   ```bash
   pip install -r requirements.txt
   BOOTSTRAP=1 API_ID=ваш_id API_HASH=ваш_hash python reposter.py
   # введите телефон и код → скрипт напечатает SESSION_STRING
   # скопируйте её в Secret SESSION_STRING
   ```

4. Actions → per1bot → Run workflow. Готово.

### Как устроен цикл

- Один job живёт 5.5 часа, затем **сам триггерит** новый запуск workflow
  через GitHub API (нужен `GH_TOKEN`) и завершается — не упираясь в лимит 6ч.
- Страховочный `schedule` (каждые 6ч) перезапускает бота, даже если
  само-триггер не сработал.
- Между job'ами пауза 1–2 минуты — редкие посты в этом окне могут опоздать
  на пару минут (они не теряются: поймаются новым job'ом).

### Важно про файл workflow

Файл `bot-workflow.yml` в корне — это заготовка. GitHub запускает workflows
только из `.github/workflows/`. Чтобы включить: перенесите файл командой
`mkdir -p .github/workflows && git mv bot-workflow.yml .github/workflows/bot.yml`
и закоммитьте (или создайте файл вручную через веб-интерфейс GitHub:
Add file → Create new file → путь `.github/workflows/bot.yml`).

## Локальный запуск (для теста)

```bash
export API_ID=... API_HASH=... SESSION_STRING=...
export SOURCE_CHANNELS=-1002041552990,-1002357785295
export MAIN_CHANNEL=-1003638616508
export CHANNEL_LINKS=@chan1,@chan2
python reposter.py
```

Для быстрого теста: `PROBABILITY=1.0 DELAY_MIN=10 DELAY_MAX=30 python reposter.py`.

## Безопасность

- Все секреты — только в GitHub Secrets (маскируются в логах) или локально в env.
- `.session` файлы не коммитятся (в `.gitignore`).
- GitHub формально не разрешает постоянные процессы в Actions — используйте на свой риск.
