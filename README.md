# per1bot

Юзербот-репостер на Telethon: копирует новые посты из ваших Telegram-каналов
в основной канал без плашки «Переслано», вырезая ссылки на источники.

## Возможности

- Только **новые** посты (вышедшие после запуска бота);
- Шанс пересылки каждого поста — **34%** (`PROBABILITY`);
- Случайная задержка **7–35 минут** перед публикацией каждого поста;
- Вырезание ссылок на каналы-источники в последних 3 строках поста;
- Снятие вшитых гиперссылок (текст остаётся, ссылка исчезает);
- Подпись «Обозреватель» со скрытой ссылкой в конце каждого поста;
- Поддержка альбомов (группы медиа), проверка поста на удаление перед публикацией.

## Установка

1. Получите `API_ID` и `API_HASH` на https://my.telegram.org (API development tools).
2. Впишите их и настройки каналов в `reposter.py` (блок НАСТРОЙКИ).
3. Ваш аккаунт должен быть подписан на каналы-источники и быть админом основного канала.

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python reposter.py
```

При первом запуске введите номер телефона и код подтверждения —
сессия сохранится в `reposter_session.session` (не коммитить!).

## Запуск на сервере (systemd)

```ini
[Unit]
Description=Telegram repost userbot
After=network-online.target

[Service]
WorkingDirectory=/opt/per1bot
ExecStart=/opt/per1bot/venv/bin/python reposter.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now per1bot
journalctl -u per1bot -f
```

## Безопасность

- `.session` — это логин вашего аккаунта. Храните с правами 600, не коммитьте (уже в .gitignore).
- Для теста ставьте `DELAY_MIN = 10`, `DELAY_MAX = 30`, `PROBABILITY = 1.0`.
