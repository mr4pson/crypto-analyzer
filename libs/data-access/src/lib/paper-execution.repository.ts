import { getRiskProfileSpec, timeframeToMs, type Candle, type CandleClosedEvent, type RiskProfileId, type RiskProfileSpec, type SignalAction } from '@crypto-analyzer/core';
import { sql, type Selectable, type SqlBool } from 'kysely';
import type { Db } from './database';
import { paperEntryControl } from './paper-entry-control.repository';
import { paperDrawdownPct, paperQuote, refreshPaperPortfolio } from './paper-portfolio';
import type { PaperFillsTable, PaperRejectionReason } from './schema';
import { resolveTradingRiskProfile, tradingRiskProfileRow } from './trading-risk-profile.repository';

type Fill = Omit<Selectable<PaperFillsTable>, 'candle_event_id' | 'signal_event_id' | 'symbol_id' | 'timeframe' | 'filled_at'>;
type OpenPosition = Pick<Fill, 'price' | 'quantity' | 'fee' | 'stop_price'>;
type Exposure = { positions: number; cost: number; availableCash: number };
type EntryRiskRejection = Extract<PaperRejectionReason, 'manual_pause' | 'daily_loss_limit' | 'drawdown_limit'>;
const DAY_MS = timeframeToMs('1d');

function hasReachedDrawdownLimit(maxDrawdownPct: number) {
  return sql<SqlBool>`(peak_equity - equity) * 100 >= peak_equity * cast(${maxDrawdownPct} as decimal(24,16))`;
}

export type PaperFillSimulation = (input: {
  action: SignalAction | null;
  candle: Candle;
  position: OpenPosition | undefined;
  exposure: Exposure | null;
  entryRiskRejection?: EntryRiskRejection;
}) => { fills: Fill[]; rejection?: PaperRejectionReason };

export class PaperExecutionRepository {
  constructor(private readonly db: Db) {}

  async initializePortfolios(initialCapital: number): Promise<void> {
    const markets = await this.db.selectFrom('paper_fills as f')
      .innerJoin('symbols as s', 's.id', 'f.symbol_id')
      .select('s.symbol').distinct().execute();
    const quotes = new Set(markets.map(({ symbol }) => paperQuote(symbol)).filter((quote) => quote !== undefined));
    for (const quote of quotes) {
      await this.db.transaction().setIsolationLevel('read committed').execute(async (transaction) => {
        await this.lockQuote(transaction, quote);
        await refreshPaperPortfolio(transaction, quote, initialCapital, 'initialize');
      });
    }
  }

  async nextEvent(): Promise<{ id: number; event: CandleClosedEvent } | null> {
    const row = await this.db
      .selectFrom('candle_closed_outbox')
      .select(['id', 'payload'])
      .where('paper_processed', '=', 0)
      .orderBy('id')
      .limit(1)
      .executeTakeFirst();
    return row ? { id: row.id, event: JSON.parse(row.payload) as CandleClosedEvent } : null;
  }

  async settle(
    eventId: number,
    { createSimulator, initialCapital, defaultProfile, conservativeDrawdownPct }: {
      createSimulator: (spec: RiskProfileSpec) => PaperFillSimulation;
      initialCapital: number;
      defaultProfile: RiskProfileId;
      conservativeDrawdownPct: number;
    },
  ): Promise<void> {
    await this.db.transaction().setIsolationLevel('read committed').execute(async (transaction) => {
      const candle = await transaction
        .selectFrom('candle_closed_outbox')
        .select(['symbol_id', 'timeframe', 'open_time', 'paper_processed', 'payload'])
        .where('id', '=', eventId)
        .forUpdate()
        .executeTakeFirstOrThrow();
      if (candle.paper_processed) return;

      const { symbol } = await transaction.selectFrom('symbols').select('symbol')
        .where('id', '=', candle.symbol_id).forUpdate().executeTakeFirstOrThrow();

      const previous = await transaction
        .selectFrom('candle_closed_outbox')
        .select(['id', 'open_time'])
        .where('symbol_id', '=', candle.symbol_id)
        .where('timeframe', '=', candle.timeframe)
        .where('paper_processed', '=', 1)
        .orderBy('open_time', 'desc')
        .limit(1)
        .executeTakeFirst();

      const filledAt = Number(candle.open_time);
      let portfolioUpdate: { quote: string; realizedPnlChanged: boolean } | undefined;
      if (!previous || filledAt > Number(previous.open_time)) {
        const signalId = previous && Number(previous.open_time) === filledAt - timeframeToMs(candle.timeframe)
          ? String(previous.id)
          : null;
        const signal = signalId === null ? null : await transaction
          .selectFrom('paper_signal_evaluations').select('action')
          .where('event_id', '=', signalId).executeTakeFirstOrThrow();
        const action = signal?.action ?? null;

        // A successful profile switch takes effect before the next settlement can read the profile.
        const profile = await tradingRiskProfileRow(transaction).forShare().executeTakeFirstOrThrow();
        const spec = getRiskProfileSpec(resolveTradingRiskProfile(profile, defaultProfile), conservativeDrawdownPct);
        const dailyLossLimit = initialCapital * spec.dailyLossFraction;

        const latest = await transaction.selectFrom('paper_fills')
          .select(['side', 'price', 'quantity', 'fee', 'stop_price'])
          .where('symbol_id', '=', candle.symbol_id)
          .where('timeframe', '=', candle.timeframe)
          .orderBy('filled_at', 'desc').orderBy('side', 'desc')
          .limit(1).executeTakeFirst();
        const position = latest?.side === 'buy' ? latest : undefined;
        const quote = paperQuote(symbol);
        const dayStart = Math.floor(filledAt / DAY_MS) * DAY_MS;
        let exposure: Exposure | null = null;
        let entryRiskRejection: EntryRiskRejection | undefined;
        const entering = !position && action === 'open_long';
        if (entering) {
          // Hold the pause state fixed until the entry decision commits.
          const control = await paperEntryControl(transaction).forShare().executeTakeFirstOrThrow();
          if (control.paused === 1) entryRiskRejection = 'manual_pause';
        }
        if (quote && (position || (entering && !entryRiskRejection))) {
          await this.lockQuote(transaction, quote);
          if (!position) {
            if (await this.checkDailyLoss(transaction, quote, dayStart, dailyLossLimit, eventId)) {
              entryRiskRejection = 'daily_loss_limit';
            } else {
              const portfolio = await transaction.selectFrom('paper_portfolios')
                .select(['initial_capital', 'realized_pnl', 'open_positions', 'open_cost'])
                .select(hasReachedDrawdownLimit(spec.maxDrawdownPct).as('drawdown_limit_reached'))
                .where('quote', '=', quote).executeTakeFirst();
              if (Number(portfolio?.drawdown_limit_reached) === 1) {
                entryRiskRejection = 'drawdown_limit';
              } else {
                const cost = Number(portfolio?.open_cost ?? 0);
                exposure = {
                  positions: portfolio?.open_positions ?? 0,
                  cost,
                  availableCash: Number(portfolio?.initial_capital ?? initialCapital) + Number(portfolio?.realized_pnl ?? 0) - cost,
                };
              }
            }
          }
        }

        const { candle: snapshot } = JSON.parse(candle.payload) as CandleClosedEvent;
        const { fills, rejection } = createSimulator(spec)({ action, candle: snapshot, position, exposure, entryRiskRejection });
        const market = { candle_event_id: eventId, symbol_id: candle.symbol_id, timeframe: candle.timeframe };
        const realizedPnlChanged = fills.some((fill) => fill.realized_pnl !== null);
        if (fills.length) {
          // Check existing realized loss before an exit can recover it after an upgrade.
          const alreadyHalted = quote && position && realizedPnlChanged &&
            await this.checkDailyLoss(transaction, quote, dayStart, dailyLossLimit, eventId);
          await transaction.insertInto('paper_fills').values(fills.map((fill) => ({
            ...fill,
            ...market,
            signal_event_id: fill.execution_reason === 'signal' ? signalId : null,
            filled_at: filledAt,
          }))).execute();
          if (quote && realizedPnlChanged && !alreadyHalted) {
            await this.checkDailyLoss(transaction, quote, dayStart, dailyLossLimit, eventId);
          }
        }
        if (rejection && signalId && action) {
          await transaction.insertInto('paper_rejections').values({
            ...market, signal_event_id: signalId, open_time: filledAt, action, reason: rejection,
          }).execute();
        }
        if (quote && (position || fills.length)) portfolioUpdate = { quote, realizedPnlChanged };
      }

      await transaction.updateTable('candle_closed_outbox')
        .set({ paper_processed: 1 }).where('id', '=', eventId).execute();
      if (portfolioUpdate) {
        const { quote, realizedPnlChanged } = portfolioUpdate;
        await refreshPaperPortfolio(transaction, quote, initialCapital, realizedPnlChanged ? 'exit' : 'mark', {
          eventId, candleClosedAt: filledAt + timeframeToMs(candle.timeframe),
        });
      }
    });
  }

  private async lockQuote(db: Db, quote: string): Promise<void> {
    // Serialize exposure, daily risk, and portfolio valuation across the quote currency.
    await db.insertInto('paper_risk_books').values({ quote }).onDuplicateKeyUpdate({ quote }).execute();
  }

  private async checkDailyLoss(
    db: Db, quote: string, dayStart: number, lossLimit: number, eventId: number,
  ): Promise<boolean> {
    const halt = await db.selectFrom('paper_daily_loss_halts').select('quote')
      .where('quote', '=', quote).where('day_start', '=', dayStart).executeTakeFirst();
    if (halt) return true;

    const loss = await db.selectFrom('paper_fills as f')
      .innerJoin('symbols as s', 's.id', 'f.symbol_id')
      .select((eb) => eb.fn.sum<string>('f.realized_pnl').as('realized_pnl'))
      .where('f.filled_at', '>=', dayStart).where('f.filled_at', '<', dayStart + DAY_MS)
      .where('f.realized_pnl', 'is not', null)
      .where((eb) => eb(eb.fn<string>('upper', ['s.symbol']), 'like', `%/${quote}`))
      .having((eb) => eb(eb.fn.sum<string>('f.realized_pnl'), '<=', sql<string>`cast(${-lossLimit} as decimal(38,12))`))
      .executeTakeFirst();
    if (!loss) return false;

    await db.insertInto('paper_daily_loss_halts').values({
      quote, day_start: dayStart, candle_event_id: eventId, realized_pnl: loss.realized_pnl,
    }).execute();
    return true;
  }

  async listPortfolios(limit: number, maxDrawdownPct: number) {
    const rows = await this.db.selectFrom('paper_portfolios').selectAll()
      .select(hasReachedDrawdownLimit(maxDrawdownPct).as('drawdown_limit_reached'))
      .orderBy('quote').limit(limit).execute();
    return rows.map((row) => {
      const initialCapital = Number(row.initial_capital);
      const realizedPnl = Number(row.realized_pnl);
      const marketValue = Number(row.market_value);
      const openCost = Number(row.open_cost);
      const equity = Number(row.equity);
      const peakEquity = Number(row.peak_equity);
      return {
        quote: row.quote, initialCapital, realizedPnl, marketValue, equity, peakEquity,
        cash: initialCapital + realizedPnl - openCost,
        unrealizedPnl: marketValue - openCost,
        drawdownPct: paperDrawdownPct(equity, peakEquity),
        maxDrawdownPct, drawdownLimitReached: Number(row.drawdown_limit_reached) === 1,
        openPositions: row.open_positions,
        updatedAt: Number(row.updated_at),
      };
    });
  }

  /** Newest `limit` valuations inside [from, to) (UTC ms, both optional), returned oldest first. */
  async portfolioHistory(quote: string, limit: number, range: { from?: number; to?: number } = {}) {
    let query = this.db.selectFrom('paper_portfolio_history')
      .select(['candle_event_id', 'observed_at', 'equity', 'peak_equity'])
      .where('quote', '=', quote);
    if (range.from !== undefined) query = query.where('observed_at', '>=', range.from);
    if (range.to !== undefined) query = query.where('observed_at', '<', range.to);
    const rows = await query.orderBy('id', 'desc').limit(limit).execute();
    return rows.reverse().map((row) => {
      const equity = Number(row.equity);
      const peakEquity = Number(row.peak_equity);
      return {
        eventId: String(row.candle_event_id), observedAt: Number(row.observed_at), equity, peakEquity,
        drawdownPct: paperDrawdownPct(equity, peakEquity),
      };
    });
  }

  async listFills(limit: number) {
    const rows = await this.db
      .selectFrom('paper_fills as f')
      .innerJoin('symbols as s', 's.id', 'f.symbol_id')
      .select([
        'f.candle_event_id as eventId', 'f.signal_event_id as signalEventId',
        's.exchange', 's.symbol', 'f.timeframe', 'f.filled_at as filledAt',
        'f.side', 'f.market_open as marketOpen', 'f.price', 'f.quantity', 'f.fee',
        'f.realized_pnl as realizedPnl', 'f.stop_price as stopPrice', 'f.execution_reason as executionReason',
      ])
      .orderBy('f.filled_at', 'desc')
      .orderBy('f.candle_event_id', 'desc')
      .orderBy('f.side', 'desc')
      .limit(limit)
      .execute();
    return rows.map((row) => ({
      ...row,
      eventId: String(row.eventId),
      filledAt: Number(row.filledAt),
      marketOpen: Number(row.marketOpen),
      price: Number(row.price),
      quantity: Number(row.quantity),
      fee: Number(row.fee),
      realizedPnl: row.realizedPnl === null ? null : Number(row.realizedPnl),
      stopPrice: row.stopPrice === null ? null : Number(row.stopPrice),
    }));
  }

  async listRejections(limit: number) {
    const rows = await this.db.selectFrom('paper_rejections as r')
      .innerJoin('symbols as s', 's.id', 'r.symbol_id')
      .select([
        'r.candle_event_id as eventId', 'r.signal_event_id as signalEventId',
        's.exchange', 's.symbol', 'r.timeframe', 'r.open_time as openTime', 'r.action', 'r.reason',
      ])
      .orderBy('r.open_time', 'desc').orderBy('r.candle_event_id', 'desc')
      .limit(limit).execute();
    return rows.map((row) => ({ ...row, eventId: String(row.eventId), openTime: Number(row.openTime) }));
  }
}
