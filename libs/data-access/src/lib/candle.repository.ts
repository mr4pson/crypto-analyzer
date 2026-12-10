import {
  timeframeToMs,
  type Candle,
  type Timeframe,
} from '@crypto-analyzer/core';
import { sql } from 'kysely';
import type { Db } from './database';
import type { CandlesTable } from './schema';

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
    const rows = await this.rangeQuery(symbolId, timeframe, from, to).execute();
    return rows.map(toCandle);
  }

  /** The same range as a stream for aggregating large histories. */
  async *streamRange(
    symbolId: number,
    timeframe: Timeframe,
    from: number,
    to: number,
  ): AsyncGenerator<Candle> {
    for await (const row of this.rangeQuery(symbolId, timeframe, from, to).stream()) {
      yield toCandle(row);
    }
  }

  private rangeQuery(
    symbolId: number,
    timeframe: Timeframe,
    from: number,
    to: number,
  ) {
    return this.db
      .selectFrom('candles')
      .selectAll()
      .where('symbol_id', '=', symbolId)
      .where('timeframe', '=', timeframe)
      .where('open_time', '>=', from)
      .where('open_time', '<', to)
      .orderBy('open_time', 'asc');
  }

  /** Missing spans in [from, to), in chronological order. */
  async missingRanges(
    symbolId: number,
    timeframe: Timeframe,
    from: number,
    to: number,
  ): Promise<{ from: number; to: number }[]> {
    if (from >= to) return [];
    const step = timeframeToMs(timeframe);
    // The upper bound lets the same query detect a missing tail or an empty series.
    const { rows } = await sql<{ start_time: number; end_time: number }>`
      WITH candle_times AS (
        SELECT open_time FROM candles
        WHERE symbol_id = ${symbolId} AND timeframe = ${timeframe}
          AND open_time >= ${from} AND open_time < ${to}
        UNION ALL
        SELECT ${to}
      ), ranges AS (
        SELECT
          COALESCE(LAG(open_time) OVER (ORDER BY open_time) + ${step}, ${from}) AS start_time,
          open_time AS end_time
        FROM candle_times
      )
      SELECT start_time, end_time FROM ranges
      WHERE start_time < end_time
        AND (end_time = ${to} OR end_time - start_time >= ${step})
      ORDER BY end_time
    `.execute(this.db);
    return rows.map((row) => ({
      from: Number(row.start_time),
      to: Number(row.end_time),
    }));
  }

  /** openTime of the newest stored candle, or null if none. */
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

function toCandle(row: CandlesTable): Candle {
  return {
    openTime: Number(row.open_time),
    open: Number(row.open),
    high: Number(row.high),
    low: Number(row.low),
    close: Number(row.close),
    volume: Number(row.volume),
  };
}
