# Изолированное UI-тестирование Google (pytest + Playwright + mitmproxy)

Проект проверяет UI поиска Google в реальном браузере Chromium через **Playwright**, используя **pytest** и **mitmproxy** (Python-аддон + subprocess `mitmdump`) в качестве HTTPS-прокси.

Данные поиска **не приходят с боевого бэкенда Google**: запросы к `https://www.google.com/search?...` перехватываются прокси и получают заранее сгенерированный статический HTML-файл с выдачей. По умолчанию так же отдаётся и локальный HTML-каркас главной страницы Google — поэтому весь основной набор тестов **полностью герметичен и работает даже без доступа к Google**.

## Зачем мокается и выдача, и каркас страницы

Цель тестов — проверять **UI и пользовательский сценарий**, а не поисковую выдачу или сетевую доступность Google. Если ходить за HTML главной страницы в живой `google.com`, тесты начинают зависеть от:

- страницы cookie-согласия (`consent.google.com`), региональных редиректов и локализации;
- A/B-экспериментов, капчи и антибот-защиты;
- доступности конкретных IP Google и работы сети/DNS.

Поэтому в режиме по умолчанию (`live_homepage=False`):

1. `https://www.google.com/` → локальный `fixtures/homepage.html` (реальная нативная GET-форма `<form action="/search" method="get">` с полем `name="q"`, обработкой Enter и кнопкой отправки).
2. `https://www.google.com/search?...` → локальный `fixtures/search_results.html` (предсгенерированная SERP-страница с предсказуемыми заголовками, ссылками и сниппетами).
3. Любые остальные внешние запросы (трекеры, аналитика, сторонние сайты, незамоканные ресурсы Google) блокируются локально — без обращения в интернет.

При этом браузер открывает настоящий URL `https://www.google.com/`, пользователь вводит текст в поле поиска, нажимает кнопку или `Enter`, браузер сам формирует URL `/search?q=...` и выполняет навигацию, а mitmproxy возвращает заданную заранее выдачу.

Для проверки совместимости с **живым** HTML каркаса главной страницы Google предусмотрен отдельный opt-in тест (`--live-homepage`): в нём главная страница загружается с настоящего `google.com`, но `/search` **всё равно мокается**.

## Схема работы

```text
┌──────────────────────┐   HTTP CONNECT (HTTPS)   ┌─────────────────────────────┐
│ Chromium (Playwright)│ ───────────────────────► │ mitmdump (подпроцесс Python)│
│ proxy=127.0.0.1:PORT │                          │ mitmproxy_addon.py          │
│ ignore_https_errors  │ ◄─────────────────────── │ connection_strategy=lazy    │
└──────────────────────┘   X-Mitmproxy-Mock header └──────┬──────────────────────┘
                                                         │
                             ┌───────────────────────────┼───────────────────────────┐
                             ▼                           ▼                           ▼
                  fixtures/homepage.html     fixtures/search_results.html      Локальный блок
                  (мок главной страницы)     (мок выдачи /search)              (200 без сети)
```

Ключевые детали:

- **`connection_strategy=lazy`** у `mitmdump`: mitmproxy подключается к апстриму только если аддон не установил `flow.response`. Мокнутый ответ формируется в хуке `request` **до** открытия какого-либо TCP-соединения к серверам Google.
- **HTTPS без установки CA в ОС**: `mitmdump` создаёт временный локальный CA в своём `confdir`, а контекст Playwright создаётся с `ignore_https_errors=True`. Сертификаты в системное хранилище Windows/macOS/Linux не добавляются.
- **Никакого кэша Service Worker**: в контексте выставлено `service_workers="block"`, ответы отдаются с `Cache-Control: no-store`.
- **QUIC отключён** (`--disable-quic` и настройки браузера в `tests/conftest.py`), чтобы трафик гарантированно шёл через HTTP-прокси, а не мимо него по HTTP/3.
- **Проверяемость мока**: каждый ответ с фикстурой содержит заголовок `X-Mitmproxy-Mock: google-search` или `X-Mitmproxy-Mock: google-homepage`. Дополнительно аддон ведёт JSONL-журнал всех решений (`mock_search`, `mock_homepage`, `block_external`, `passthrough_google` и т.д.), по которому тесты доказывают, что ни один `/search` не ушёл наружу.

## Структура проекта

```text
.
├── conftest.py                        # CLI-флаг --live-homepage
├── pyproject.toml                     # Зависимости, настройки pytest и маркеры
├── requirements.txt                   # Зависимости для pip install -r
├── proxy_manager.py                   # Запуск/остановка mitmdump, выбор порта, healthcheck, журнал
├── mitmproxy_addon.py                 # Аддон mitmproxy: мок /search и главной, блокировка внешних хостов
├── mock_data/
│   ├── homepage.json                  # Исходные тексты для каркаса главной страницы
│   └── search_results.json            # Заранее заданные поисковые результаты (источник данных мока)
├── scripts/
│   └── generate_mock_fixture.py       # Генератор HTML-фикстур из mock_data/*.json
├── fixtures/
│   ├── homepage.html                  # Предсгенерированный каркас google.com (коммитится в репозиторий)
│   └── search_results.html            # Предсгенерированная выдача поиска (коммитится в репозиторий)
├── tests/
│   ├── conftest.py                    # Фикстуры Playwright (прокси, контекст, журнал, live-режим)
│   ├── test_google_search_ui.py       # E2E UI-тесты в Chromium через mitmproxy
│   └── test_mitm_addon.py             # Быстрые unit-тесты аддона и синхронности фикстур
└── .github/workflows/tests.yml        # Пример запуска в GitHub Actions
```

## Требования

- Python **3.11+** (рекомендуется **3.12**, проверено на Python 3.12 + mitmproxy 12 + Playwright 1.66);
- ОС: Windows, Linux или macOS;
- для основного набора тестов доступ к интернету нужен **только один раз** — чтобы скачать пакеты и браузер Chromium. Во время самих тестов обращения к внешним серверам не выполняются.

## Установка

### Вариант 1: стандартный `venv` + `pip`

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
```

Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
# В Linux для системных библиотек браузера можно использовать: playwright install --with-deps chromium
python -m playwright install chromium
```

> Если на Windows активирование скриптом блокируется политикой выполнения PowerShell, либо выполните `Set-ExecutionPolicy -Scope Process Bypass`, либо вызывайте интерпретатор напрямую: `.\.venv\Scripts\python.exe -m pytest`.

### Вариант 2: через `uv`

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt   # Windows: .venv\Scripts\python.exe
.venv/bin/python -m playwright install chromium                # Windows: .venv\Scripts\python.exe -m playwright install chromium
```

## Запуск тестов

Все команды выполняются из корня проекта (в активированном виртуальном окружении).

### Основной герметичный набор (по умолчанию)

```bash
pytest -v
```

Он включает:

- `test_google_homepage_search_renders_pre_generated_results_offline[button_click]` — открытие `https://www.google.com`, ввод уникального запроса, клик по кнопке «Google Search», проверка выдачи;
- `test_google_homepage_search_renders_pre_generated_results_offline[press_enter]` — тот же сценарий с отправкой формы клавишей `Enter`;
- `test_search_results_page_matches_pre_generated_html_fixture` — прямой переход на `/search`, побайтовое совпадение ответа с файлом фикстуры, проверка заголовков, ссылок, порядка и сниппетов;
- `test_mock_result_links_point_to_expected_urls_without_external_fetch` — клик по найденной ссылке ведёт на правильный `href`, но внешний сайт перехватывается и не запрашивается;
- `test_non_google_search_url_is_not_served_from_google_fixture` — `/search` на чужом домене не подменяется фикстурой Google, а блокируется;
- unit-тесты `test_mitm_addon.py` (мокирование `/search` и `HEAD`, региональные домены, cookie согласия, редирект с `consent.google.com`, защита от доменов-ловушек `google.com.attacker.tld`, синхронность фикстур с `mock_data`).

Ожидаемый результат: все тесты проходят, opt-in live-тест пропускается (`skipped`).

### Полезные режимы запуска

```bash
# Запуск с видимым окном браузера
pytest --headed

# Замедление действий для визуального контроля (мс)
pytest --headed --slowmo 500

# Только unit-тесты аддона (браузер и mitmdump не запускаются)
pytest tests/test_mitm_addon.py

# Только E2E-тесты главной страницы
pytest -m homepage

# Запись trace / видео для отладки
pytest --tracing retain-on-failure --video retain-on-failure
```

Скриншоты при падении (`--screenshot only-on-failure`) и другие артефакты складываются в каталог `test-results/` (настроено в `pyproject.toml`).

### Opt-in проверка с живым каркасом google.com

```bash
pytest --live-homepage -m live_homepage -v
```

Этот режим запускает отдельный экземпляр `mitmdump` с `live_homepage=True`: каркас `https://www.google.com/` и его статика загружаются из сети (аддон автоматически подставляет cookie `SOCS=CAI` против страницы согласия), а `/search` по-прежнему отвечает из локального файла. Если сеть блокирует доступ к Google (ответ прокси `5xx`), тест корректно помечается `skipped` с объяснением, не ломая основной набор.

## Как поменять моковую выдачу

1. Отредактируйте `mock_data/search_results.json` — тексты `title`, `url`, `display_url`, `snippet` и `stats_text`.
2. Перегенерируйте HTML-файл:

   ```bash
   python scripts/generate_mock_fixture.py
   ```

   Скрипт экранирует HTML-спецсимволы и детерминированно пересоздаёт `fixtures/search_results.html` (и `fixtures/homepage.html` из `mock_data/homepage.json`).
3. Запустите тесты. Unit-тест `test_committed_fixtures_match_mock_source_data` следит, чтобы закоммиченный HTML не расходился с JSON-источником.

Файл `fixtures/search_results.html` отдаётся как есть, независимо от введённого запроса — это принципиально для тестирования **только UI** статически заданным выводом. При этом тесты проверяют, что введённый пользователем запрос действительно дошёл до прокси в параметре `q` (через `page.url` и JSONL-журнал mitmproxy).

Если понадобятся **разные заранее заготовленные выдачи под разные запросы**, достаточно добавить в `GoogleSearchMockAddon` словарь `{query: Path(...)}` и выбирать нужный файл в ветке `mock_search` по `parse_qs(...)` (для неизвестных запросов можно оставить дефолтную фикстуру).

## Что именно проверяется в UI-тестах

- поле поиска видимо, принимает ввод и сохраняет введённое значение до отправки;
- отправка формы (кликом или `Enter`) приводит к навигации на `https://www.google.com/search?...&q=<введённый текст>`;
- HTTP-ответ на `/search` вернул именно mitmproxy (`200`, `X-Mitmproxy-Mock: google-search`), а в журнале нет ни одного `passthrough_google` к `/search`;
- контейнер результатов `#search` виден, количество карточек `.g` строго равно числу элементов в JSON (ни одного живого результата не добавилось);
- список `h3` (заголовки), `a[href]` (ссылки) и `.VwiC3b` (сниппеты) в точности совпадает с предзаданными значениями и их порядком;
- клик по результату переходит на ожидаемый URL и перехватывается прокси (`X-Mitmproxy-Blocked: external`).
