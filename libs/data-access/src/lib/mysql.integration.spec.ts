import type { Candle } from '@crypto-analyzer/core';
import { randomUUID } from 'node:crypto';
import { CandleRepository } from './candle.repository';
import { createDb } from './database';
import { runMigrations } from './migrations';
import { SymbolRepository } from './symbol.repository';

const databaseUrl = process.env['MYSQL_INTEGRATION_URL'];
const minute = 60_000;

function candle(minuteIndex: number): Candle {
  return {
    openTime: minuteIndex * minute,
    open: 10.25,
    high: 11.5,
    low: 10.1,
    close: 11.25,
    volume: 1.2345,
  };
}

it.skipIf(!databaseUrl)(
  'stores, updates, and finds missing candles in MySQL',
  async () => {
    if (!databaseUrl) throw new Error('MYSQL_INTEGRATION_URL is required');
    const db = createDb(databaseUrl);
    try {
      await runMigrations(db);
      const transaction = await db.startTransaction().execute();
      try {
        const symbols = new SymbolRepository(transaction);
        const candles = new CandleRepository(transaction);
        const exchange = 'integration';
        const symbol = randomUUID().slice(0, 32);
        const id = await symbols.ensure(exchange, symbol);
        expect(await symbols.ensure(exchange, symbol)).toBe(id);
        expect(await candles.missingRanges(id, '1m', 0, 7 * minute)).toEqual([
          { from: 0, to: 7 * minute },
        ]);

        const updated = { ...candle(3), close: 11.375 };
        await candles.upsertMany(id, '1m', [candle(5), candle(3), candle(2)]);
        await candles.upsertMany(id, '1m', [updated]);
        await candles.upsertMany(id, '5m', [candle(0)]);

        expect(await candles.range(id, '1m', 2 * minute, 5 * minute)).toEqual([
          candle(2),
          updated,
        ]);
        expect(await candles.latestOpenTime(id, '1m')).toBe(5 * minute);
        expect(await candles.missingRanges(id, '1m', 0, 7 * minute)).toEqual([
          { from: 0, to: 2 * minute },
          { from: 4 * minute, to: 5 * minute },
          { from: 6 * minute, to: 7 * minute },
        ]);
        expect(
          await candles.missingRanges(id, '1m', minute + 1, 3 * minute + 1),
        ).toEqual([]);
      } finally {
        await transaction.rollback().execute();
      }
    } finally {
      await db.destroy();
    }
  },
);
