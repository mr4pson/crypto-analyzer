import type { Candle } from '@crypto-analyzer/core';
import { randomUUID } from 'node:crypto';
import { BacktestRunRepository } from './backtest-run.repository';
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
  'stores candles and round-trips backtest results in MySQL',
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
        const streamed: Candle[] = [];
        for await (const row of candles.streamRange(id, '1m', 2 * minute, 5 * minute)) {
          streamed.push(row);
        }
        expect(streamed).toEqual([candle(2), updated]);
        expect(await candles.latestOpenTime(id, '1m')).toBe(5 * minute);
        expect(await candles.missingRanges(id, '1m', 0, 7 * minute)).toEqual([
          { from: 0, to: 2 * minute },
          { from: 4 * minute, to: 5 * minute },
          { from: 6 * minute, to: 7 * minute },
        ]);
        expect(
          await candles.missingRanges(id, '1m', minute + 1, 3 * minute + 1),
        ).toEqual([]);

        const runs = new BacktestRunRepository(transaction);
        const result = {
          parameters: { symbol, exchange, timeframe: '1m', from: 0, to: 60_000 },
          trades: [{ entryPrice: 47535.956099999996, pnl: -0.123456789 }],
          metrics: {
            tradeCount: 1,
            winRatePct: 15.384615384615385,
            sharpePerBar: null,
          },
        };
        const saved = await runs.create(id, result.parameters);
        expect(await runs.pendingIds()).toContain(saved.runId);
        await runs.markRunning(saved.runId);
        expect(await runs.findById(saved.runId)).toMatchObject({ status: 'running' });
        await runs.complete(saved.runId, result);
        await runs.fail(saved.runId, 'A retry cannot overwrite a completed run');
        expect(await runs.findById(saved.runId)).toEqual({
          ...saved,
          symbolId: id,
          status: 'completed',
          request: result.parameters,
          result,
          error: null,
        });
        expect(await runs.pendingIds()).not.toContain(saved.runId);
        expect(await runs.findById(randomUUID())).toBeUndefined();

        const legacyId = randomUUID();
        const tiedTime = Number.MAX_SAFE_INTEGER;
        await transaction
          .updateTable('backtest_runs')
          .set({ created_at: tiedTime })
          .where('id', '=', saved.runId)
          .execute();
        await transaction
          .insertInto('backtest_runs')
          .values({
            id: legacyId,
            created_at: tiedTime,
            symbol_id: id,
            status: 'completed',
            request: null,
            result: JSON.stringify(result),
            error: null,
          })
          .execute();
        const [first, second] = [saved.runId, legacyId].sort().reverse();
        expect(await runs.list(1)).toEqual([
          {
            runId: first,
            createdAt: tiedTime,
            status: 'completed',
            exchange,
            symbol,
            timeframe: '1m',
            returnPct: null,
            tradeCount: 1,
          },
        ]);
        expect((await runs.list(1, first))?.[0]?.runId).toBe(second);
        expect(await runs.findView(legacyId)).toMatchObject(result);
        expect(await runs.list(1, randomUUID())).toBeUndefined();
      } finally {
        await transaction.rollback().execute();
      }
    } finally {
      await db.destroy();
    }
  },
);
