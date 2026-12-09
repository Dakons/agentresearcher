# Контракты ДЗ 2

Черновик-фиксация четырёх «невыдуманных» вещей: формата карточки, пайплайна повестки,
структуры документа-повестки, механизма поиска и пула источников. Всё ниже — результат чтения
реального кода парсера и реальных данных, а не домыслы.

Источники факта:
- `C:\Workspaces\Research\app\exporter.py` — `PRODUCT_COLUMNS` (строка 45), `_products_rows` (строка 294);
- реальный экспорт `C:\Workspaces\Research\data\exports\043153fe-0a40-48ca-a43d-ba46b00dcb7d\`
  (`products.csv`, `collection-snapshot.json`), study `50177b78-abb5-4aed-905c-106a6aef43eb`;
- probe-запросы к каналам поиска (см. §4), выполнены 09.12.2026.

---

## 1. Формат карточки (вход фичи «Повестка»)

**Файл.** `data/cards/<listing_id>.json` — один файл = одна карточка = один JSON-объект.
Имя файла — `listing_id` карточки (совпадает с колонкой `listing_id`).

**Состав полей.** Ровно 38 колонок `PRODUCT_COLUMNS` из `app/exporter.py`, имена полей
дословно равны именам колонок `products.csv`. Карточка — это одна строка `products.csv`,
развёрнутая в JSON-объект.

**Преобразование значений CSV → JSON (одно правило, без вариаций):**

| вид колонки | как в CSV | как в карточке |
|---|---|---|
| `*_json` (7 колонок) | JSON-текст в ячейке | развёрнутое JSON-значение (объект/массив) |
| числовые (`price_minor`, `price_high_minor`, `currency_exponent`, `listing_rating`, `listing_review_count` и 8 метрик) | число или пусто | `int`/`float` или `null` при пустой ячейке |
| флаги (`selected_for_review`, `eligible_for_ranking`) | `1`/`0` | `true`/`false` |
| остальные (строки, даты) | текст | строка; пустая ячейка → `null` |

**Таблица «поле = колонка»** (все 38, порядок как в `PRODUCT_COLUMNS`):

| # | поле карточки = колонка `products.csv` | тип в JSON | смысл значения |
|---|---|---|---|
| 1 | `study_id` | string | id исследования |
| 2 | `listing_id` | string | id объявления на площадке |
| 3 | `source_url` | string | ссылка на объявление (`https://www.etsy.com/listing/<id>`) |
| 4 | `seller_id` | string | id продавца |
| 5 | `title` | string | заголовок объявления |
| 6 | `description` | string | описание объявления |
| 7 | `physical_type` | string | `physical` / `digital` |
| 8 | `relevance` | string | `relevant` / `irrelevant` / `needs_checking` |
| 9 | `price_kind` | string | `from` / `fixed` |
| 10 | `processing_status` | string | статус обработки карточки парсером |
| 11 | `classification_json` | object | правила классификации (compatibility/features/print_method) |
| 12 | `classification_evidence_json` | object | источник правил (`rules_version`, `source`) |
| 13 | `price_minor` | int \| null | цена в минорных единицах |
| 14 | `price_high_minor` | int \| null | верхняя цена диапазона |
| 15 | `currency_exponent` | int | степень валюты (2 = центы) |
| 16 | `currency` | string | код валюты (ISO) |
| 17 | `listing_rating` | float \| null | рейтинг объявления |
| 18 | `listing_review_count` | int \| null | отзывов на объявлении |
| 19 | `photos_json` | array | фото: `alt_text`, размеры, `listing_image_id` |
| 20 | `attributes_json` | object | `tags`, `materials`, `favourites`, `dimensions`, `processing_days`, `state`, `taxonomy_id`, `url_kind`, `personalisation`, `has_variations`, `language`, `listing_type` |
| 21 | `field_status_json` | object | статус каждого поля источника (`observed`/`missing`) |
| 22 | `observation_ids_json` | array | id наблюдений парсера, из которых собрана карточка |
| 23 | `observed_at` | string | время наблюдения (ISO 8601, UTC) |
| 24 | `query_ids_json` | array | id поисковых запросов, по которым найдено |
| 25 | `coverage_ids_json` | array | id покрытий (может быть пустым) |
| 26 | `selected_for_review` | bool | отобрана ли руками для ревью |
| 27 | `selection_reason` | string | причина выделения (`not_selected`, …) |
| 28 | `eligible_for_ranking` | bool | годна ли для рейтинга |
| 29 | `activity_n30` | float \| null | метрика активности, окно 30 дней |
| 30 | `observed_n30` | int \| null | сколько наблюдений в окне 30 дней |
| 31 | `sustained_n90` | float \| null | устойчивость, 90 дней |
| 32 | `sustained_active_windows` | float \| null | активных окон |
| 33 | `sustained_floor` | float \| null | нижняя граница устойчивости |
| 34 | `growth_absolute` | float \| null | абсолютный рост |
| 35 | `growth_relative_pct` | float \| null | относительный рост, % |
| 36 | `quality_weighted` | float \| null | взвешенное качество |
| 37 | `negative_review_share` | float \| null | доля негативных отзывов |
| 38 | `metric_details_json` | array | служебная расшифровка метрик |

**Пример карточки** (реальная строка `products.csv` study `50177b78-…`; длинные
`description`, `photos_json`, `field_status_json` и `observation_ids_json` сокращены — имена
полей и остальные значения дословно из экспорта):

```json
{
  "study_id": "50177b78-abb5-4aed-905c-106a6aef43eb",
  "listing_id": "1286722243",
  "source_url": "https://www.etsy.com/listing/1286722243",
  "seller_id": "34437387",
  "title": "Master Chief Controller Holder: Halo Gamer Desk Decor",
  "description": "The Master Chief Controller ,Phone Stand , Holder | Halo Infinite Handcrafted Perfect Gift for Gamer, Fan …",
  "physical_type": "physical",
  "relevance": "needs_checking",
  "price_kind": "from",
  "processing_status": "succeeded",
  "classification_json": {"compatibility": null, "features": {}, "physical_type": "physical", "print_method": null, "relevance": "needs_checking"},
  "classification_evidence_json": {"rules_version": "r1", "source": "plan_classification_rules"},
  "price_minor": 864785,
  "price_high_minor": null,
  "currency_exponent": 2,
  "currency": "TRY",
  "listing_rating": null,
  "listing_review_count": null,
  "photos_json": [{"alt_text": "Master Chief Halo controller holder with Spartan soldier design, perfect for Xbox and PS5 controllers, ideal for gamer room decor", "full_height": 3000, "full_width": 2250}],
  "attributes_json": {"converted_price": null, "dimensions": {"item_dimensions_unit": null, "item_height": null, "item_length": null, "item_width": null}, "favourites": 34, "has_variations": false, "language": "en-US", "listing_type": "physical", "materials": ["PLA"], "personalisation": {"is_customizable": false, "is_personalizable": false}, "processing_days": {"max": 9, "min": 7}, "state": "active", "tags": ["gaming accessory", "controller stand", "gaming stand", "phone stand", "gift for gamer", "xbox controller", "gaming setup", "controller holder", "gift for him", "gaming controller", "Master Chief", "gamer gift", "ps controller"], "taxonomy_id": "864", "url_kind": "derived_permalink"},
  "field_status_json": {"badges": "missing", "converted_price": "missing", "description": "observed", "listing_rating": "missing", "listing_review_count": "missing", "price": "observed", "title": "observed"},
  "observation_ids_json": ["ac780935-f3e9-52c7-8fec-e080bc8c49b5", "1c737e84-1b77-5b7b-af8b-0019c95c47a7"],
  "observed_at": "2026-11-09T23:54:09.458Z",
  "query_ids_json": ["2f45cd2e-1339-42e8-be2b-03ceca86c62b", "95e1b3ba-3fac-4a4f-8699-0b0f02d602fd"],
  "coverage_ids_json": [],
  "selected_for_review": false,
  "selection_reason": "not_selected",
  "eligible_for_ranking": false,
  "activity_n30": null,
  "observed_n30": null,
  "sustained_n90": null,
  "sustained_active_windows": null,
  "sustained_floor": null,
  "growth_absolute": null,
  "growth_relative_pct": null,
  "quality_weighted": null,
  "negative_review_share": null,
  "metric_details_json": []
}
```

**Что из карточки читает агент.** Для повестки агент использует только содержательные поля:
`listing_id`, `title`, `description`, `source_url`, `seller_id`, `physical_type`, `relevance`,
`price_minor`, `currency`, `currency_exponent`, `attributes_json` (`tags`, `materials`,
`favourites`, `taxonomy_id`), `observed_at`. Метрики (`activity_n30` … `negative_review_share`)
и `*_ids_json` в текст повестки не переносятся: повестка — про новостной фон, а не про скоринг.
Отсутствующее поле = `null`; отсутствие `title` — карточка невалидна.

---

## 2. Пайплайн повестки

Одна карточка → одна повестка. Никакой склейки. Файл результата: `data/agendas/<listing_id>.md`
(тот же `listing_id`, что у карточки). Повторный запуск по той же карточке перезаписывает файл.

| шаг | вход | кто работает | действие | выход |
|---|---|---|---|---|
| 1. Разбор карточки | карточка (§1) | LLM | выделить суть товара, нишу, ключевые сущности (франшизы/персонажи/технологии) и 3–6 англоязычных поисковых запросов по западному рынку | JSON: `суть` (1–2 предложения), `ниша`, `сущности[]`, `запросы_en[]` |
| 2. Сбор новостей | запросы_en, окно 90 дней | HTTP, без LLM | по каждому запросу — Google News RSS (§4), дедупликация по заголовку; если выдача пуста — Bing News RSS с окном 365 дней | пул кандидатов: `id`, `title`, `source`, `published`, `link`, `summary` |
| 3. Отбор релевантных | пул кандидатов + суть карточки | LLM | выбрать до 8 новостей, у которых видна связь с товаром; каждому — причина одной фразой; лишнее отбросить | список `[S1]…[S8]` с привязкой к кандидату |
| 4. Извлечение фактов | отобранные новости (заголовок, СМИ, дата, ссылка) | LLM | сформулировать 5–12 фактов новостного фона, каждый с маркером источника `[S#]`; запрещено добавлять факты, которых нет в заголовках/СМИ/датах | список фактов с `[S#]` |
| 5. Оценка связи | карточка + факты + отобранные новости | LLM | определить силу связи (`сильная`/`средняя`/`слабая`/`нет`), что подтверждает и что опровергает, риски, чего не хватает («что досмотреть») | вердикт-блок: сила, обоснование, риски, пробелы |
| 6. Сборка документа | выходы шагов 1–5 | LLM | собрать Markdown строго по структуре §3, в конце — однозначный итог «связь есть/нет + сила + keep/drop» | `data/agendas/<listing_id>.md` |

**Правила пайплайна:**
- 5 обращений к LLM на карточку (шаги 1, 3, 4, 5, 6) + сетевые вызовы RSS на шаге 2.
- Шаги 1, 3, 4, 5 дают по одному конкретному выводу, и этот вывод обязан попасть в документ
  (разделы 1, 3, 4, 5 §3) — документ не пересказ, а вывод на каждом шаге.
- Если на шаге 2 пул пуст или на шаге 3 отобрано 0 новостей — пайплайн не «додумывает»:
  шаг 4 выдаёт «данных мало», шаг 5 — силу `нет`, шаг 6 пишет документ с этим выводом и
  решением `drop`.
- Шаг 2 — единственный источник фактов; шаги 4–6 не имеют права добавлять внешние факты.

---

## 3. Структура документа-повестки

Один файл `data/agendas/<listing_id>.md`, Markdown. Разделы идут строго в этом порядке,
названия — как здесь (нумерация в заголовках сохраняется).

**Шапка файла** (до первого раздела): заголовок `# Повестка: <title карточки>` и служебный
блок «Карточка / listing_id / ссылка / площадка / цена / дата генерации / окно новостей».

| # | раздел | обязательное содержание |
|---|---|---|
| 1 | `## 1. Карточка и суть товара` | что за товар (1 абзац своими словами), ниша, ключевые сущности, вывод шага 1: по каким англоязычным запросам искать и почему |
| 2 | `## 2. Что искали и что нашли` | перечень запросов, окно дат, сколько новостей пришло, вывод шага 2: покрывает ли фон нишу или пул пуст |
| 3 | `## 3. Отобранные новости` | список отобранных новостей: `[S#] Заголовок — СМИ, дата` + по одной строке «почему отобрано»; вывод шага 3: какая картина складывается |
| 4 | `## 4. Факты новостного фона` | 5–12 фактов абзацами/пунктами, **каждый факт с маркером `[S#]`**; вывод шага 4: что фон доказывает, а что нет. При пустом фоне — честная фраза «данных мало: новостей по нише не найдено» |
| 5 | `## 5. Почему это будут покупать` | 2–5 конкретных пунктов обычным языком: реальный спрос, устойчивость тренда, понятная аудитория, какую проблему решает товар; каждый пункт с основанием `[S#]` или из карточки. Если признаков устойчивого спроса нет — прямо это сказать |
| 6 | `## 6. Почему это НЕ будут покупать` | 2–5 конкретных пунктов: спроса нет вообще, тренд мёртв или разовый, некому продавать (непонятно, кто платит), товар копируется до нулевой маржи, не переносится на рынок РФ. Нишевость причиной отказа не считается. При решении `drop` — главная причина отказа |
| 7 | `## 7. Риски и пробелы` | риски опоры на найденный тренд + обязательный пункт «что досмотреть» (чего не хватает для решения; если всё достаточно — прямо сказать «досматривать нечего»). Блок не может быть пустым |
| 8 | `## 8. Источники` | нумерованный список: `[S#] Название — СМИ, дата, URL` для каждого источника, упомянутого в разделах 4–6. Источников без `[S#]`-использования в списке не бывает, и наоборот |
| 9 | `## 9. Вывод` | три отдельные строки в жёстком формате: `Связь: есть` / `Связь: нет`; `Сила связи: сильная\|средняя\|слабая\|нет`; `Решение: keep` / `Решение: drop`. Ниже — 1–3 предложения обоснования, вытекающего из разделов 5 и 6 |

**Правила документа:**
- каждый раздел 1–9 присутствует всегда, даже при пустом новостном фоне;
- в разделах 4, 5 и 6 нет утверждения без маркера `[S#]`;
- итог раздела 9 однозначен: никаких «возможно, стоит»; `keep` — брать товар в разработку,
  `drop` — не брать (в том числе при недостатке данных);
- `keep` ставится только при сходящихся факторах: спрос = да, тренд = устойчивый, аудитория =
  понятная (нишевость допустима: узкий сегмент — нормальная прибыльная ниша), сила связи
  средняя или сильная, фактов не меньше трёх. Одна связь с новостным фоном `keep` не даёт;
- агент различает карточки: и «всё берём», и «всё не берём» — ошибка оценки, а не результат;
- авторское право, лицензии, патенты, товарные знаки и IP в повестке не рассматриваются и не
  упоминаются: такие упоминания вычищаются из документа.

---

## 4. Механизм веб-поиска

**Основной канал — Google News RSS, запасной — Bing News RSS.** Прямого веб-поиска у DeepSeek
API нет (probe 09.12.2026: эндпоинт `chat/completions` жив, но инструмента веб-поиска в
OpenAI-совместимом API DeepSeek нет).

Запрос основного канала:

```
GET https://news.google.com/rss/search
    ?q=<запрос_en> when:90d
    &hl=en-US&gl=US&ceid=US:en
```

- Параметры `hl/gl/ceid = en-US/US` жёстко задают западную выдачу — это и есть «новости той
  стороны рынка». Карточка с Etsy → рынок США → англоязычный фон.
- Окно: `when:90d` в запросе + проверка `pubDate` (всё старше окна отбрасывается).
- Выдача: до 100 новостей на запрос. Из элемента берём `title`, `source` (СМИ), `pubDate`, `link`.
- Проверено 09.12.2026: HTTP 200, 35–100 items на запрос, СМИ западные (IGN, GamingTrend, SlashGear).
- Ограничение канала: Google отдаёт **HTTP 429 / сброс соединения** при частых запросах (проверено:
  после ~30 запросов за полчаса канал блокируется на IP на десятки минут). Поэтому запросы идут
  параллельно, по 4 на карточку, с таймаутом 15 с.

**Запасной канал (если Google вернул 0 новостей или недоступен):**

```
GET https://www.bing.com/news/search?q=<запрос>&format=rss&setlang=en-US&cc=US
```

- Bing ранжирует выдачу по релевантности, а не по свежести (probe: свежих новостей по нише может
  не быть вовсе), поэтому для запасного канала окно расширяется до **365 дней**.
- Bing отдаёт прямую ссылку на статью паблишера и краткий анонс (`description`); СМИ берётся из
  домена, если в RSS нет имени источника.
- Какой канал и какое окно реально использованы, **пишется в шапке повестки** («Окно новостей:
  последние N дней, канал: …»): читатель видит, на чём построен документ.

**Если оба канала не ответили** (сеть/429 на всех запросах) — повестка **не пишется**: API
возвращает читаемую ошибку «Новостной канал недоступен…, повторите через несколько минут».
Пустой фон и недоступный канал не смешиваются: «данных мало» пишется только когда канал ответил,
но новостей по нише нет.

**Что не используется:** DuckDuckGo HTML (probe: 202, антибот-заглушка), Yahoo News RSS (probe: 500),
GDELT DOC API (probe: 429/0 статей на нишевые запросы), поиск внутри LLM (его нет).

**Ссылки Google News** (`news.google.com/rss/articles/...`) открываются в браузере, но тело статьи
машине не отдаётся (probe: 200, JS-обёртка «Google News»), поэтому факт в повестке — это публикация:
заголовок + анонс (если он есть) + СМИ + дата + ссылка, а не пересказ статьи.

---

## 5. Пул западных источников

Пул не задаётся жёстким белым списком домены-в-домен (Google News RSS не отдаёт домен), но
задаётся правилом и перечнем ориентиров.

**Правило отбора источника:** source name из RSS должен быть западным англоязычным СМИ или
профильным изданием (игры, техника, дизайн, хобби, ремесло). Отбрасываются: русскоязычные и
азиатские СМИ, пресс-релизные агрегаторы (PRNewswire, Business Wire, EIN Presswire),
«news aggregator»-мусор и источники без названия.

**Ориентиры по нишам:**
- гейминг и периферия: IGN, GamesRadar+, PC Gamer, Polygon, Kotaku, Dexerto, GamingTrend, GameSpot, Eurogamer, ScreenRant, ComicBook;
- техника и гаджеты: The Verge, Engadget, TechRadar, CNET, Digital Trends, Tom's Hardware, Wired, SlashGear, Gizmodo;
- массовые западные: BBC, Reuters, AP, The Guardian, The New York Times, USA Today, Business Insider, CNN;
- дизайн/ремесло/хобби и маркетплейсы: Creative Bloq, Designboom, Craft Business, Etsy News (официальный блог).

**Что подтверждено на реальной выдаче** (запросы по нише «controller stand», 09.12.2026):
IGN, GamingTrend, SlashGear, The Daily Tribune — все западные, правило работает.

**Как источник попадает в повестку:** только через шаги 3–4 пайплайна; в документе он
указывается строкой `[S#] Название — СМИ, дата, URL` (URL — тот `link`, что пришёл из RSS).
