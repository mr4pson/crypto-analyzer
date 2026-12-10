# WORKLOG — crypto-analyzer

Журнал работы над проектом. **Новые записи добавляются СВЕРХУ раздела «Журнал».**
Правила ведения — в скилле `.agents/skills/project-handoff/SKILL.md`.

---

## 1. Текущее состояние (обновлять при каждой записи)

- **Цель проекта:** платформа для исследования и (в будущем) автоматической торговли криптой на горизонтах минуты/часы (НЕ скальпинг). Сначала бэктест и paper trading, live — только после положительных out-of-sample результатов.
- **Стек (решено):** Nx 24 (интегрированный стиль, tsconfig paths), Yarn classic 1.22, NestJS 12 (api + worker), Angular 22 + PrimeNG 22 (web), Vitest, MySQL 8, Redis (+BullMQ), CCXT для бирж.
- **Статус: этап 0 («каркас») в основном выполнен.**
  - Созданы `apps/api`, `apps/worker` (NestJS), `apps/web` (Angular + PrimeNG, дашборд с проверкой `/api/health`), libs: `core`, `indicators` (SMA/EMA), `strategy` (интерфейс + `EmaCrossStrategy`), `backtest` (минимальный long-only движок с комиссиями), `exchange` (интерфейсы `MarketDataPort`/`ExecutionPort`), `data-access` (пока заглушка).
  - Docker и не-Docker запуск настроены (`docker-compose.yml`, `docker/`, `.env.example`, `README.md`, скрипты `yarn dev|infra:up|docker:up`).
  - Проверено: `yarn nx run-many -t test lint typecheck` — 24/24 ок; `build` api/worker/web ок; собранный api отвечает `GET /api/health` 200.
  - Проверен гибридный запуск инфраструктуры: `yarn infra:up` поднял MySQL и Redis, оба контейнера `healthy`. Worker проверен с реальным Redis через BullMQ. Профиль Compose `app` ещё не проверен.
- **Сделано сверх этапа 0:** git инициализирован (ветка `main`, автор коммитов — плейсхолдер «Antigravity Agent», при желании сменить `git commit --amend --reset-author`); `libs/config` (zod-валидация env, `loadEnv()`, жёсткая блокировка live: нужны `TRADING_MODE=live` + `ALLOW_LIVE_TRADING=true` + ключи); `libs/data-access` на **Kysely + mysql2** (схема, миграция `001_init` для `symbols`/`candles`, `SymbolRepository`, `CandleRepository` с батч-upsert/range/latestOpenTime, Nest `DatabaseModule`). Worker применяет миграции при старте; `/api/health` показывает `database: up|down`.
- **Этап 1 («Данные»):** загрузка и хранение истории проверены на OKX и MySQL 8.4. `POST /api/backfill` запрашивает недостающие интервалы через `CandleRepository.missingRanges` и сохраняет только закрытые свечи. Проверено расширение загрузки с суток до двух суток, в MySQL 2879 минутных свечей `BTC/USDT` без пропусков. Повторный запрос добавил 0 строк. Интеграционный тест репозиториев запускается через Nx с `MYSQL_INTEGRATION_URL`. `CcxtMarketData.subscribeCandles` реализован через polling, запись свечей из подписки в MySQL ещё предстоит.
- **Этап 2 («Бэктестер»):** `POST /api/backtest` сохраняет запрос в MySQL и возвращает HTTP 202 с `runId`. Worker выполняет прогон через BullMQ/Redis и записывает результат в MySQL. `GET /api/backtest/:runId` показывает `queued`, `running`, `completed` или `failed`. Проверены восстановление после недоступности Redis, сохранность прежних прогонов и обработка неполной истории.
- **Этап 3 («Дашборд»):** добавлена история `/backtests` и детали `/backtests/:runId`. Web читает список, параметры, статусы, метрики и сделки через API на 3000. Проверены старые и новые прогоны, пагинация списка и раскрытие сделок.
- **Агрегация:** `POST /api/backtest` с `aggregateFrom: "1m"` собирает целевые свечи потоково из MySQL. Используются полные интервалы UTC, при пропуске минуты прогон завершается ошибкой. В истории указано, если свечи собраны из минутных.
- **Следующий шаг:** live-подписка `subscribeCandles` и сохранение новых закрытых свечей.
- **Блокеры / открытые вопросы:** исходный `yarn dev` нужно перезапустить после пересборки, API на 3000 не отвечает и web-прокси возвращает 502. Браузер показывает предупреждение `Invalid PrimeUI License` на Overview и Backtests. **Binance (451) и Bybit (403) блокируют регион пользователя** — по умолчанию `EXCHANGE=okx` (обходить блокировки нельзя; не пытаться). Для локального MySQL в `DATABASE_URL` закреплён публичный RSA-ключ контейнера. Если MySQL сгенерирует новый ключ (например, при создании нового тома), обновить параметр `serverPublicKey`. Бюджет бандла web поднят до 800kb/1.5mb из-за PrimeNG.

## 2. Принятые решения

| Дата       | Решение                                                                                                                           | Причина                                                                                                      |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| 2026-12-10 | Не скальпинг, а горизонты минуты/часы                                                                                             | Комиссии и скорость делают скальпинг невыгодным для розницы                                                  |
| 2026-12-10 | Nx + NestJS + Angular, Yarn                                                                                                       | Выбор пользователя                                                                                           |
| 2026-12-10 | MySQL 8 вместо Postgres/Timescale                                                                                                 | Выбор пользователя; объёмов свечей хватает. Доступ к БД через слой репозиториев, чтобы БД можно было сменить |
| 2026-12-10 | Цены в БД как `DECIMAL(20,8)`, PK свечей `(symbol_id, timeframe, open_time)`                                                      | Точность и быстрые range-выборки                                                                             |
| 2026-12-10 | Источники данных: публичные API бирж (Binance, Bybit, OKX) через CCXT; история — дампы data.binance.vision                        | Бесплатно, ключи для данных не нужны                                                                         |
| 2026-12-10 | Бот-готовность: стратегия не знает об источнике данных и исполнении. Порт `ExecutionPort` с реализациями Simulated / Paper / Live | Один код стратегии для бэктеста, paper и live                                                                |
| 2026-12-10 | Live-торговля по умолчанию ВЫКЛЮЧЕНА (флаг конфигурации), API-ключи только без права вывода                                       | Безопасность                                                                                                 |
| 2026-12-10 | Yarn установлен глобально (`npm i -g yarn`, 1.22.22), т.к. corepack отсутствует в Node 26                                         | Окружение                                                                                                    |
| 2026-12-10 | Angular UI: **PrimeNG** (тема Aura, `@primeuix/themes`), SCSS                                                                     | Богатые таблицы/карточки для дашборда; v22 совместим с Angular 22                                            |
| 2026-12-10 | Workspace в интегрированном стиле (tsconfig paths), не TS project references                                                      | `@nx/angular` не поддерживает project references                                                             |
| 2026-12-10 | Алиасы libs: `@crypto-analyzer/<lib>`; не-buildable libs                                                                          | Простота, исходники потребляются приложениями                                                                |
| 2026-12-10 | Тесты — Vitest везде                                                                                                              | Дефолт Angular 22 / Nest 12 (ESM)                                                                            |
| 2026-12-10 | Запуск и с Docker, и без: приложения зависят только от `DATABASE_URL`/`REDIS_URL`                                                 | Требование пользователя                                                                                      |
| 2026-12-10 | Запуск окружения: Docker (compose)                                                                                                | Выбор пользователя (но Docker ещё надо установить)                                                           |
| 2026-12-10 | БД-доступ: **Kysely** + mysql2, миграции в коде (`kysely/migration`), без ORM                                                     | Выбор пользователя; типобезопасный SQL, удобный upsert для свечей                                            |
| 2026-12-10 | Конфиг: zod + `process.loadEnvFile`, реальные env-переменные приоритетнее `.env`; `@nestjs/config` не используется                | Меньше зависимостей; Docker передаёт env напрямую                                                            |
| 2026-12-10 | Live-торговля — двойной замок: `TRADING_MODE=live` И `ALLOW_LIVE_TRADING=true` И ключи                                            | Безопасность                                                                                                 |
| 2026-12-10 | Биржа по умолчанию — **OKX** (`EXCHANGE=okx`)                                                                                     | Binance/Bybit недоступны из региона пользователя; OKX, Kraken, Coinbase проверены                            |
| 2026-12-10 | Подписка на свечи реализована polling-ом (15 с), не WebSocket                                                                     | Для горизонтов минуты/часы достаточно; проще и надёжнее. WS можно добавить за тем же `MarketDataPort`        |
| 2026-12-10 | Первый REST-запуск бэктеста синхронный, до 20 000 свечей. Sharpe возвращается на свечу при нулевой безрисковой ставке.             | Ограничение работы одного запроса и явное указание периода метрики                                          |
| 2026-12-10 | Завершённый бэктест целиком сохраняется одним INSERT в `backtest_runs`. Результат хранится как текст с `JSON_VALID`.             | Один сохранённый ответ, точный возврат чисел и отсутствие частичной записи                                 |
| 2026-12-10 | Запросы и статусы хранятся в MySQL. BullMQ использует UUID прогона как ID задачи, worker повторно публикует отсутствующие задачи. | Принятые прогоны переживают недоступность Redis и перезапуск worker                                         |
| 2026-12-11 | Явная агрегация из 1m, только полные UTC-интервалы. Минутные строки читаются потоком, параметр источника хранится в прогоне.      | Воспроизводимая история без смешивания источников и хранения всех минутных строк в памяти                   |

## 3. Архитектура (целевая)

Полное описание — в [docs/ARCHITECTURE.md](ARCHITECTURE.md). Кратко:

```
apps/
  api/      NestJS: REST + WebSocket для UI
  worker/   NestJS: сбор данных, стратегии, исполнение, бэктесты (BullMQ)
  web/      Angular: дашборд, графики (Lightweight Charts), бэктесты, журнал
libs/
  core/       типы: Candle, Signal, Order, Position, Timeframe
  indicators/ RSI, EMA, ATR ...
  strategy/   интерфейс Strategy + реализации
  exchange/   обёртка над CCXT
```

Модули backend: MarketData, Indicators, Strategy, Backtest, Risk, Execution (`Simulated`/`Paper`/`Live`), Journal, Notifications (Telegram). News/Sentiment — позже, только как фильтр.

Запуск стратегий: `Strategy.onCandle(ctx) -> Signal | null` → `RiskManager` → `ExecutionPort`.

## 4. Окружение

- ОС: Windows, shell: PowerShell. Node v26.13.1, npm 11.20.0, Yarn 1.22.22 (глобально).
- Git: репозиторий инициализирован, текущая ветка `main`. По просьбе пользователя каждая успешно проверенная итерация завершается Git-коммитом.
- Docker Desktop установлен. Контейнеры MySQL 8.4 и Redis 7 запущены локально через Compose.
- Команды Nx запускать через `yarn nx ...`. Нюанс: в песочнице агента `yarn` падает (EPERM на `~/.yarnrc`), поэтому внутри песочницы использовался `npx nx ...`; команды, ставящие пакеты (`yarn add`, генераторы с установкой), запускались вне песочницы.
- Node 26 локально, но Docker-образы на `node:24` (Nest 12 — ESM, нужен Node ≥ 24.9).
- Порты: api 3000, worker 3001, web dev 4200, web в Docker 8080, MySQL 3306, Redis 6379.

## 5. Журнал (новые записи сверху)

### 2026-12-11 00:21 — Agent: Codex (GPT-6)

- Добавлены `aggregateCandles` в core, `CandleRepository.streamRange` и режим `aggregateFrom: "1m"` в worker. Полный OHLCV формируется из закрытых свечей. Чтение и запуск по уже сохранённым свечам продолжают использовать прежний путь при отсутствии параметра.
- Проверено через отдельный worker на 3101 и очередь Redis: из истории OKX `BTC/USDT` получено 575 свечей 5m (прогон `6f79c4be-e7cd-46a9-84f2-aca832bba65b`) и 47 свечей 1h (прогон `3e130f74-1320-42e3-baf8-4a34e4177a5f`). Начальные и конечные цены сверены с MySQL. Неполный интервал дал `failed`, неверные границы и цель 1m дали HTTP 400. Старый прогон на 26 сделок читается.
- `yarn nx affected -t lint test build typecheck --skipNxCache` прошёл для 8 проектов и 51 теста, включая потоковое чтение MySQL. Тестовый worker остановлен. Исходный сеанс `yarn dev` по-прежнему требует перезапуска.
- **Следующий агент:** подключить в worker подписку `subscribeCandles` для записи новых закрытых свечей.

### 2026-12-11 00:13 — Agent: Codex (GPT-6)

- В приложении api добавлены `GET /api/backtests` и `GET /api/backtests/:runId`. Миграция `005_backtest_history_index` индексирует сортировку по времени и UUID. Список читает сводку без передачи снимка сделок, продолжение через `before` стабильно при одинаковом времени запусков. Маршрут чтения worker сохранён.
- В Angular добавлены история и детали прогона с параметрами, метриками, сделками и сообщением об ошибке. Проверены в браузере на временных портах 3100/4210: четыре сохранённых прогона, 26 сделок после раскрытия последней строки, причина `failed`, загрузка Overview.
- Проверены HTTP 200 для списка и деталей, следующая страница с `limit=1`, HTTP 400 для неверного лимита и 404 для неизвестного UUID. `yarn nx affected -t lint test build typecheck --skipNxCache` прошёл для 8 проектов и 45 тестов, включая MySQL.
- Тестовые процессы остановлены. Исходному `yarn dev` нужен перезапуск. PrimeNG показывает предупреждение о лицензии на обеих страницах.
- **Следующий агент:** проверить исходные порты после перезапуска и добавить агрегацию закрытых свечей по старшим таймфреймам.

### 2026-12-10 23:59 — Agent: Codex (GPT-6)

- Установлен BullMQ 5.81.6, добавлена миграция `004_queue_backtest_runs`. Worker принимает запрос до вычислений, создаёт статус `queued`, отправляет задачу в Redis и сохраняет результат или ошибку в MySQL. Прежние результаты доступны по исходным UUID со статусом `completed`.
- Проверен worker на 3101 с недоступным Redis: прогон `811f1982-b7ea-41c7-b9c6-c5f20fb72488` принят с HTTP 202 и остался `queued`. После запуска с рабочим Redis тот же UUID перешёл в `completed`, вернул 2879 свечей, 26 сделок и те же метрики, что в исходном прогоне. Неполный диапазон завершился со статусом `failed`.
- `yarn nx affected -t lint test build typecheck --skipNxCache` прошёл для 10 проектов и 54 тестов, включая интеграцию с MySQL. API на 3000 и web на 4200 ответили HTTP 200. Тестовый worker остановлен, исходный worker на 3001 требует перезапуска `yarn dev`.
- **Следующий агент:** добавить список сохранённых прогонов и показать их статусы в веб-интерфейсе.

### 2026-12-10 23:49 — Agent: Codex (GPT-6)

- Добавлены миграции `002_backtest_runs` и `003_preserve_backtest_result`, репозиторий `BacktestRunRepository` и маршрут `GET /api/backtest/:runId`. Синхронный POST ждёт записи в MySQL и возвращает `runId` и `createdAt`.
- При проверке нативная колонка MySQL `JSON` изменила последние разряды нескольких чисел. Миграция `003` перевела снимок в `LONGTEXT` с `JSON_VALID`. Ранее записанный прогон остался доступен.
- Прогон `db3b9150-39ed-426d-99ff-f087db9b0fff` на 2879 свечах вернул 26 сделок. На отдельном worker (3101) после остановки и запуска нового процесса ответ GET точно совпал с POST. Проверены HTTP 400 для некорректного UUID и 404 для неизвестного UUID. Отдельный worker остановлен.
- `yarn nx affected -t lint test build typecheck --skipNxCache` прошёл для трёх проектов. Прошёл 21 тест, включая точную запись и чтение результата в MySQL.
- Исходные порты 3000/3001 перестали отвечать после пересборки, web-прокси вернул 502. Требуется перезапуск пользовательского `yarn dev`.
- **Следующий агент:** добавить очередь BullMQ и статусы. Сохранённые результаты должны оставаться доступными по прежним UUID.

### 2026-12-10 23:41 — Agent: Codex (GPT-6)

- Добавлен `POST /api/backtest` для EMA в worker. Запрос задаёт биржу, пару, таймфрейм, UTC-период, параметры стратегии и издержки. История читается через `CandleRepository.range`. Результат содержит закрытые сделки, доходность, просадку, buy-and-hold, win rate, profit factor, expectancy и Sharpe на свечу.
- Проверено на работающем worker (3001): HTTP 200, 2879 свечей, 26 закрытых сделок. Проверены HTTP 400 для неверных дат, EMA и превышения лимита, 404 для отсутствующей пары, 422 при неполной истории. `GET /api/backfill` и health через web вернули HTTP 200.
- `yarn nx affected -t lint test build typecheck --skipNxCache` прошёл для четырёх проектов, включая 23 теста и проверку репозиториев на MySQL.
- Предыдущая итерация сохранена в коммите `e91eaf2`. Добавлен пример запуска бэктеста в README.
- **Следующий агент:** сохранить запуск и результат в `backtest_runs`, затем подключить очередь worker через BullMQ.

### 2026-12-10 23:35 — Agent: Codex (GPT-6)

- После перезапуска пользователем проверены API на 3000, worker на 3001 и web-прокси на 4200. Все вернули HTTP 200, API сообщил `database: up`, список задач worker пуст.
- Диагностический прогон через `node --import tsx` с `TSX_TSCONFIG_PATH=tsconfig.base.json` прочитал из MySQL 2879 минутных свечей OKX `BTC/USDT` без пропусков. `runBacktest` со стратегией EMA 12/26, комиссией 0,1% и проскальзыванием 0,05% на операцию вернул 26 закрытых сделок и конечный капитал. Временный скрипт удалён.
- **Следующий агент:** добавить штатный запуск прогона с параметрами и метриками. Результаты одноразовой проверки не сохранялись в MySQL.

### 2026-12-10 23:28 — Agent: Codex (GPT-6)

- Проверен запущенный `yarn dev`. Worker и web-прокси ответили HTTP 200, API вернул `database: up`. Через `POST /api/backfill` получено 1439 закрытых минутных свечей `BTC/USDT` с OKX, MySQL подтвердил непрерывность. Повторный запрос добавил 0 свечей.
- Воспроизведён сбой при расширении периода до двух суток. Worker начинал после последней сохранённой свечи и пропускал более старый интервал. `CandleRepository.missingRanges` теперь находит отсутствующие интервалы внутри запрошенного периода, а `BackfillService` загружает их по порядку.
- После правки контрольный запуск worker на 3101 догрузил 1440 свечей. В MySQL стало 2879 закрытых свечей без пропусков, повторный запрос добавил 0. Тестовый worker остановлен.
- Проверено: `yarn nx affected -t lint test build --skipNxCache` — 8 задач прошли, `yarn nx affected -t typecheck` — успешно. `yarn nx test data-access --skipNxCache` с `MYSQL_INTEGRATION_URL` — 4 теста прошли, включая проверку диапазонов и upsert в реальном MySQL. Тестовые записи откатываются транзакцией.
- **Следующий агент:** подключить чтение свечей из MySQL для существующего бэктестера. Сохранение результатов и очередь бэктэстов остаются отдельными задачами.

### 2026-12-10 23:20 — Agent: Codex (GPT-6)

- Воспроизведён `worker:serve:development (not ready)`. Миграции завершались с `PUBLIC_KEY_RETRIEVAL_NOT_ALLOWED`, поскольку `mysql2` отклонял получение RSA-ключа MySQL по соединению без TLS. До исправления `/api/health` возвращал `database: down`.
- Публичный RSA-ключ получен напрямую командой `docker compose exec -T mysql cat /var/lib/mysql/public_key.pem` и добавлен в `DATABASE_URL` локального `.env` как URL-кодированный параметр `serverPublicKey`.
- Проверено: `docker compose ps -a` показал оба контейнера как `healthy`, `SELECT 1` с закреплённым ключом прошёл. Отдельные запуски `yarn nx serve api` и `yarn nx serve worker` на 3100/3101 дали HTTP 200, `database: up` и `[]`. Worker применил миграцию `001_init`.
- Исходный сеанс `yarn dev` требует перезапуска для чтения `.env`. Загрузка и запись свечей пока не проверены.
- **Следующий агент:** после перезапуска проверить `GET /api/backfill` на 3001 и выполнить пробную загрузку свечей.

### 2026-12-10 22:40 — Agent: Antigravity (Claude Sonnet 5.5)

- Установлен `ccxt` 4.5.x. Реализованы `paginateCandles`, `CcxtMarketData`, `createPublicExchange` (libs/exchange) и `BackfillService`/`BackfillController` (apps/worker). Тесты: пагинация (границы, незакрытая свеча, отсутствие зацикливания), подписка с fake timers, resume-логика backfill.
- Живая проверка через `tsx` выявила баг: в рантайме `ccxt.exchanges` — массив id (типы описывают объект); исправлено. Вывод: юнит-тесты не заменяют живой smoke-тест.
- Binance и Bybit недоступны из региона (451/403) — default биржа сменена на OKX (`env.ts`, `.env.example`, `docker-compose.yml`).
- Проверено: `test lint typecheck build` по всем проектам успешно; live-загрузка с OKX успешна. **Не проверено:** запись в MySQL (нет Docker), `POST /api/backfill` целиком.
- **Следующий агент:** см. «Следующий шаг».

### 2026-12-10 22:30 — Agent: Antigravity (Claude Sonnet 5.5)

- `git init -b main` + первый коммит scaffold (убран случайный `api.out.log`, добавлен `.gitattributes` с `eol=lf`).
- Установлены `kysely`, `mysql2`, `zod` (`@nestjs/config` ставился и был удалён).
- Создана lib `config` (`@nx/js:library`, теги `scope:server,type:infra`) и наполнена `data-access` (см. «Сделано сверх этапа 0»). Kysely 0.29: `Migrator` импортируется из `kysely/migration`, а не из `kysely`.
- api/worker: `AppModule` вызывает `loadEnv()` и `DatabaseModule.forRoot(DATABASE_URL)`; api health проверяет БД через `pingDb`; worker запускает `MigrationService`.
- web: дашборд показывает статус БД.
- Проверено: `test lint typecheck build` по 10 проектам успешно; собранный api без MySQL отвечает 200 и `database: "down"`.
- **Не проверено:** реальное подключение к MySQL, миграции на живой БД, Docker.
- Коммит этой работы сделан отдельным коммитом после scaffold.

### 2026-12-10 22:17 — Agent: Antigravity (Claude Sonnet 5.5)

- **Пересоздан workspace.** Первый (пресет `apps`, TS project references) не поддерживается `@nx/angular`. Создан шаблон `angular-monorepo` (интегрированный стиль, Angular 22, `moduleResolution: bundler`), демо-проекты (shop/api/packages) удалены, конфиги очищены (убраны playwright, docker-плагин, release, express/ssr). Старые `.claude/.codex/.cursor/.opencode` удалены. Сохранены `docs/`, `.agents/`, `AGENTS.md`.
- Добавлен `@nx/nest`. Сгенерированы: `apps/api`, `apps/worker` (webpack, Vitest, e2e none), `apps/web` (Angular, scss, zoneless, proxy на api), libs `core`, `indicators`, `strategy`, `backtest`, `exchange`, `data-access` (`@nx/js:library`, без бандлера, импорт `@crypto-analyzer/<lib>`).
- Теги и границы модулей: `scope:shared|server|web`, `type:core|logic|infra|app`, правила в `eslint.config.mjs`.
- Реализовано: типы в `core`, `sma`/`ema`, `Strategy`/`MarketContext`/`EmaCrossStrategy`, `runBacktest` (fill на open следующей свечи, комиссии, slippage), порты в `exchange`, `GET /api/health`, дашборд PrimeNG (Aura, тёмная тема). Тесты есть у всех перечисленных частей.
- Docker: `docker-compose.yml` (mysql, redis + профиль `app`: api, worker, web), `docker/Dockerfile.node`, `docker/Dockerfile.web`, `docker/nginx.conf`, `.dockerignore`. Без Docker: см. `README.md`. `.env` добавлен в `.gitignore`.
- Проверено: тесты/lint/typecheck 24/24, build ок, health 200. **Не проверено:** Docker (не установлен).
- Не сделано: git init, ENV/Config-модуль, подключение БД/Redis, ORM, CCXT, реальный код worker.
- **Следующий агент:** см. «Следующий шаг» в разделе 1.

### 2026-12-10 21:59 — Agent: Antigravity (Claude Sonnet 5.5)

- Создан `docs/ARCHITECTURE.md`: цели, стек, структура и границы зависимостей, контракты (`Strategy`, `ExecutionPort`, `MarketDataPort`), поток данных, модель БД, риск-менеджмент, правила бэктеста, безопасность, env, дорожная карта, соглашения для агентов.
- Скилл `project-handoff` и `AGENTS.md` обновлены ссылкой на архитектуру.
- Код не менялся. **Следующий агент:** этап 0 дорожной карты (каркас).

### 2026-12-10 21:56 — Agent: Antigravity (Claude Sonnet 5.5)

- Создан пустой Nx workspace (`create-nx-workspace`, пресет `apps`, `--pm=yarn`, `--skipGit`), перенесён из подпапки `tmpws` в корень проекта.
- Установлен Yarn глобально.
- Создан этот ворклог и скилл `project-handoff` для передачи контекста между агентами.
- **Не сделано:** приложения NestJS/Angular, библиотеки, БД, git init.
- **Следующий агент:** начни с раздела «Текущее состояние», затем выполняй «Следующий шаг».

### 2026-12-10 21:46 — Agent: Antigravity (Claude Sonnet 5.5)

- Обсуждение с пользователем (без кода): шансы розничных трейдеров, нереалистичность скальпинга, архитектура, выбор БД (MySQL), требование «в будущем использовать как торгового бота».
