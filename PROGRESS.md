# PROGRESS

## Статус на 2026-12-02

MVP собран и работает на живых данных. Офлайн-тесты: **38 passed**.

## Что сделано

1. **Аудит 6 площадок** — живые запросы, фикстуры в `fixtures/`.
   - `oglasi.rs` парсится по HTTP полностью, координаты точные.
   - `cityexpert`, `4zida`, `halooglasi` отдают JS-оболочку → браузерный режим.
   - `halooglasi` после рендера отдаёт JSON-LD `Product` с ценой 500 € — цена берётся оттуда.
   - `4zida`: ссылка на снятое объявление редиректит на список (`CollectionPage`), такие страницы отсекаются.
   - `nekretnine` — 403, `kupujemprodajem` — 403 (KP вне MVP).
2. **Каркас**: `models`, `storage` (SQLite), `config`, `fetch` (httpx/curl_cffi → Playwright), `normalize`.
3. **Парсеры**: generic + `oglasi`, `cityexpert`, `halooglasi`; `SITES` с URL выдачи и регэкспами ссылок. По исследованию `docs/site-research.md` три площадки переведены с браузера на HTTP: cityexpert (SSR + API), 4zida (SSR flight), halooglasi (curl_cffi + JSON).
4. **Дедуп**: блокинг, dHash фото, триграммы, близость цены, пороги 0.82 / 0.60.
5. **Склейка**: провенанс полей, приоритеты (Infostan ← cityexpert, координаты ← oglasi), конфликты.
6. **Гео**: haversine, Nominatim с кэшем в SQLite, OSRM.
7. **LLM**: DeepSeek, JSON, лимит 1 CNY, учёт в `llm_spend`. Проверено: 0,002 CNY за карточку.
8. **Отчёт**: карточка на русском, расстояние, ссылки-источники.
9. **Бот**: long polling, `/start /stop /status /set_price /set_district /report`.
10. **Тесты**: 30, офлайн, включая сквозной сценарий «два источника → одна карточка».

## Проверено вживую

- `oglasi.rs`, карточка 4014974: 400 €, 45 м², 2 комн., Чукарица, координаты 44.7502/20.4105, до центра 8,3 км.
- Полный цикл `cycle --sources oglasi --limit 3`: 3 объявления → 3 карточки в БД.
- Геокодинг: `Timočke divizije` → 6,7 км, точность `street`.
- DeepSeek: перевод + извлечение (infostan 60 €, депозит 400 €, срок 12 мес.) корректны.
- Мультисайтовый цикл `--sources oglasi,cityexpert,halooglasi --limit 3`: 12 карточек, 9 разобрано, 8 отсеяно фильтром 500 €, 1 карточка создана, ошибок 0.
- Без браузера: cityexpert 1200 €/76 м²/2 комн./44.81751,20.45992/инфостан 128,21 €; halooglasi 500 €/40 м²/1 комн./1-2 этаж/44.8088,20.3479.

## Изменённые файлы

```
cli.py
AGENTS.md, PROGRESS.md, README.md (субагент), docs/RUNBOOK.md (субагент)
src/realtybot/{config,models,storage,fetch,parsers,normalize,photo,dedup,merge,geo,llm,report,pipeline,bot}.py
tests/{test_normalize,test_photo,test_dedup,test_parse,test_merge,test_pipeline}.py
fixtures/*.html
```

## Решения

- Дедуп только эвристиками, LLM — лишь перевод и извлечение. Причина: N² сравнений и нестабильность модели.
- Фильтр применяется после сохранения: пул для дедупа шире, чем отчёт.
- Браузер — fallback, не основной путь.
- Лимит LLM захардкожен в `config.LLM_HARD_CAP_CNY = 1.0`.

## Осталось

1. **Telegram-токен** — без него `serve` не запустить.
2. **Формат отчёта** — instant или дайджест, решает заказчик.
3. **Пометка «Сдано»** — не реализована, в MVP сознательно вырезана.
4. **`nekretnine`** — DataDome, 403. Включён в `SITES` с `enabled=False`; нужен резидентный прокси или отказ от площадки.
5. **`4zida`** — SSR-парсинг живой карточки не проверен: единственная тестовая ссылка вела на список. Нужна свежая ссылка для приёмки.
6. **Прод**: VPS, systemd, cron 30 мин, прокси, мониторинг.
7. **Фото-хеши в продакшене**: `cycle --photos` качает до 5 фото на карточку; на объёме это основной трафик, нужен кэш.

## Как продолжить

```powershell
cd C:\Users\projects\realty-bot
python -m pytest -q
python cli.py cycle --sources oglasi --limit 3
python cli.py report
```

Новая площадка: `SiteSpec` в `parsers.SITES` → парсер → фикстура в `fixtures/` → тест в `tests/test_parse.py`.
