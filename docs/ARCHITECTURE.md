# ARCHITECTURE — crypto-analyzer

Документ для людей и AI-агентов. Описывает ЦЕЛЕВУЮ архитектуру. Что реально реализовано — смотри `docs/WORKLOG.md` (раздел «Текущее состояние»). Если код и документ расходятся, доверяй коду и поправь документ.

## 1. Цель и границы

Платформа для исследования торговых стратегий на крипторынке и (в будущем) автоматической торговли.

- **Горизонт:** минуты/часы (таймфреймы 1m–4h, основное — 5m/15m/1h). Не скальпинг и не HFT: скорость исполнения не критична, решения принимаются на закрытии свечи.
- **Принцип:** сначала доказательство преимущества на истории с честными комиссиями (бэктест) → paper trading → live с минимальным капиталом.
- **Не цели:** прогнозирование «оракулом», торговля с плечом по умолчанию, управление чужими деньгами.
- **Предупреждение:** большинство стратегий не проходят проверку. Негативный результат исследования — нормальный результат.

## 2. Технологии

| Слой            | Выбор                                                                                              |
| --------------- | -------------------------------------------------------------------------------------------------- |
| Монорепозиторий | Nx, Yarn classic (1.22)                                                                            |
| Backend         | NestJS (TypeScript)                                                                                |
| Frontend        | Angular (standalone, Signals, zoneless) + PrimeNG (тема Aura, тёмная тема через класс `.app-dark`) |
| БД              | MySQL 8 (InnoDB)                                                                                   |
| Кэш/очереди     | Redis + BullMQ                                                                                     |
| Биржи           | CCXT (REST/WS), публичные API Binance/Bybit/OKX                                                    |
| Графики         | TradingView Lightweight Charts (свечи), ECharts (эквити, метрики)                                  |
| Тесты           | Vitest (backend, libs, Angular через analog)                                                       |

Версии бери из `package.json` и `yarn nx report`, не из памяти. Nest 12 — только ESM, нужен Node 24+.

## 3. Структура репозитория

```
apps/
  api/        NestJS: REST + WebSocket gateway для UI. Без тяжёлой логики.
  worker/     NestJS (без HTTP или с health): сбор данных, стратегии, исполнение, бэктесты
  web/        Angular: дашборд
libs/
  core/       Чистые типы и утилиты без зависимостей от фреймворков (Candle, Signal, Order, Position, Timeframe, Money)
  indicators/ Чистые функции индикаторов (EMA, SMA, RSI, ATR, ...)
  strategy/   Интерфейс Strategy + реализации + реестр
  exchange/   Абстракция биржи над CCXT (MarketDataPort, ExecutionPort-адаптеры)
  backtest/   Движок бэктеста (без зависимости от NestJS)
  data-access/ Репозитории и схема БД
docs/
  ARCHITECTURE.md  этот файл
  WORKLOG.md       журнал и текущее состояние
.agents/skills/    скиллы для агентов (project-handoff и др.)
```

Импорт между проектами: `@crypto-analyzer/<lib>` (алиасы в `tsconfig.base.json`). Теги проектов: `scope:shared|server|web`, `type:core|logic|infra|app`. Правила зависимостей зашиты в `eslint.config.mjs` (`@nx/enforce-module-boundaries`), проверяются `yarn lint`:

- `core` не зависит ни от чего.
- `indicators`, `strategy`, `backtest` зависят только от `core` (и друг от друга по направлению: `strategy` → `indicators`; `backtest` → `strategy`).
- `exchange`, `data-access` зависят от `core`.
- `apps/*` могут зависеть от любых libs. libs НЕ зависят от apps.
- `strategy` и `backtest` НЕ импортируют NestJS, CCXT, ORM: это чистая логика, она должна одинаково работать в бэктесте, paper и live.

## 4. Диаграмма компонентов

```mermaid
flowchart LR
  EX[Биржи: REST/WS] --> MD[MarketData]
  MD --> DB[(MySQL)]
  MD --> RD[(Redis)]
  RD --> ST[Strategy Runner]
  ST --> RK[Risk Manager]
  RK --> EP{{ExecutionPort}}
  EP --> SIM[Simulated]
  EP --> PAP[Paper]
  EP --> LIV[Live via CCXT]
  LIV --> EX
  DB --> BT[Backtest Engine]
  BT --> ST
  ST --> JR[Journal]
  EP --> JR
  JR --> DB
  API[api: REST+WS] --> DB
  API --> RD
  WEB[Angular web] --> API
  NT[Notifications: Telegram] --- JR
```

## 5. Ключевые абстракции (контракты)

Это сердце «бот-готовности»: стратегия не знает, откуда данные и куда уходят ордера.

```ts
// libs/core
type Timeframe = '1m' | '5m' | '15m' | '1h' | '4h' | '1d';
interface Candle {
  openTime: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
} // UTC ms; closed candles only
type Side = 'buy' | 'sell';
interface Signal {
  symbol: string;
  action: 'open_long' | 'close_long' | 'open_short' | 'close_short';
  reason: string;
  stopLoss?: number;
  takeProfit?: number;
  confidence?: number;
}

// libs/strategy
interface MarketContext {
  symbol: string;
  now: number; // время ТЕКУЩЕЙ свечи, не wall-clock!
  candles(tf: Timeframe, count: number): Candle[]; // только закрытые, без заглядывания в будущее
  position: Position | null;
  equity: number;
}
interface Strategy {
  readonly id: string;
  readonly params: Record<string, unknown>;
  onCandle(ctx: MarketContext): Signal | null;
}

// libs/exchange
interface MarketDataPort {
  history(symbol: string, tf: Timeframe, from: number, to: number): Promise<Candle[]>;
  subscribeCandles(symbol: string, tf: Timeframe, cb: (c: Candle) => void): Unsubscribe;
}
interface ExecutionPort {
  placeOrder(req: OrderRequest): Promise<OrderResult>; // clientOrderId обязателен (идемпотентность)
  cancelOrder(id: string): Promise<void>;
  getPosition(symbol: string): Promise<Position | null>;
  getBalance(): Promise<Balance>;
}
```

Реализации `ExecutionPort`:

- **Simulated** — в бэктесте: заполнение по цене следующей свечи (open) + комиссия + проскальзывание.
- **Paper** — живые цены, виртуальные деньги, те же модели комиссий. Состояние в БД.
- **Live** — CCXT, реальные ордера. По умолчанию ВЫКЛЮЧЕН.

## 6. Поток данных и принятия решений

1. **MarketData** (worker) догружает историю, подписывается на WS, на закрытие свечи пишет её в MySQL (`INSERT ... ON DUPLICATE KEY UPDATE`) и публикует событие `candle.closed` в Redis.
2. **Strategy Runner** на `candle.closed` строит `MarketContext`, вызывает `onCandle`, получает `Signal`.
3. **Risk Manager** превращает сигнал в ордер или отклоняет: размер позиции от риска на сделку, лимиты (см. §8).
4. **ExecutionPort** исполняет (Paper/Live). Результат пишется в **Journal**.
5. **api** читает БД/Redis и отдаёт UI REST + WebSocket (позиции, PnL, свечи, сигналы). Ордера напрямую из UI не отправляются, только управление ботом (старт/стоп/kill switch).
6. **Backtest** (BullMQ job в worker) прогоняет ту же `Strategy` по историческим свечам через Simulated-исполнение и пишет результат в БД.

Сейчас worker ведёт сбор через публичный REST polling по
`MARKET_DATA_SUBSCRIPTIONS`. При старте он читает последние сохранённые свечи
по паре и таймфрейму. Адаптер выдаёт закрытые свечи в порядке времени и
сдвигает курсор после успешной записи. При ошибке чтения или записи следующий
опрос продолжает с неподтверждённой позиции.

Путь подписки сохраняет свечу и снимок события в `candle_closed_outbox`
одной транзакцией MySQL. Worker публикует снимок в Redis Stream
`crypto-analyzer:candle.closed` и отмечает отправку после ответа Redis.
Пока Redis недоступен, события остаются в MySQL. В потоке есть поля
`eventId` и `payload`. Payload содержит биржу, пару, таймфрейм и сохранённую
свечу. При обрыве между записью в Redis и фиксацией отметки возможна
повторная доставка с тем же `eventId`. Исторический backfill пишет только свечи.

При `TRADING_MODE=paper` и `PAPER_SIGNALS_ENABLED=true` worker читает поток
группой `crypto-analyzer-paper-signals`. Для EMA 12/26 он берёт снимок
текущей закрытой свечи из события и до 27 предшествующих свечей того же рынка
и таймфрейма. Для расчёта нужно минимум 27 последовательных свечей вместе
со снимком. Результат сохраняется в `paper_signal_evaluations` с ключом
`eventId`, в том числе при отсутствии пересечения. Worker подтверждает
доставку после записи и забирает зависшие события через `XAUTOCLAIM`.
`GET /api/paper/signals` отдаёт пересечения от новых свечей к старым.

`PAPER_EXECUTION_ENABLED=true` дополнительно включает симуляцию. Worker
читает сохранённые снимки свечей из MySQL outbox в порядке их записи и
сохраняет оценку EMA, если Redis-потребитель её ещё не записал. Для рынка и
таймфрейма сигнал предыдущей обработанной свечи применим, если времена открытия
соседние. При пропуске или запоздалой свече worker не переносит сделку на
другой интервал. Он использует цену открытия следующей свечи после того, как
та закрылась, и хранит время её открытия в исполнении.

Модель ведёт одну виртуальную long-позицию на рынок и таймфрейм. Для пар
`BASE/QUOTE` виртуальный капитал для расчёта риска фиксирован на уровне 1000
единиц каждой котируемой валюты. Размер входа ограничен моделируемым убытком
0,5% капитала при стопе в 2% ниже цены входа. В расчёт входят taker-комиссия
0,1% и проскальзывание 0,05% на входе и выходе. Дополнительно проверяются
стоимость открытых позиций с комиссиями входа (до 60% капитала) и их число
(до трёх) по котируемой валюте, включая другие биржи и таймфреймы.

При открытии свечи на уровне стопа или ниже сначала выполняется стоп по цене
открытия с проскальзыванием. Иначе сигнал выхода применим по цене открытия,
а касание стопа внутри свечи — по уровню стопа с проскальзыванием. Стоп может
сработать на свече входа или на первой доступной свече после пропуска. Для
позиций из предыдущей версии уровень стопа рассчитывается от их сохранённой
цены входа. Убыток при гэпе может превысить расчётный риск.

Проверки лимитов и исполнения по одной валюте сериализуются на строке
`paper_risk_books`. Исполнения, отказы риск-проверок и отметка обработки
свечи записываются одной транзакцией. `GET /api/paper/fills` отдаёт
исполнения, комиссии, уровень стопа, причину исполнения и реализованный
PnL. `GET /api/paper/rejections` показывает причины отказа по сигналу.

Дневной лимит составляет 2% расчётного капитала (20 единиц на котируемую
валюту). Worker суммирует чистый реализованный PnL всех закрытий этой валюты
по дате открытия свечи исполнения в UTC. При достижении или превышении
убытка отмечает блокировку в `paper_daily_loss_halts` той же транзакцией,
что и исполнение. Новые входы получают отказ `daily_loss_limit` до следующих
суток UTC, даже если последующий выход восстановил PnL. Выходы по сигналу
и стопы остаются доступны. При первом расчёте учитываются уже сохранённые
исполнения за эти сутки. Динамический портфель, лимит просадки и kill switch
относятся к следующим этапам.

Решения принимаются на ЗАКРЫТИИ свечи; исполнение — по следующей свече. Это исключает look-ahead bias.

## 7. Модель данных (MySQL 8)

Ориентир, окончательная схема — в миграциях `libs/data-access`.

- `symbols(id, exchange, symbol, base, quote, ...)` UNIQUE(exchange, symbol)
- `candles(symbol_id, timeframe, open_time, open, high, low, close, volume)` — **PK (symbol_id, timeframe, open_time)**, цены `DECIMAL(20,8)`, время UTC (BIGINT мс). Хранить только закрытые свечи.
- `strategies(id, key, name)` / `strategy_configs(id, strategy_id, params_json, created_at)`
- `backtest_runs(id, strategy_config_id, symbol_id, tf, from_ts, to_ts, fee_model_json, status, metrics_json, created_at)`
- `backtest_trades(run_id, ...)` и `equity_points(run_id, ts, equity)`
- `bot_instances(id, mode ENUM('paper','live'), strategy_config_id, symbol_id, status, started_at)`
- `orders(id, client_order_id UNIQUE, bot_id, side, type, qty, price, status, exchange_order_id, ...)`
- `fills`, `positions`, `signals` (все сигналы, в т.ч. отклонённые риск-менеджером, с причиной)
- `journal_events(id, ts, level, type, payload_json)` — аудит

Время везде UTC. Деньги/цены — `DECIMAL` в БД; в вычислениях бэктеста допустим `number`, в исполнении ордеров — округление по правилам биржи (tickSize/stepSize).

## 8. Риск-менеджмент (обязательно для live и paper)

- Риск на сделку: фикс. % капитала (по умолчанию 0,5–1%), размер позиции от расстояния до стопа.
- Обязательный стоп-лосс у каждой позиции.
- Дневной лимит убытка и лимит просадки → автоматическая остановка бота.
- Лимит числа открытых позиций и суммарной экспозиции.
- **Kill switch**: ручной (UI/Telegram) и автоматический (потеря связи, рассинхрон позиций, аномальное проскальзывание).
- Плечо: по умолчанию 1x/отсутствует.
- Сверка позиций и ордеров с биржей при старте и периодически (reconciliation).

## 9. Бэктест: правила честности

- Комиссии биржи (maker/taker) и проскальзывание ОБЯЗАТЕЛЬНЫ в модели; значения конфигурируются.
- Нет look-ahead: на свече `t` доступны только данные ≤ `t` (закрытые). Исполнение по open свечи `t+1`.
- Разделение данных: train / validation / test. Параметры подбирать на train, финально проверять на test ОДИН раз.
- Walk-forward анализ для проверки устойчивости.
- Метрики: total return, CAGR, max drawdown, Sharpe/Sortino, profit factor, expectancy, win rate, число сделок, среднее время в позиции, сравнение с buy&hold.
- Стратегия с малым числом сделок или единственным «удачным» режимом рынка считается недоказанной.
- Результаты бэктеста воспроизводимы: сохраняй параметры, период, модель комиссий, версию стратегии.

`POST /api/backtest` в worker принимает UTC-период `[from, to)`, рынок,
таймфрейм, параметры EMA и модель издержек. После записи запроса в MySQL
маршрут возвращает HTTP 202 с `runId`. Worker переносит незавершённые прогоны
из MySQL в BullMQ, используя UUID прогона как ID задачи. Периодическая сверка
восстанавливает задачи, отсутствующие в Redis. Перед расчётом worker читает
свечи из MySQL и проверяет непрерывность истории. Лимит — 20 000 свечей.

`GET /api/backtest/:runId` читает статус и результат из MySQL. Статусы прогона
— `queued`, `running`, `completed` и `failed`. Завершённый прогон содержит
параметры, сделки и метрики, а неуспешный — причину ошибки. Sharpe рассчитывается
на одну свечу при нулевой безрисковой ставке. Результат сохраняется в текстовом
JSON-снимке `backtest_runs.result` с проверкой `JSON_VALID`, чтобы сохранить
точность чисел. Переходы статуса защищают завершённые прогоны от перезаписи.

С параметром `aggregateFrom: "1m"` worker читает минутные свечи из MySQL
потоком и собирает свечи целевого таймфрейма в полных UTC-интервалах.
Границы запроса должны совпадать с границами целевых свечей. При пропуске
минуты в любом интервале прогон завершается с ошибкой. Выбор источника
входит в сохранённые параметры прогона.

## 10. Frontend (Angular)

- Standalone-компоненты, Signals для состояния, lazy-роуты по фичам.
- Экраны: Dashboard (статус бота, позиции, PnL, equity), Chart (свечи + сделки/сигналы), Backtests (запуск, список, детали, сравнение), Strategies (параметры), Journal, Settings (риск, kill switch).
- Страница `/backtests` читает историю через `GET /api/backtests` приложения api.
  Список отсортирован по времени запуска и UUID в обратном порядке. Параметр
  `before` возвращает записи после указанного UUID в этом порядке, `limit`
  задаёт размер страницы. `GET /api/backtests/:runId` возвращает детали.
  Api читает эти данные из MySQL через общий репозиторий.
- Realtime: WebSocket от `api` (NestJS Gateway). Для нереалтаймовых данных — REST.
- Любое опасное действие (включить live, kill switch off) требует явного подтверждения.

## 11. Безопасность

- Секреты только в `.env` (в `.gitignore`), шаблон — `.env.example`. Никогда не логировать ключи.
- API-ключи биржи: **без права вывода (withdraw)**, по возможности с IP whitelist.
- Live-режим включается только переменной окружения И явным подтверждением в UI; по умолчанию `TRADING_MODE=paper`.
- UI/API не открывать в интернет без аутентификации.
- Подпись и идемпотентность: каждый ордер имеет `clientOrderId`, повторная отправка не создаёт дубль.

## 12. Конфигурация (env) и запуск с Docker / без Docker

```
DATABASE_URL=mysql://user:pass@localhost:3306/crypto_analyzer
REDIS_URL=redis://localhost:6379
EXCHANGE=binance
MARKET_DATA_SUBSCRIPTIONS=BTC/USDT@1m   # optional; blank disables collection
PAPER_SIGNALS_ENABLED=false  # optional; available in paper mode
PAPER_EXECUTION_ENABLED=false # optional; requires PAPER_SIGNALS_ENABLED=true
TRADING_MODE=paper            # paper | live  (live по умолчанию запрещён)
EXCHANGE_API_KEY=             # только для live, без withdraw
EXCHANGE_API_SECRET=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

Приложения используют `DATABASE_URL` и `REDIS_URL` для подключения к сервисам в обоих режимах запуска:

- **С Docker:** `docker-compose.yml` — `yarn infra:up` (только MySQL+Redis) или `yarn docker:up` (всё, профиль `app`; web на :8080, nginx проксирует `/api` на `api`).
- **Без Docker:** локально установленные MySQL 8 и Redis, `.env` из `.env.example`, затем `yarn dev`.
- Порты по умолчанию: api 3000, worker 3001, web dev 4200 (proxy `/api` → 3000).
- Образы: `docker/Dockerfile.node` (ARG APP=api|worker), `docker/Dockerfile.web`.

## 13. Дорожная карта (этапы)

| #   | Этап          | Результат                                                                                       |
| --- | ------------- | ----------------------------------------------------------------------------------------------- |
| 0   | Каркас        | Nx apps/libs, lint/test работают, `.env.example`, MySQL+Redis подключены                        |
| 1   | Данные        | Загрузка истории BTC/USDT (1m/5m/1h), хранение, догрузка пропусков, WS                          |
| 2   | Бэктестер     | Движок с комиссиями, 2–3 простые стратегии (EMA-тренд, возврат к среднему, пробой ATR), метрики |
| 3   | Дашборд       | Графики, список и детали бэктестов                                                              |
| 4   | Paper trading | Бот на живых данных, журнал, Telegram-алерты. Минимум 1–3 месяца наблюдения                     |
| 5   | Live          | Только после положительных out-of-sample и paper результатов, минимальный капитал, kill switch  |
| 6   | Расширения    | Мультисимвольность, фандинг/базис-стратегии, новости/сентимент как фильтр                       |

## 14. Тестирование и качество

- `libs/indicators`, `libs/strategy`, `libs/backtest`: юнит-тесты на детерминированных фикстурах (эталонные значения индикаторов).
- Обязательный тест: стратегия не имеет доступа к будущим свечам.
- Адаптеры бирж — тесты на моках/записанных ответах; интеграция с биржей — только на testnet/sandbox.
- Перед сдачей работы: `yarn nx affected -t lint test build`.

## 15. Соглашения для агентов

- Читай `docs/WORKLOG.md` перед работой, обновляй после (скилл `project-handoff`).
- Менеджер пакетов — Yarn; задачи через `yarn nx ...`; генерация кода — через Nx-генераторы.
- Новые архитектурные решения фиксируй в WORKLOG («Принятые решения»), а если они меняют контракты или структуру — правь и этот документ.
- Не нарушай границы зависимостей из §3.
- Не включай live-торговлю и не добавляй код, отправляющий реальные ордера, без явного запроса пользователя.
- Не коммить секреты.

## 16. Источники данных (справка)

- Публичные REST/WS бирж бесплатны для рыночных данных; ключи нужны только для торговли/баланса.
- История Binance: массовые дампы на data.binance.vision.
- Платные (не нужны на старте): глубокая история стакана/тиков (Tardis, Kaiko), ончейн (Glassnode).
- Региональные ограничения бирж проверяй заранее. Проверено из региона владельца проекта: Binance (451) и Bybit (403) недоступны, OKX/Kraken/Coinbase работают; по умолчанию `EXCHANGE=okx`. Блокировки не обходить.
