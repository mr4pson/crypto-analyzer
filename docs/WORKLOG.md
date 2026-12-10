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
  - НЕ проверено: Docker-файлы и compose (Docker не установлен), подключение к MySQL/Redis (кода подключения ещё нет), `yarn dev` целиком.
- **Следующий шаг:** (1) `git init` и первый коммит (по согласованию с пользователем); (2) конфиг/ENV-модуль в Nest (читать `.env`: `DATABASE_URL`, `REDIS_URL`, `TRADING_MODE`); (3) слой БД в `libs/data-access` (миграции: `symbols`, `candles`) и подключение MySQL; (4) этап 1 — загрузка истории BTC/USDT через CCXT в `libs/exchange` + MarketData в `apps/worker`.
- **Блокеры / открытые вопросы:** Docker не установлен (нужен для `yarn infra:up`) — либо поставить Docker, либо локальные MySQL 8 + Redis. Выбор ORM (Prisma/TypeORM/Drizzle/Kysely) не сделан. Бюджет бандла web поднят до 800kb/1.5mb из-за PrimeNG.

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
- Git: установлен, но репозиторий НЕ инициализирован (workspace создан с `--skipGit`).
- Docker: не установлен.
- Команды Nx запускать через `yarn nx ...`. Нюанс: в песочнице агента `yarn` падает (EPERM на `~/.yarnrc`), поэтому внутри песочницы использовался `npx nx ...`; команды, ставящие пакеты (`yarn add`, генераторы с установкой), запускались вне песочницы.
- Node 26 локально, но Docker-образы на `node:24` (Nest 12 — ESM, нужен Node ≥ 24.9).
- Порты: api 3000, worker 3001, web dev 4200, web в Docker 8080, MySQL 3306, Redis 6379.

## 5. Журнал (новые записи сверху)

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
