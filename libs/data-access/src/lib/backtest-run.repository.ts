import type { BacktestRunSummary } from '@crypto-analyzer/core';
import { sql } from 'kysely';
import { randomUUID } from 'node:crypto';
import type { Db } from './database';

const activeStatuses = ['queued', 'running'] as const;

export class BacktestRunRepository {
  constructor(private readonly db: Db) {}

  async create(symbolId: number, request: object) {
    const runId = randomUUID();
    const createdAt = Date.now();
    const status = 'queued' as const;
    await this.db
      .insertInto('backtest_runs')
      .values({
        id: runId,
        symbol_id: symbolId,
        created_at: createdAt,
        status,
        request: JSON.stringify(request),
        result: null,
        error: null,
      })
      .execute();
    return { runId, createdAt, status };
  }

  async findById<T = Record<string, unknown>>(runId: string) {
    const row = await this.db
      .selectFrom('backtest_runs')
      .selectAll()
      .where('id', '=', runId)
      .executeTakeFirst();
    if (!row) return undefined;

    return {
      runId: row.id,
      symbolId: row.symbol_id,
      createdAt: Number(row.created_at),
      status: row.status,
      request: row.request === null ? null : (JSON.parse(row.request) as T),
      result:
        row.result === null
          ? null
          : (JSON.parse(row.result) as Record<string, unknown>),
      error: row.error,
    };
  }

  async findView(runId: string) {
    const run = await this.findById(runId);
    if (!run) return undefined;
    const { status, createdAt, result, request, error } = run;
    const snapshot = result ?? { parameters: request };
    return { ...snapshot, runId, createdAt, status, ...(error ? { error } : {}) };
  }

  async list(
    limit: number,
    before?: string,
  ): Promise<BacktestRunSummary[] | undefined> {
    let query = this.db
      .selectFrom('backtest_runs as run')
      .innerJoin('symbols as market', 'market.id', 'run.symbol_id')
      .select([
        'run.id',
        'run.created_at',
        'run.status',
        'market.exchange',
        'market.symbol',
        sql<BacktestRunSummary['timeframe']>`
          coalesce(json_value(run.request, '$.timeframe'),
                   json_value(run.result, '$.parameters.timeframe'))
        `.as('timeframe'),
        sql<string | null>`json_value(run.result, '$.returnPct')`.as('return_pct'),
        sql<string | null>`json_value(run.result, '$.metrics.tradeCount')`.as(
          'trade_count',
        ),
      ])
      .orderBy('run.created_at', 'desc')
      .orderBy('run.id', 'desc')
      .limit(limit);

    if (before) {
      const anchor = await this.db
        .selectFrom('backtest_runs')
        .select('created_at')
        .where('id', '=', before)
        .executeTakeFirst();
      if (!anchor) return undefined;
      query = query.where(({ eb, or, and }) =>
        or([
          eb('run.created_at', '<', anchor.created_at),
          and([
            eb('run.created_at', '=', anchor.created_at),
            eb('run.id', '<', before),
          ]),
        ]),
      );
    }

    const rows = await query.execute();
    return rows.map((row) => ({
      runId: row.id,
      createdAt: Number(row.created_at),
      status: row.status,
      exchange: row.exchange,
      symbol: row.symbol,
      timeframe: row.timeframe,
      returnPct: row.return_pct === null ? null : Number(row.return_pct),
      tradeCount: row.trade_count === null ? null : Number(row.trade_count),
    }));
  }

  async pendingIds(): Promise<string[]> {
    const rows = await this.db
      .selectFrom('backtest_runs')
      .select('id')
      .where('status', 'in', activeStatuses)
      .orderBy('created_at')
      .orderBy('id')
      .execute();
    return rows.map(({ id }) => id);
  }

  async markRunning(runId: string): Promise<void> {
    await this.activeRun(runId).set({ status: 'running' }).execute();
  }

  async complete(runId: string, result: object): Promise<void> {
    await this.activeRun(runId)
      .set({ status: 'completed', result: JSON.stringify(result) })
      .execute();
  }

  async fail(runId: string, error: string): Promise<void> {
    await this.activeRun(runId).set({ status: 'failed', error }).execute();
  }

  private activeRun(runId: string) {
    return this.db
      .updateTable('backtest_runs')
      .where('id', '=', runId)
      .where('status', 'in', activeStatuses);
  }
}
