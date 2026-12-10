import type { Candle, Timeframe } from '@crypto-analyzer/core';
import type { Db } from './database';

const CHUNK = 1000;

export class CandleRepository {
  constructor(private readonly db: Db) {}

  /** Idempotent bulk insert: existing (symbol, timeframe, open_time) rows are overwritten. */
  async upsertMany(
    symbolId: number,
    timeframe: Timeframe,
    candles: readonly Candle[],
  ): Promise<number> {
    for (let i = 0; i < candles.length; i += CHUNK) {
      const rows = candles.slice(i, i + CHUNK).map((c) => ({
        symbol_id: symbolId,
        timeframe,
        open_time: c.openTime,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
        volume: c.volume,
      }));
      await this.db
        .insertInto('candles')
        .values(rows)
        .onDuplicateKeyUpdate((eb) => ({
          open: eb.fn('values', [eb.ref('open')]),
          high: eb.fn('values', [eb.ref('high')]),
          low: eb.fn('values', [eb.ref('low')]),
          close: eb.fn('values', [eb.ref('close')]),
          volume: eb.fn('values', [eb.ref('volume')]),
        }))
        .execute();
    }
    return candles.length;
  }

  /** Closed candles with from <= openTime < to, oldest first. */
  async range(
    symbolId: number,
    timeframe: Timeframe,
    from: number,
    to: number,
  ): Promise<Candle[]> {
    const rows = await this.db
      .selectFrom('candles')
      .selectAll()
      .where('symbol_id', '=', symbolId)
      .where('timeframe', '=', timeframe)
      .where('open_time', '>=', from)
      .where('open_time', '<', to)
      .orderBy('open_time', 'asc')
      .execute();
    return rows.map((r) => ({
      openTime: Number(r.open_time),
      open: Number(r.open),
      high: Number(r.high),
      low: Number(r.low),
      close: Number(r.close),
      volume: Number(r.volume),
    }));
  }

  /** openTime of the newest stored candle, or null if none. Used to resume downloads. */
  async latestOpenTime(
    symbolId: number,
    timeframe: Timeframe,
  ): Promise<number | null> {
    const row = await this.db
      .selectFrom('candles')
      .select((eb) => eb.fn.max('open_time').as('t'))
      .where('symbol_id', '=', symbolId)
      .where('timeframe', '=', timeframe)
      .executeTakeFirst();
    return row?.t == null ? null : Number(row.t);
  }
}
