import type { CandleClosedEvent } from '@crypto-analyzer/core';
import { CandleRepository } from './candle.repository';
import type { Db } from './database';

export class CandleClosedOutboxRepository {
  constructor(private readonly db: Db) {}

  async save(symbolId: number, event: CandleClosedEvent): Promise<void> {
    const { candle, timeframe } = event;
    await this.db.transaction().execute(async (transaction) => {
      const candles = new CandleRepository(transaction);
      await candles.upsertMany(symbolId, timeframe, [candle]);
      const [stored] = await candles.range(
        symbolId,
        timeframe,
        candle.openTime,
        candle.openTime + 1,
      );
      if (!stored) throw new Error('Stored candle was not found');

      await transaction
        .insertInto('candle_closed_outbox')
        .values({
          symbol_id: symbolId,
          timeframe,
          open_time: candle.openTime,
          payload: JSON.stringify({ ...event, candle: stored }),
          delivered_at: null,
        })
        .onDuplicateKeyUpdate({ open_time: candle.openTime })
        .execute();
    });
  }

  /** A failed send rolls back the delivery marker. The next attempt keeps the same ID. */
  async deliverNext(
    publish: (eventId: string, payload: string) => Promise<void>,
  ): Promise<boolean> {
    return this.db.transaction().execute(async (transaction) => {
      const entry = await transaction
        .selectFrom('candle_closed_outbox')
        .select(['id', 'payload'])
        .where('delivered_at', 'is', null)
        .orderBy('id')
        .limit(1)
        .forUpdate()
        .executeTakeFirst();
      if (!entry) return false;

      await publish(String(entry.id), entry.payload);
      await transaction
        .updateTable('candle_closed_outbox')
        .set({ delivered_at: Date.now() })
        .where('id', '=', entry.id)
        .execute();
      return true;
    });
  }
}
