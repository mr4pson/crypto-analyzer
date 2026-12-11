import type { Candle } from '@crypto-analyzer/core';
import { randomUUID } from 'node:crypto';
import { BacktestRunRepository } from './backtest-run.repository';
import { CandleRepository } from './candle.repository';
import { createDb } from './database';
import { runMigrations } from './migrations';
import { PaperExecutionRepository } from './paper-execution.repository';
import { refreshPaperPortfolio } from './paper-portfolio';
import { SymbolRepository } from './symbol.repository';
import { TradingRiskProfileRepository } from './trading-risk-profile.repository';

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

it.skipIf(!databaseUrl)('values open paper positions from processed closes and preserves the peak', async () => {
  if (!databaseUrl) throw new Error('MYSQL_INTEGRATION_URL is required');
  const db = createDb(databaseUrl);
  try {
    await runMigrations(db);
    const trx = await db.startTransaction().execute();
    try {
      const token = randomUUID().replaceAll('-', '').slice(0, 12).toUpperCase();
      const eventId = Number.parseInt(token, 16);
      const quote = `P${token}`;
      const exchange = 'integration';
      const symbol = `MARK/${quote}`;
      const symbolId = await new SymbolRepository(trx).ensure(exchange, symbol);
      const fill = { symbol_id: symbolId, timeframe: '1m' as const, price: 100, market_open: 100, quantity: 2, fee: 1 };
      await trx.insertInto('paper_fills').values({ ...fill, candle_event_id: eventId, filled_at: minute, side: 'buy' }).execute();

      const portfolio = () => trx.selectFrom('paper_portfolios').selectAll().where('quote', '=', quote).executeTakeFirstOrThrow();
      async function addMark(index: number, close: number, processed: 0 | 1) {
        await trx.insertInto('candle_closed_outbox').values({
          symbol_id: symbolId, timeframe: '1m', open_time: index * minute,
          paper_processed: processed, payload: JSON.stringify({
            exchange, symbol, timeframe: '1m', candle: { ...candle(index), close },
          }),
        }).execute();
      }

      await refreshPaperPortfolio(trx, quote, 1_000, 'initialize');
      expect(Number((await portfolio()).equity)).toBe(999);
      await addMark(2, 130, 1);
      await addMark(5, 1_000, 0);
      await refreshPaperPortfolio(trx, quote, 1_000, 'mark', { eventId: eventId + 2, candleClosedAt: 3 * minute });
      expect(Number((await portfolio()).equity)).toBe(1_059);
      await addMark(3, 110, 1);
      await addMark(4, 0, 1);
      await refreshPaperPortfolio(trx, quote, 1_000, 'mark', { eventId: eventId + 3, candleClosedAt: 2 * minute });
      expect(Number((await portfolio()).equity)).toBe(1_019);

      await trx.insertInto('paper_fills').values({
        ...fill, candle_event_id: eventId + 1, price: 110, realized_pnl: 18, filled_at: 4 * minute, side: 'sell',
      }).execute();
      await refreshPaperPortfolio(trx, quote, 1_000, 'exit', { eventId: eventId + 4, candleClosedAt: 5 * minute });
      const closed = await portfolio();
      expect(closed.open_positions).toBe(0);
      expect(Number(closed.market_value)).toBe(0);
      expect(Number(closed.equity)).toBe(1_018);
      expect(Number(closed.peak_equity)).toBe(1_059);
      const history = await new PaperExecutionRepository(trx).portfolioHistory(quote, 2);
      expect(history.map(({ observedAt, equity, peakEquity }) => [observedAt, equity, peakEquity]))
        .toEqual([[3 * minute, 1_019, 1_059], [5 * minute, 1_018, 1_059]]);
      expect(history[1].drawdownPct).toBeCloseTo(41 / 1_059 * 100);
      const repository = new PaperExecutionRepository(trx);
      const times = async (range: { from?: number; to?: number }) =>
        (await repository.portfolioHistory(quote, 10, range)).map((point) => point.observedAt);
      // three valuations: two marks observed at minute 3 (the later one arrived for an earlier close) and the exit at minute 5
      expect(await times({})).toEqual([3 * minute, 3 * minute, 5 * minute]);
      expect(await times({ from: 4 * minute })).toEqual([5 * minute]);
      expect(await times({ to: 5 * minute })).toEqual([3 * minute, 3 * minute]);
      expect(await times({ from: 3 * minute, to: 5 * minute + 1 })).toEqual([3 * minute, 3 * minute, 5 * minute]);
      expect(await times({ from: 6 * minute })).toEqual([]);
    } finally {
      await trx.rollback().execute();
    }
  } finally {
    await db.destroy();
  }
});

it.skipIf(!databaseUrl)('persists and audits trading risk profile switches in MySQL', async () => {
  if (!databaseUrl) throw new Error('MYSQL_INTEGRATION_URL is required');
  const db = createDb(databaseUrl);
  try {
    await runMigrations(db);
    const transaction = await db.startTransaction().execute();
    try {
      await transaction.updateTable('trading_risk_profile').set({ profile: 'conservative', changed_at: null })
        .where('id', '=', 1).execute();
      const repo = new TradingRiskProfileRepository(transaction);
      const initial = await repo.status('aggressive');
      expect(initial).toEqual({ profile: 'aggressive', changedAt: null });
      const originalHistory = await repo.history(2);
      expect(await repo.setProfile('aggressive', 'same as env default', 'aggressive')).toEqual(initial);
      expect(await repo.history(2)).toEqual(originalHistory);

      const switched = await repo.setProfile('conservative', 'integration test', 'aggressive');
      expect(switched.profile).toBe('conservative');
      expect(switched.changedAt).not.toBeNull();
      expect(await new TradingRiskProfileRepository(transaction).status('aggressive')).toEqual(switched);
      expect(await repo.setProfile('conservative', 'duplicate', 'aggressive')).toEqual(switched);
      const history = await repo.history(2);
      expect(history[0]).toMatchObject({ ...switched, reason: 'integration test' });
      expect(history.slice(1)).toEqual(originalHistory.slice(0, 1));
    } finally {
      await transaction.rollback().execute();
    }
  } finally {
    await db.destroy();
  }
});
