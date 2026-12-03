# RUNBOOK — эксплуатация realty-bot

Инструкция для VPS: установка, systemd, база, бэкапы, бюджет LLM, блокировки площадок, логи и откат.

Рассчитана на Ubuntu 24.04, Python 3.12, systemd и один сервер. Все команды — из bash, если не указано иное.

## 0. Нормальный режим

- `realtybot.service` — Telegram-бот, long polling, работает постоянно.
- `realtybot-cycle.timer` — запускает `cli.py cycle` каждые 30 минут.
- БД — `/opt/realtybot/data/realty.sqlite3`.
- Жёсткий лимит LLM — 1.0 CNY, задан в коде.
- Время сервера — `Europe/Belgrade`, чтобы логи и расписание совпадали с местным временем.
- Минимальный VPS: 2 vCPU, 4 ГБ RAM, 10 ГБ диска. Для четырёх браузерных площадок лучше 8 ГБ: Chromium на 2 ГБ может падать.

## 1. Установка на VPS

### 1.1. Пакеты и пользователь

```bash
sudo apt update
sudo apt install -y python3.12 python3.12-venv python3-pip sqlite3 curl nano rsync
sudo timedatectl set-timezone Europe/Belgrade

sudo useradd --system --create-home --home-dir /opt/realtybot \
  --shell /bin/bash realtybot
```

Проверка:

```bash
python3.12 --version     # Python 3.12.x
timedatectl | grep 'Time zone'
```

### 1.2. Код

Скопируйте каталог проекта на сервер любым способом (git/scp/rsync). Пример через промежуточный каталог:

```bash
# на локальной машине
scp -r ./realty-bot user@server:/tmp/realty-bot

# на сервере
sudo rsync -a --exclude .venv --exclude data --exclude .env \
  /tmp/realty-bot/ /opt/realtybot/
sudo chown -R realtybot:realtybot /opt/realtybot
```

`data/` и `.env` специально не копируются: БД создаётся заново, секреты заводятся на сервере.

### 1.3. Виртуальное окружение

```bash
sudo -iu realtybot
cd /opt/realtybot

python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install playwright

exit
```

Браузерные зависимости ставятся от root, сам Chromium — от пользователя `realtybot`, чтобы он попал в его домашний кэш:

```bash
sudo /opt/realtybot/.venv/bin/python -m playwright install-deps chromium
sudo -u realtybot -H /opt/realtybot/.venv/bin/python -m playwright install chromium
```

Проверка:

```bash
sudo -u realtybot -H /opt/realtybot/.venv/bin/python -c \
  "from playwright.sync_api import sync_playwright; print('playwright ok')"
```

### 1.4. `.env`

```bash
sudo -u realtybot sh -c 'test -f /opt/realtybot/.env || cp /opt/realtybot/.env.example /opt/realtybot/.env'
sudo -u realtybot nano /opt/realtybot/.env
sudo chown realtybot:realtybot /opt/realtybot/.env
sudo chmod 600 /opt/realtybot/.env
```

Заполнить:

```dotenv
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat

TELEGRAM_BOT_TOKEN=123456:AA...
TELEGRAM_ADMIN_ID=123456789
TELEGRAM_CHANNEL_ID=-100123456789

MOCK_LLM=0
PROXY_URL=
```

Обязательно:

- `TELEGRAM_ADMIN_ID` — ваш numeric id, не `0`. При `0` бот отвечает любому, кто его найдёт.
- `TELEGRAM_BOT_TOKEN` — иначе `serve` падает с `TELEGRAM_BOT_TOKEN не задан в .env`.
- `PROXY_URL` пуст по умолчанию. Заполните, если площадка блокирует IP.
- `TELEGRAM_CHANNEL_ID` — канал для публикации. Бот должен быть админом с правом «Публикация сообщений». Принимается `@username`, `5749626883` и `-1005749626883`.
- `NEKRETNINE_PROXY` — необязательный прокси только для nekretnine (`http://user:pass@host:port`). Локально площадка идёт через реальный Chrome: окно уводится за экран (`-32000,-32000`), DataDome пропускает такой браузер и режет headless. На VPS без рабочего стола нужен `xvfb-run` либо этот прокси.

`.env` читается при старте процесса. После правки перезапускайте `realtybot.service`; `cycle` подхватит значения при следующем запуске.

## 2. Первый запуск и приёмка

Все команды — от `realtybot`, из каталога проекта:

```bash
sudo -iu realtybot
cd /opt/realtybot
. .venv/bin/activate
```

### 2.1. Инициализация и тесты

```bash
python cli.py init
python -m pytest -q
```

Ожидается:

- `БД готова: /opt/realtybot/data/realty.sqlite3`
- `100 passed` — тесты офлайн, без сети и LLM.

### 2.2. Локальный парсинг

```bash
python cli.py parse fixtures/oglasi_4014974.html --source oglasi
```

Ожидается JSON, в котором есть:

```text
"price_eur": 400.0
"area_m2": 45.0
"rooms": 2.0
"opstina": "Чукарица"
"geo_precision": "exact"
```

Ниже JSON печатается карточка.

### 2.3. Дедуп

```bash
python cli.py dedup-demo
```

Ожидается:

```text
oglasi vs 4zida: 0.974 ...
лучший дубль: 4zida оценка: 0.974
спорных: 0
```

Второе объявление (`halooglasi`) отсекается блокингом: другие комнаты, площадь, цена и општина.

### 2.4. Бюджет

```bash
python cli.py budget
```

На чистой БД:

```text
Лимит: 1.00 CNY
Потрачено: 0.0000 CNY
Остаток: 1.0000 CNY
```

### 2.5. Один проход без LLM

```bash
python cli.py cycle --sources oglasi --limit 5
```

Ожидается JSON со статистикой:

```json
{"fetched": ..., "parsed": ..., "filtered": ..., "new_properties": ...,
 "merged_into_existing": ..., "borderline": ..., "skipped_known": ..., "errors": 0}
```

`errors: 0` на oglasi — норма. Если ошибки, смотрите `journalctl` или запустите с `-v`.

`skipped_known` — ссылки, которые уже видели за последние 24 часа и не скачивали повторно. На первом запуске по чистой БД он равен 0; при повторном цикле в тот же день это нормально.

Затем:

```bash
python cli.py report
```

Печатаются неотправленные карточки. `report` не отправляет их в Telegram и не помечает отправленными. Пометить можно так:

```bash
python cli.py report --mark-sent
```

Проверьте карточки глазами до `--mark-sent`: повторно они уже не появятся.

### 2.6. HTTP-источники и браузер

`cityexpert`, `4zida` и `halooglasi` сейчас тянутся через HTTP (curl_cffi/httpx). Проверка:

```bash
python cli.py cycle --sources cityexpert --limit 2
```

Если HTTP вернул оболочку без данных, `Fetcher` сам переключится на Playwright. Первый запуск Chromium дольше обычного. Если в логе `нужен browser-режим, но playwright не установлен` — вернитесь к 1.3.

`nekretnine` — единственный источник, которому браузер нужен по умолчанию, но он отдаёт 403 и выключен в `SITES` (`enabled=False`). В обычный цикл он не попадает; проверять только явно:

```bash
python cli.py cycle --sources nekretnine --limit 1
```

### 2.7. Канал

Проверка прав без публикации:

```bash
python cli.py post-check
```

Ожидается `канал доступен: -100...` и `бот админ и может публиковать`. Если бот не админ — добавить его в канал с правом «Публикация сообщений».

Первый реальный прогон лучше сделать на одном источнике и одном объявлении:

```bash
python cli.py cycle --sources oglasi --limit 1
```

В статистике должен появиться `"posted": 1`, в канале — альбом с подписью. Если фото не пришли, в логе будет `опубликован текст без фото` — значит Telegram не смог забрать картинки по ссылке и загрузка тоже не прошла.

Отключить публикацию, не останавливая парсинг:

```bash
python cli.py cycle --sources oglasi --limit 1 --no-post
```

Или из бота: `/post_off` и `/post_on`.

Внеплановый прогон из бота: `/run` (все площадки, до 10 карточек с каждой) или `/run 20`. Парсинг идёт отдельным процессом, бот отвечает сразу и присылает итог по завершении. Если таймер уже запустил цикл, `/run` вернёт «цикл уже идёт» — это защита через `data/cycle.lock` с TTL 30 минут.

## 3. systemd

### 3.1. Юнит бота

`/etc/systemd/system/realtybot.service`:

```ini
[Unit]
Description=realty-bot Telegram long polling
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=realtybot
Group=realtybot
WorkingDirectory=/opt/realtybot
Environment=HOME=/opt/realtybot
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONIOENCODING=utf-8
UMask=0077
ExecStart=/opt/realtybot/.venv/bin/python /opt/realtybot/cli.py serve
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### 3.2. Юнит цикла

`/etc/systemd/system/realtybot-cycle.service`:

```ini
[Unit]
Description=realty-bot one cycle
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=realtybot
Group=realtybot
WorkingDirectory=/opt/realtybot
Environment=HOME=/opt/realtybot
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONIOENCODING=utf-8
UMask=0077
ExecStart=/opt/realtybot/.venv/bin/python /opt/realtybot/cli.py cycle --sources oglasi,cityexpert,4zida,halooglasi --limit 5 --photos
TimeoutStartSec=1500
Nice=10
```

`nekretnine` в списке нет: источник отдаёт 403. Добавьте его в `--sources`, когда заработает прокси.

Перевод включён по умолчанию. При 1 CNY бюджет закончится быстро — проверяйте расход в разделе 5, а `--no-llm` отключает перевод.

`cycle` публикует новые карточки в канал по умолчанию. Если канал ещё не настроен, добавьте `--no-post` в `ExecStart` и перезапустите таймер.

`--photos` скачивает до 5 фото на объявление. Если площадки начали отдавать 403 или канал узкий, первым делом уберите `--photos` и уменьшите `--limit`.

`TimeoutStartSec=1500` — 25 минут. Если цикл не уложился, systemd его убьёт; следующий запуск не наслоится на предыдущий.

### 3.3. Таймер

`/etc/systemd/system/realtybot-cycle.timer`:

```ini
[Unit]
Description=realty-bot cycle every 30 minutes

[Timer]
OnCalendar=*:0/30
RandomizedDelaySec=180
Persistent=true
Unit=realtybot-cycle.service

[Install]
WantedBy=timers.target
```

`RandomizedDelaySec=180` размазывает старт на 3 минуты, чтобы не бить по площадкам в одну и ту же секунду.

`serve` уже содержит встроенный планировщик (каждые 30 минут, `AUTO_CYCLE_MINUTES`). Если бот работает постоянно, отдельный таймер не нужен: два цикла не пересекутся из-за `data/cycle.lock`, но второй будет просто простаивать. Оставьте что-то одно — либо `serve` с планировщиком, либо таймер с `serve --no-scheduler`.

### 3.4. Запуск

```bash
sudo systemctl daemon-reload

sudo systemctl enable --now realtybot.service
sudo systemctl enable --now realtybot-cycle.timer
```

Проверка:

```bash
systemctl status realtybot.service --no-pager
systemctl list-timers --all | grep realtybot
```

Ручной запуск цикла вне расписания:

```bash
sudo systemctl start realtybot-cycle.service
sudo journalctl -u realtybot-cycle -n 100 --no-pager
```

Остановка:

```bash
sudo systemctl stop realtybot-cycle.timer
sudo systemctl stop realtybot.service
```

Только таймер:

```bash
sudo systemctl stop realtybot-cycle.timer
```

`/stop` в Telegram выставляет флаг `parsing=off`, и следующий `cycle` сразу выходит. Но таймер продолжает запускаться — если нужно снять нагрузку полностью, остановите и таймер.

## 4. База данных

### 4.1. Расположение и таблицы

```text
/opt/realtybot/data/realty.sqlite3
```

Переопределяется переменной `DATA_DIR` в `.env` (тогда файл будет `$DATA_DIR/realty.sqlite3`).

Таблицы:

| Таблица | Что внутри |
|---|---|
| `listings` | сырые объявления, ключ `source:source_id`, `first_seen`/`last_seen`, ссылка на `property_id`; сюда попадают и не прошедшие фильтр, и объявления без цены |
| `properties` | склеенные карточки, `payload` в JSON, цена, расстояние, флаг `sent` |
| `settings` | фильтры (`filters`) и флаг `parsing` |
| `geocache` | кэш координат Nominatim |
| `llm_spend` | каждый успешный вызов LLM: модель, токены, стоимость в CNY |

Проверка:

```bash
sqlite3 data/realty.sqlite3 "PRAGMA integrity_check;"
sqlite3 data/realty.sqlite3 \
  "SELECT count(*) AS properties FROM properties;
   SELECT count(*) AS listings FROM listings;
   SELECT datetime(max(last_seen),'unixepoch','localtime') AS last_listing FROM listings;"
```

### 4.2. Бэкап

SQLite нельзя копировать обычным `cp` на работающей БД: получите битый файл. Используйте `.backup`.

Скрипт `/usr/local/bin/realtybot-backup`:

```bash
sudo tee /usr/local/bin/realtybot-backup >/dev/null <<'EOF'
#!/bin/sh
set -eu
DB=/opt/realtybot/data/realty.sqlite3
DEST=/var/backups/realtybot
STAMP=$(date +%F-%H%M)
mkdir -p "$DEST"
/usr/bin/sqlite3 "$DB" ".backup '$DEST/realty-$STAMP.sqlite3'"
find "$DEST" -name 'realty-*.sqlite3' -mtime +14 -delete
EOF

sudo chmod 750 /usr/local/bin/realtybot-backup
sudo mkdir -p /var/backups/realtybot
sudo chown realtybot:realtybot /var/backups/realtybot
```

Ежедневный запуск через cron (`/etc/cron.d/realtybot-backup`):

```bash
sudo tee /etc/cron.d/realtybot-backup >/dev/null <<'EOF'
30 3 * * * realtybot /usr/local/bin/realtybot-backup >> /var/backups/realtybot/backup.log 2>&1
EOF
```

Проверка:

```bash
sudo -u realtybot /usr/local/bin/realtybot-backup
ls -lh /var/backups/realtybot/
```

`.env` в этот бэкап не входит. Храните его отдельно с правами `600`: там токен бота и ключ DeepSeek.

### 4.3. Восстановление

```bash
sudo systemctl stop realtybot-cycle.timer realtybot-cycle.service realtybot.service

sudo -u realtybot rm -f /opt/realtybot/data/realty.sqlite3-wal \
  /opt/realtybot/data/realty.sqlite3-shm
sudo -u realtybot cp /opt/realtybot/data/realty.sqlite3 \
  /opt/realtybot/data/realty.sqlite3.broken-$(date +%F)
sudo -u realtybot cp /var/backups/realtybot/realty-YYYY-MM-DD-HHMM.sqlite3 \
  /opt/realtybot/data/realty.sqlite3
sudo -u realtybot sqlite3 /opt/realtybot/data/realty.sqlite3 "PRAGMA integrity_check;"

sudo systemctl start realtybot.service
sudo systemctl start realtybot-cycle.timer
```

`integrity_check` должен вернуть `ok`. Если нет — берите более ранний бэкап.

### 4.4. Рост и обслуживание

```bash
du -h /opt/realtybot/data/realty.sqlite3
df -h /opt/realtybot
```

Автоматической очистки старых записей нет: `listings` и `properties` растут. На 10 ГБ диска это не проблема месяцами, но раз в несколько месяцев проверяйте размер.

`VACUUM` возвращает место, но требует свободного места примерно на размер БД и блокирует запись. Делать на остановленных сервисах:

```bash
sudo systemctl stop realtybot-cycle.timer realtybot.service
sudo -u realtybot sqlite3 /opt/realtybot/data/realty.sqlite3 "VACUUM;"
sudo systemctl start realtybot.service
sudo systemctl start realtybot-cycle.timer
```

### 4.5. `database is locked`

`serve` и `cycle` пишут в одну БД, но `storage.connect` включает WAL и `busy_timeout=15000`, поэтому краткие блокировки пережидаются.

Проверить режим:

```bash
sqlite3 data/realty.sqlite3 "PRAGMA journal_mode;"
```

Команда должна вернуть `wal`. Если вернула `delete` (старая БД, созданная до правки), включите режим на остановленных сервисах:

```bash
sudo systemctl stop realtybot-cycle.timer realtybot.service
sudo -u realtybot sqlite3 /opt/realtybot/data/realty.sqlite3 "PRAGMA journal_mode=WAL;"
sudo systemctl start realtybot.service
sudo systemctl start realtybot-cycle.timer
```

Бэкап через `.backup` с WAL работает корректно; обычный `cp` — нет.

## 5. Бюджет LLM

### 5.1. Проверка

```bash
python cli.py budget
```

По дням:

```bash
sqlite3 data/realty.sqlite3 \
  "SELECT date(ts,'unixepoch','localtime') AS day,
          round(sum(cost_cny),4) AS cny
   FROM llm_spend
   GROUP BY day ORDER BY day DESC LIMIT 14;"
```

Последние вызовы:

```bash
sqlite3 data/realty.sqlite3 \
  "SELECT datetime(ts,'unixepoch','localtime') AS ts, model,
          tokens_in, tokens_out, round(cost_cny,6) AS cny
   FROM llm_spend ORDER BY id DESC LIMIT 20;"
```

### 5.2. Как работает лимит

- Константа `LLM_HARD_CAP_CNY = 1.0` в `src/realtybot/config.py`.
- Это не env-переменная. Поднять лимит можно только правкой кода и перезапуском.
- Перед вызовом клиент оценивает стоимость; если `потрачено + оценка > лимита`, выбрасывается `BudgetExceeded`.
- После успешного ответа фактическая стоимость пишется в `llm_spend`.
- `BudgetExceeded` перехватывается в пайплайне: карточка создаётся без перевода, цикл продолжается.

### 5.3. Бюджет закончился

Симптом в логе:

```text
WARNING realtybot.pipeline: лимит 1.0 CNY исчерпан: потрачено ..., нужно ещё ~...
```

Действия:

1. Добавьте `--no-llm` в `ExecStart` в `/etc/systemd/system/realtybot-cycle.service`.
2. `sudo systemctl daemon-reload`
3. `sudo systemctl restart realtybot-cycle.timer`

Либо поставьте `MOCK_LLM=1` (раздел 8). Оба варианта прекращают расходы; карточки останутся без перевода.

Не удаляйте строки из `llm_spend`: это единственный учёт расхода. Если удалить, `budget` покажет ноль, но лимит в коде останется, а аудит потеряется.

`llm-check` делает реальный запрос с `force=True` и игнорирует `MOCK_LLM`. Не запускайте его «просто проверить» — он тратит деньги.

## 6. 403, CAPTCHA и прокси

### 6.1. Симптомы

- В логе `http ... -> 403`, `http ... failed`, `browser fetch failed`.
- `найдено ссылок 0`.
- В статистике `errors` больше нуля, `fetched` не растёт.
- Вместо HTML приходит страница проверки Cloudflare/капчи.

### 6.2. Что делать

Сначала остановить таймер, чтобы не долбить площадку:

```bash
sudo systemctl stop realtybot-cycle.timer
```

Подождать, пока завершится текущий цикл:

```bash
systemctl status realtybot-cycle.service --no-pager
```

Проверить код ответа с сервера:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' \
  -A 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' \
  'https://www.oglasi.rs/nekretnine/izdavanje-stanova/beograd'
```

`403` — блок по IP. `200`, но маленький ответ или заголовок «Just a moment» — челлендж.

### 6.3. Прокси

Добавить в `.env`:

```dotenv
PROXY_URL=http://user:pass@host:port
```

Проверить прокси отдельно:

```bash
export PROXY_URL='http://user:pass@host:port'
curl -x "$PROXY_URL" -sS -o /dev/null -w '%{http_code}\n' \
  -A 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' \
  'https://www.oglasi.rs/nekretnine/izdavanje-stanova/beograd'
```

Перезапустить бота, чтобы он прочитал новый `.env`:

```bash
sudo systemctl restart realtybot.service
```

Таймер отдельно перезапускать не нужно: каждый цикл — новый процесс. Но если вы правили юнит, нужен `daemon-reload`.

Ручная проверка через прокси:

```bash
sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/python cli.py -v cycle --sources oglasi --limit 1'
```

Используйте HTTP/HTTPS-прокси. SOCKS поддерживается клиентами по-разному; если берёте SOCKS, проверяйте отдельно и httpx, и Playwright.

### 6.4. Ограничения

- `PROXY_URL` применяется к загрузке страниц в `fetch.py`.
- Фото качает `fetch_image` обычным httpx без прокси. Если картинки блокируются, dHash не считается, фото-дедуп деградирует до текста и цены.
- CAPTCHA не решается. Помогают пауза, снижение частоты, смена IP и резидентный прокси.
- Если 403 идёт только с одного источника, уберите его из `--sources` в юните, а не останавливайте весь цикл.
- `nekretnine.rs` отдаёт 403 штатно. Без рабочего прокси держите его выключенным.

После стабилизации:

```bash
sudo systemctl start realtybot-cycle.timer
sudo systemctl start realtybot-cycle.service
```

Смотрите, что `errors` уменьшились, а `найдено ссылок` больше нуля.

## 7. Логи

Все логи идут в stdout/stderr, systemd забирает их в journald.

```bash
# бот
sudo journalctl -u realtybot -f

# последний цикл
sudo journalctl -u realtybot-cycle -n 200 --no-pager

# только ошибки и предупреждения
sudo journalctl -u realtybot-cycle -p warning --since today --no-pager

# дубли и спорные пары
sudo journalctl -u realtybot-cycle --since today --no-pager | grep -E 'дубль|спорных'

# результат последнего запуска
systemctl show realtybot-cycle.service -p Result -p ExecMainStatus -p ActiveState
```

Ручной запуск с подробным логом:

```bash
sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/python cli.py -v cycle --sources oglasi --limit 2'
```

`--dry-run` отключает только печать карточек в лог. В БД цикл всё равно пишет. Не используйте его как «безопасный тест».

Логи содержат тексты объявлений, ссылки и суммы. Ограничьте хранение:

```bash
sudo journalctl --vacuum-time=14d
```

Постоянный лимит: в `/etc/systemd/journald.conf` задать `SystemMaxUse=500M`, затем:

```bash
sudo systemctl restart systemd-journald
```

## 8. Откат LLM на MOCK_LLM=1

Когда нужно прекратить обращения к DeepSeek, не меняя код:

```bash
sudo -u realtybot sed -i 's/^MOCK_LLM=.*/MOCK_LLM=1/' /opt/realtybot/.env
sudo systemctl restart realtybot.service
```

`cycle` подхватит настройку при следующем запуске. Для немедленной проверки:

```bash
sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/python cli.py -v cycle --sources oglasi --limit 1'
```

Проверить, что расход не изменился:

```bash
sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/python cli.py budget'
```

Что делает `MOCK_LLM=1`:

- `LLMClient.enrich` возвращает пустые поля и не делает HTTP-запрос;
- перевод и дополнительные поля не появляются;
- `llm_spend` не растёт;
- `llm-check` всё равно ходит в DeepSeek: у него `mock=False` и `force=True`.

Вернуть обратно:

```bash
sudo -u realtybot sed -i 's/^MOCK_LLM=.*/MOCK_LLM=0/' /opt/realtybot/.env
sudo systemctl restart realtybot.service
```

Если задача — не тратить деньги вообще, надёжнее добавить `--no-llm` в юнит: mock оставляет цикл с теми же проходами, но без перевода.

## 9. Обновление кода

```bash
sudo systemctl stop realtybot-cycle.timer realtybot.service
sudo -u realtybot /usr/local/bin/realtybot-backup

# скопировать новую версию в /opt/realtybot, не затирая .env и data/
sudo chown -R realtybot:realtybot /opt/realtybot

sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/pip install -r requirements.txt'

sudo -u realtybot -H bash -c \
  'cd /opt/realtybot && .venv/bin/python -m pytest -q'

sudo systemctl start realtybot.service
sudo systemctl start realtybot-cycle.timer
```

Если обновился `playwright`, повторите установку Chromium из 1.3.

## 10. Чеклист приёмки

- [ ] `python3.12 --version` — 3.12.x.
- [ ] `timedatectl` — `Europe/Belgrade`.
- [ ] `.env` существует, права `600`, `TELEGRAM_ADMIN_ID` не `0`.
- [ ] `python cli.py init` создаёт `/opt/realtybot/data/realty.sqlite3`.
- [ ] `python -m pytest -q` — `100 passed`.
- [ ] `parse` на `fixtures/oglasi_4014974.html` даёт цену 400, площадь 45, комнаты 2, Чукарицу.
- [ ] `dedup-demo` — лучший дубль `4zida`, оценка около 0.974, спорных 0.
- [ ] `cycle --sources oglasi --limit 5` — `errors: 0`, есть `fetched`/`parsed`.
- [ ] `report` печатает карточку с ценой, ссылками и русскими подписями.
- [ ] `budget` — расход не больше 1.0 CNY; после первого поста появляется запись в `llm_spend`.
- [ ] `serve` запущен, `/status` отвечает владельцу, посторонний получает «Бот приватный.»
- [ ] `post-check` подтверждает права бота в канале.
- [ ] Тестовый `cycle --limit 1` даёт `"posted": 1` и альбом в канале.
- [ ] `systemctl is-active realtybot.service` — `active`.
- [ ] `systemctl list-timers` показывает `realtybot-cycle.timer` с ближайшим запуском.
- [ ] Ручной `systemctl start realtybot-cycle.service` завершается без traceback в журнале.
- [ ] Бэкап создаётся, `PRAGMA integrity_check` на копии возвращает `ok`.
- [ ] Для `nekretnine` известен статус 403; источник выключен или работает через прокси.
- [ ] В журнале нет `database is locked`; если появился — проверен режим WAL (раздел 4.5).
