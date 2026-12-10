import { timeframeToMs, type CandleClosedEvent, type SignalAction } from '@crypto-analyzer/core';
import type { Db } from './database';
import type { PaperFillsTable } from './schema';

type Fill = Pick<PaperFillsTable, 'side' | 'market_open' | 'price' | 'quantity' | 'fee' | 'realized_pnl'>;
type LastFill = Pick<Fill, 'side' | 'price' | 'quantity' | 'fee'>;
export type PaperFillSimulation = (
  action: SignalAction,
  marketOpen: number,
  lastFill: LastFill | undefined,
) => Fill | null;

export class PaperExecutionRepository {
  constructor(private readonly db: Db) {}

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

  async settle(eventId: number, simulate: PaperFillSimulation): Promise<void> {
    await this.db.transaction().setIsolationLevel('read committed').execute(async (transaction) => {
      const candle = await transaction
        .selectFrom('candle_closed_outbox')
        .select(['symbol_id', 'timeframe', 'open_time', 'paper_processed', 'payload'])
        .where('id', '=', eventId)
        .forUpdate()
        .executeTakeFirstOrThrow();
      if (candle.paper_processed) return;

      // Serialize changes to a market's simulated position across workers.
      await transaction.selectFrom('symbols').select('id')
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
      if (previous && Number(previous.open_time) === filledAt - timeframeToMs(candle.timeframe)) {
        const signal = await transaction
          .selectFrom('paper_signal_evaluations')
          .select('action')
          .where('event_id', '=', String(previous.id))
          .executeTakeFirstOrThrow();
        if (signal.action) {
          const lastFill = await transaction
            .selectFrom('paper_fills')
            .select(['side', 'price', 'quantity', 'fee'])
            .where('symbol_id', '=', candle.symbol_id)
            .where('timeframe', '=', candle.timeframe)
            .orderBy('filled_at', 'desc')
            .limit(1)
            .executeTakeFirst();
          const { candle: snapshot } = JSON.parse(candle.payload) as CandleClosedEvent;
          const fill = simulate(signal.action, snapshot.open, lastFill);
          if (fill) {
            await transaction.insertInto('paper_fills').values({
              ...fill,
              candle_event_id: eventId,
              signal_event_id: String(previous.id),
              symbol_id: candle.symbol_id,
              timeframe: candle.timeframe,
              filled_at: filledAt,
            }).execute();
          }
        }
      }

      await transaction.updateTable('candle_closed_outbox')
        .set({ paper_processed: 1 }).where('id', '=', eventId).execute();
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
        'f.realized_pnl as realizedPnl',
      ])
      .orderBy('f.filled_at', 'desc')
      .orderBy('f.candle_event_id', 'desc')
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
    }));
  }
}
