# Исследование машинно-читаемых источников данных

Дата: 2026-12-02. Цель — понять, какие площадки можно тянуть обычным HTTP-клиентом (httpx / curl_cffi),
без Playwright на каждой карточке. Все команды ниже реально выполнялись; статусы и фрагменты — из ответов.

Общие условия экспериментов:

- `oglasi.rs` не исследовался — он работает на обычном HTML и принят за эталон.
- `curl.exe` (Windows), таймаут 20 с, без кук, без прокси.
- User-Agent Chrome: `Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36`.
- Referer, Accept-Language, `Sec-Fetch-*` не понадобились нигде, кроме проверки nekretnine (не помогло).
- `robots.txt` всех четырёх площадок не запрещает страницы объявлений (у nekretnine запрет только на `/search-list`, `/nav-ads/`, `/user/` и админку новостей).

## Сводная таблица

| Площадка | Найденный эндпоинт | Работает без браузера? | Что отдаёт |
|---|---|---|---|
| **cityexpert.rs** | `GET /api/Search?req=<json>` — JSON; `GET /api/Search/Map?req=<json>` — JSON; HTML карточки содержит `ng-state` с полной моделью | **да** | 100 объявлений на запрос (по умолчанию 30): цена, площадь, комнаты (`structure`), `location` = `"lat, lon"`, район, улица, этаж, `firstPublished`, `availableFrom`, мебель/техника. `Search/Map` — 702 объекта `{propId, mapLat, mapLng, ptId}` одним ответом 55 КБ. Карточка (HTML) — `expenses` (инфостан строкой `15000 RSD`), `expDeposit`/`expDepositAmount`, описание, `basInfAvailableFrom` |
| **4zida.rs** | обычный `GET` страницы + `self.__next_f` (SSR flight-данные) | **да** | 20 объявлений на страницу (`?strana=N`): `price`, `m2`, `roomCount`, `floor`, `totalFloors`, `furnished`, `heatingType`, `garage`, `elevator`, `createdAt`, `lastActivatedAt`, `address`, `type`. Карточка — точные `latitude`/`longitude`. `sitemap/ads/newest.xml` — 785 URL с `lastmod` |
| **halooglasi.com** | обычный `GET` страницы; `QuidditaEnvironment.serverListData` (список) и `QuidditaEnvironment.CurrentClassified` (карточка) | **да**, но только через `curl_cffi` (httpx получает Cloudflare 403); Turnstile стоит на главной/служебных | Список: 20 объявлений (`Id`, `RelativeUrl`, `ValidFrom`, `CreatedAt`, `GeoLocationRPT`), пагинация `?page=N`, `TotalCount=3522`, `TotalPages=177`. Карточка: `cena_d`, `kvadratura_d`, `broj_soba_s`, `sprat_s`/`sprat_od_s`, `mesecne_rezije_d` (инфостан), `GeoLocationRPT` = `"44.813900,20.397600"`, флаг `Depozit` в `dodatno_ss` |
| **nekretnine.rs** | — | **нет** | 403 на всё: DataDome (`geo.captcha-delivery.com`) |

---

## 0. Проверка на реальном стеке: httpx 0.28.1 против curl_cffi

`curl.exe` ходит со своим TLS-отпечатком, поэтому отдельно проверил теми клиентами, что есть в проекте
(`requirements.txt`: httpx + curl_cffi), с тем же UA Chrome.

| Запрос | httpx | curl_cffi `impersonate="chrome"` |
|---|---|---|
| cityexpert `/api/Search` | **200**, 62 845 байт | — |
| cityexpert карточка (HTML) | **200**, 405 362 байта | — |
| 4zida список | **200**, 1 227 086 байт | — |
| 4zida карточка | **200**, 560 198 байт | — |
| halooglasi список | **403**, 6 018 байт (`<title>Just a moment...</title>`) | **200**, 341 708 байт |
| halooglasi карточка | — | **200**, 284 798 байт, `cena_d` на месте |

Полные браузерные заголовки (`Accept`, `Accept-Language`, `Sec-Fetch-*`) для halooglasi через httpx **не помогают** —
403 остаётся. Причина — TLS-отпечаток: Cloudflare пропускает curl/curl_cffi и режет OpenSSL-клиент httpx.

Вывод по стеку:

- cityexpert и 4zida — обычный httpx, без трюков.
- halooglasi — **только curl_cffi с `impersonate`**, иначе Cloudflare отдаёт JS-заглушку. Это ровно тот путь,
  который уже описан в `AGENTS.md` («сначала curl_cffi, браузер — fallback»), просто для этой площадки
  он обязателен, а не желателен.

---

## 1. cityexpert.rs — самый удобный источник

Angular 22 SPA, но серверный рендер кладёт в HTML `<script id="ng-state" type="application/json">`,
а внутри — **готовые URL API**. Именно так и найдены эндпоинты (без гаданий):

```powershell
curl.exe -sL --max-time 20 -A "<UA Chrome>" "https://cityexpert.rs/izdavanje-nekretnina/beograd" -o ce_rent.html
# 200, 540616 байт
```

В HTML: `"u":"\u002Fapi\u002FSearch?req=%7B%22cityId%22..."` и `"u":"\u002Fapi\u002FSearch\u002FMap?req=..."`.

### 1.1 Список

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" ^
  "https://cityexpert.rs/api/Search?req=%7B%22cityId%22%3A1%2C%22rentOrSale%22%3A%22r%22%2C%22searchSource%22%3A%22regular%22%2C%22sort%22%3A%22datedsc%22%7D"
# 200, application/json; charset=utf-8, 62845 байт
```

Фрагмент:

```json
{"result":[{"uniqueID":"40614-BR","propId":40614,"statusId":51,"cityId":1,
"location":"44.8018, 20.48052","street":"Tomaša Ježa","floor":"2_4","size":180,
"structure":"4.0","municipality":"Vračar","polygons":["Vračar","Kalenić pijaca",...],
"ptId":1,"price":1900.0,"rentOrSale":"r","furnished":1,
"availableFrom":"2026-09-14T22:00:00Z","firstPublished":"2026-12-02T17:11:58Z",
"pricePerSize":10.555555,...}],
"info":{"pageNumber":1,"pageCount":24,"pageSize":30,"documentCount":702,"documentsOnPage":30,...}}
```

Важные детали:

- **Пагинация — поле `currentPage` внутри JSON `req`**, не query-параметр. `?page=2`, `&pageNumber=2`,
  `&pageFrom=31`, `&skip=30` игнорируются (всегда `pageNumber:1`). Работает:
  `req={"cityId":1,"rentOrSale":"r","searchSource":"regular","sort":"datedsc","currentPage":2}`
  → `"pageNumber":2`, первый `propId` уже другой.
- **`resultsPerPage` работает**: `resultsPerPage:100` → 100 записей, 135 КБ, `pageCount:4`.
  То есть все 702 аренды Белграда — 8 запросов вместо 24.
- JSON в `req` можно передавать как есть, без percent-encoding: запрос с `?req={"cityId":1,...}`
  тоже вернул 200 и корректные данные. Но кодировать надёжнее.
- `documentCount:702` — все типы недвижимости в аренду. С `"ptId":[1]` — 357.
- Куки, Referer, Accept не нужны. Проверено повторно с `Referer` и `Accept: application/json` — ответ тот же.

### 1.2 Карта (все координаты одним запросом)

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" ^
  "https://cityexpert.rs/api/Search/Map?req=%7B%22cityId%22%3A1%2C%22rentOrSale%22%3A%22r%22%2C%22searchSource%22%3A%22regular%22%2C%22sort%22%3A%22datedsc%22%7D"
# 200, 55324 байта, 702 элемента
```

```json
[{"mapLat":44.8018,"mapLng":20.48052,"propId":40614,"ptId":1,"rentOrSale":"r"}, ...]
```

Без `sort` в `req` эндпоинт отвечает **400** — параметр обязателен.

### 1.3 Карточка

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" "https://cityexpert.rs/api/PropertyView/10221/r"
# 200, 7726 байт, 27 ключей
```

```json
{"propId":10221,"caseType":"BR","rentOrSale":"r","price":1200.0,
"firstPublished":"2026-11-27T15:41:07.3395424","mapLat":44.81751,"mapLng":20.45992,
"street":"Dobračina","floor":"5","size":76,"structure":"2.0","ptId":1,
"municipality":"Stari grad","neighbourhoods":["Trg Republike",...],
"onsite":{"youtubeVideo":"https://youtu.be/...","imageFiles":[...]}}
```

Полной модели здесь нет: `expenses`, `expDeposit`, описания в ответе API отсутствуют (проверено и с Referer).

**Полная модель лежит в HTML карточки** (тот же `ng-state`, 29193 символа):

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" ^
  "https://cityexpert.rs/izdavanje-nekretnina/beograd/10221/dvosoban-stan-dobracina-stari-grad" -o ce_detail.html
# 200, 405362 байта
```

```json
"expExpensesPaymentOption":"PROP-MONTHLY","heatingOptions":[1,15],
"expenses":[{"tags":["PROP-EXPENSES-3"],"value":"15000 RSD"},
            {"tags":["PROP-EXPENSES-5"],"value":"PROP-EXPENSES-CONSUMED"}],
"expDepositAmount":2400,"expDeposit":1,"pdvIliPorez":null,
"basInfAvailableFrom":..., "addDescriptionSr":"Stan je svetao i dvostrano orijentisan..."
```

То есть: **список — через JSON API, карточка — через HTML + `ng-state`** (1 GET, без браузера).

### 1.4 Соответствие полям `Listing`

| Listing | cityexpert (список) | cityexpert (карточка) |
|---|---|---|
| `price_eur` | `price` | `price` |
| `area_m2` | `size` | `size` |
| `rooms` | `structure` (строка `"2.0"`) | `structure` |
| `floor` | `floor` (`"2_4"`, `"NPR"`) | `floor` |
| `street`, `opstina` | `street`, `municipality` | то же + `neighbourhoods` |
| `lat`, `lon` | `location` → split `", "` | `mapLat`, `mapLng` |
| `infostan_eur` | — | `expenses` (строка `15000 RSD`, тег `PROP-EXPENSES-3`) |
| `deposit_eur` | — | `expDepositAmount` (при `expDeposit:1`) |
| `available_from` | `availableFrom` | `basInfAvailableFrom` |
| `published_at` | `firstPublished` | `firstPublished` |
| `furnished` | `furnished` (1/0) + `furnishingArray` | `basInfFurnished` |

Координаты в `location` — строка с пробелом после запятой; точность совпадает с `mapLat/mapLng` карточки
(44.8018 / 20.48052), то есть это уже точка дома, а не центр района.

> Важно: это расходится с текущим `AGENTS.md` («у cityexpert координаты скрыты до просмотра»).
> В живых ответах 2026-12-02 координаты есть и в списке (`location`), и в карточке (`mapLat`/`mapLng`),
> и отдельным массивом в `/api/Search/Map`.

---

## 2. 4zida.rs — SSR есть, но без API

Next.js App Router. Проверка «оболочки» не подтвердилась: с UA Chrome обычный GET отдаёт **полный SSR HTML**
с flight-данными.

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" "https://www.4zida.rs/izdavanje-stanova/beograd" -o 4z_search.html
# 200, 1227086 байт, 118 чанков self.__next_f.push
```

Для сравнения: запрос с `RSC: 1` + `Accept: text/x-component` тоже работает (200, `text/x-component`, 600 КБ),
но он **не нужен** — данных больше в обычном HTML.

### 2.1 Список

Данные лежат в `self.__next_f.push([1,"..."])`; после склейки чанков и `json.loads` получается ~600 КБ текста,
в нём объекты объявлений:

```json
{"elevator":1,"floor":4,"furnished":"yes","garage":1,"heatingType":"district",
"m2":63,"parkingSpace":1,"state":"new","terrace":1,"totalFloors":5,
"id":"6516ce2d40dd2e7d8f0aee48","address":"Omladinskih Brigada","advertiserType":1,
"createdAt":"2023-09-29T13:16:29.000Z","for":"rent",
"lastActivatedAt":"2026-11-30T20:18:19.000Z","previousPrice":1200,"price":1300,
"roomCount":2,"type":"apartment","detailedTitle":"Na 4. spratu • Namešteno • Garaža i parking"}
```

- 20 уникальных `adId` на страницу (в тексте каждый встречается дважды — ссылка + карточка).
- **Пагинация — `?strana=N`**, а не `?page=N`. Проверено: `?page=2` вернул те же 20 объявлений (пересечение 20/20),
  `?strana=2` — 20 новых, пересечение 0.
- Координат в списке нет: `latitude` встречается 1 раз (центр карты), `mapLat` — 0.
- Признаков «инфостан»/«депозит» нет ни в списке, ни в карточке (0 вхождений `infostan`, `depozit`, `troškovi`).

В бандле найден адрес API (файл `3m2ypxyld-n8e.js`, объект `BASE_URLS`):

```js
{CDN:"https://cdn.4zida.rs", API_V6:"/proxy/api/v6"||"https://api.4zida.rs/v6",
 API_V7:..., API_V8:..., ASTERIX_API_V1:"https://asterix.4zida.rs/v7",
 ADDRESS_API_V1:"https://addressapi.4zida.rs/v1", NG_API_V1:"https://ngapi.4zida.rs/v1"}
```

Но: `https://api.4zida.rs/` и `https://m.4zida.rs/` отвечают **503** (489 байт, заглушка хостинга),
конкретные пути (`/v6/...`, `/v7/...`) в скачанных чанках не встречаются — только имена хостов.
Playwright на странице списка и карточки **не сделал ни одного XHR** к API: всё приходит в SSR.
Вывод: публичного JSON API, который можно дёргать напрямую, я не нашёл; ломать его вслепую не стал.

### 2.2 Карточка

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" ^
  "https://www.4zida.rs/izdavanje-stanova/blok-65-novi-beograd-beograd/dvosoban-stan/6516ce2d40dd2e7d8f0aee48"
# 200, 560198 байт
```

В flight-данных:

```json
"location":{"coordinates":[20.3991028,44.8059253],"latitude":44.8059253,"longitude":20.3991028}
...
{"price":1300,"source":"adDetails"}
```

Координаты точные (дом), порядок в `coordinates` — `[lon, lat]`, но `latitude`/`longitude` есть отдельно.

Важно: у снятого объявления последний запрос уходит на
`/izdavanje-stanova/.../stan?redirection=not-found` — то же поведение, что уже обрабатывается в `parsers.py`
через `page_type == "collection"`. В таком случае flight-данных с ценой нет (проверено на `6a7f23e0...`: 0 вхождений `price`).

### 2.3 Sitemap — дешёвый способ искать новое

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" "https://www.4zida.rs/sitemap/ads/newest.xml"
# 200, 172262 байта, 785 URL
```

```xml
<url><loc>https://www.4zida.rs/izdavanje-stanova/gundulicev-venac-stari-grad-opstina-beograd/dvosoban-stan/6b0f6291a78eb1cfdc0c04d8</loc>
<changefreq>daily</changefreq><priority>0.8</priority><lastmod>2026-12-02</lastmod></url>
```

`/sitemap.xml` — индекс из ~120 вложенных sitemap (`/sitemap/ads/rent/<id>.xml`, `sale`, `searches`, `urgent_...`).
Файлы маленькие (пример `/sitemap/ads/rent/100.xml` — 3025 байт, 14 URL), разбиты по городам/општинам.
Цены в sitemap нет, только URL + `lastmod`.

---

## 3. halooglasi.com — Turnstile только на входе, данные в HTML

Главная отдаёт Cloudflare (в HTML есть `turnstile`), но **страницы списка и карточки приходят целиком** —
если клиент проходит по TLS-отпечатку: `curl.exe` и `curl_cffi` получают 200, а `httpx` — 403
(`Just a moment...`, см. раздел 0). Ниже команды даны через curl; в коде использовать `curl_cffi`.

### 3.1 Список

```powershell
curl.exe -sL --max-time 20 -A "<UA Chrome>" "https://www.halooglasi.com/nekretnine/izdavanje-stanova/beograd"
# 200, 337795 байт
```

Внутри — `QuidditaEnvironment.serverListData` (130 КБ JS-объекта, не строгий JSON):

```json
"TotalCount":3522,"TotalPages":177,"PageNumber":1,"HasOverflowResults":true
...
"Id":"5425648078260","RelativeUrl":"/nekretnine/izdavanje-stanova/novi-beograd---newport-69964/5425648078260?kid=4",
"Title":"...","ValidFrom":"2026-12-02T20:39:23.577Z","CreatedAt":"...",
"GeoLocationRPT":"44.813900,20.397600","CategoryIds":[...],"ImageURLs":[...]
```

- 20 объявлений на страницу, пагинация **`?page=N`** — проверено: `?page=2` отдал другие 20 (пересечение 0).
- Цены в структурированном виде в списке **нет**: ключей `cena_d`/`price` в `serverListData` нет,
  цена только в `ListHTML` (готовый HTML карточки, 20 блоков, 21 вхождение `€`).
- Sitemap отсутствует: `/sitemap.xml` → 302 → `/404?aspxerrorpath=/sitemap.xml`, `/sitemap_index.xml` → 404.

### 3.2 Карточка

```powershell
curl.exe -sL --max-time 20 -A "<UA Chrome>" ^
  "https://www.halooglasi.com/nekretnine/izdavanje-stanova/novi-beograd---newport-69964/5425648078260"
# 200, 284798 байт
```

```js
QuidditaEnvironment.CurrentClassified={"Id":"5425648078260","Title":"...",
"TextHtml":"<p>...</p>","ValidFrom":"2026-12-02T20:39:23.577Z","ValidTo":"...",
"GeoLocationRPT":"44.813900,20.397600","ImageURLs":[...]}
```

(Для сравнения, в другой карточке — Кумодраж, `5425648077938` — тот же блок:
`"ValidFrom":"2026-12-02T20:50:10.27Z"`, `"GeoLocationRPT":"44.746135,20.510536"`.)

Плюс плоская модель атрибутов (ключи с суффиксами `_d` double, `_s` string, `_l` id, `_ss` список).
Значения ниже — с карточки Newport (`5425648078260`):

```
cena_d = 1800.0
kvadratura_d = 100.0
broj_soba_s = "4.0"
sprat_s = "3"           sprat_od_s = "9"
namestenost_s = "namešteno"
grejanje_s = "CG"
grad_s = "Beograd"      lokacija_s = "Opština Novi Beograd"      mikrolokacija_s = "Blok 65"
ulica_t = "Tadije Sondermajera"
dodatno_ss = ["Depozit","Nije poslednji sprat"]
GeoLocationRPT = "44.813900,20.397600"
ValidFrom = "2026-12-02T20:39:23.577Z"
```

Инфостан — отдельное числовое поле `mesecne_rezije_d`: в карточке Кумодража `50.0`, в карточке Newport
поле отсутствует (продавец не заполнил), т.е. оно опциональное.

Суммы депозита нет — только флаг `Depozit` в `dodatno_ss` (в отличие от cityexpert).

Итог: список даёт id/url/дату/координаты, но не цену; карточка даёт всё, включая инфостан.
Схема «список → карточки» = 1 + N запросов обычным HTTP.

---

## 4. nekretnine.rs — закрыто

```powershell
curl.exe -s --max-time 20 -A "<UA Chrome>" -H "Accept: text/html,..." -H "Accept-Language: sr-RS,sr;q=0.9" ^
  -H "Sec-Fetch-Dest: document" -H "Sec-Fetch-Mode: navigate" -H "Sec-Fetch-Site: none" -H "Sec-Fetch-User: ?1" ^
  "https://www.nekretnine.rs/prodaja-stanova/beograd/"
# 403, 773 байта
```

```html
<title>nekretnine.rs</title>
<p id="cmsg">Please enable JS and disable any ad blocker</p>
<script>var dd={'rt':'c','cid':'AHrlqAAAAAMA-UltonNHEDQAXreYHw==',...'host':'geo.captcha-delivery.com',...}
```

Это **DataDome**, а не просто Ringier-фильтр: обычный HTML не отдаётся вообще, только заглушка с JS-челленджем.

Дополнительно проверено:

- `https://www.nekretnine.rs/api/` → 403 (та же заглушка).
- `https://api.nekretnine.rs/` и `https://m.nekretnine.rs/` → `000` (нет DNS/соединения).
- `https://www.nekretnine.rs/sitemap.xml` → 404; в `robots.txt` только `news/sitemap_index.xml`
  (новостной, объявлений там нет).

Машинно-читаемого источника без браузера нет. Вариантов два: Playwright (как сейчас) или отказ от площадки.

---

## 5. Чего не нашёл и почему

| Что искал | Результат |
|---|---|
| **4zida: публичный JSON API** | В бандле есть `api.4zida.rs/v6,v7,v8`, `asterix.4zida.rs`, `ngapi.4zida.rs`, но корни хостов отвечают 503, конкретные пути в скачанных чанках не встречаются, а Playwright не сделал ни одного XHR — SSR отдаёт всё сам. Ломать пути вслепую не стал (правило «не выдумывать эндпоинты»). |
| **4zida: инфостан/депозит полем** | 0 вхождений `infostan`, `depozit`, `troškovi` в flight-данных списка и карточки. Только текст описания. |
| **4zida: координаты в списке** | Нет. `latitude` — 1 вхождение (центр карты), `mapLat` — 0. Только карточка. |
| **4zida: `/_next/data/<buildId>/...`** | Не проверял отдельно: обычный HTML и так содержит полный flight-пейлоад, отдельный JSON не нужен. |
| **cityexpert: полная модель в API карточки** | `/api/PropertyView/{id}/r` отдаёт 27 ключей без `expenses`/`expDeposit`/описания. Полная модель — только в `ng-state` HTML-страницы. Почему API режет ответ — не выяснял (возможно, требуется авторизованная сессия). |
| **cityexpert: пагинация query-параметрами** | `?page`, `&pageNumber`, `&pageFrom`, `&skip`, `&pageSize` игнорируются. Работает только `currentPage` внутри `req`. |
| **halooglasi: JSON API / sitemap** | `/api/` в HTML нет, sitemap 404/редирект на 404. Данные только в HTML-страницах. |
| **halooglasi: сумма депозита** | Только флаг `Depozit` в `dodatno_ss`, числа нет. |
| **nekretnine: что-либо** | Всё за DataDome, включая `/api/`. |

Отдельно: `api.<домен>` / `m.<домен>` для 4zida — 503, для nekretnine — не резолвятся.
Для cityexpert и halooglasi отдельные поддомены не нужны, всё на основном домене.

---

## 6. Вывод: что можно перевести с Playwright на HTTP

| Площадка | Сейчас | Можно | Что это даёт |
|---|---|---|---|
| **cityexpert.rs** | Playwright (оболочка Angular) | **да, полностью HTTP** | 8 запросов по 100 → все 702 аренды Белграда; `Search/Map` — все координаты одним ответом 55 КБ; карточка — 1 GET HTML, оттуда инфостан и депозит. Никаких кук и Referer. |
| **4zida.rs** | Playwright (1,2 МБ на страницу) | **да, HTTP** | Список — 20 объявлений на `?strana=N`, есть цена/площадь/комнаты/этаж/мебель/дата. Карточка — 1 GET, точные координаты. Для инкремента — `sitemap/ads/newest.xml` (785 URL с `lastmod`), чтобы не тянуть 1,2 МБ на каждую из ~325 страниц (в meta заявлено «više od 6.500 oglasa» — число маркетинговое, не точное) каждые 30 минут. |
| **halooglasi.com** | Playwright + рендер JSON-LD | **да, HTTP через curl_cffi** | Список — 20 id/url/координат на `?page=N` (177 страниц, 3522 объявления), карточка — 1 GET с ценой, площадью, комнатами, этажом, инфостаном и координатами. JSON-LD `Product` остаётся как fallback-проверка цены. |
| **nekretnine.rs** | Playwright / 403 | **нет** | DataDome. Оставляем браузер или выкидываем из MVP. |

Практические замечания для реализации:

1. Список cityexpert отдаёт `location` строкой `"44.8018, 20.48052"` — парсить split по `", "`, не `float()` на всю строку.
2. `structure` у cityexpert — строка (`"2.0"`), `size` — число. `floor` бывает `"NPR"` (приземье) — не падать на `int()`.
3. У 4zida цена и площадь лежат в flight-данных рядом с `adId`; проще один раз распарсить все чанки
   `self.__next_f` и искать по `id`, чем писать регулярки под каждый ключ.
4. 4zida-карточка снятого объявления уходит на `?redirection=not-found` и не содержит `price` — это надёжный признак «снято».
5. halooglasi-модель — не JSON (ключи без кавычек в части объектов, `ListHTML` с экранированным HTML):
   надёжнее вытаскивать нужные `"ключ":значение` регулярками по суффиксам `_d/_s/_l/_ss`, чем `json.loads`.
6. Всем трём площадкам нужен браузерный UA, а halooglasi — ещё и `curl_cffi` с `impersonate="chrome"`:
   `httpx` на нём получает Cloudflare 403 даже с полным набором браузерных заголовков.
   Без UA 4zida может отдать оболочку — вероятно, так и получились 28 КБ в прошлой проверке.
7. `firstPublished` есть у cityexpert и halooglasi (`ValidFrom`), у 4zida — `createdAt`/`lastActivatedAt`.
   Для oglasi.rs источник даты надо смотреть отдельно — он не входил в это исследование.
