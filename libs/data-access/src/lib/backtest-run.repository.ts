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
