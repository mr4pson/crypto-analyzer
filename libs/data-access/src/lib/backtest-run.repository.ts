import { randomUUID } from 'node:crypto';
import type { Db } from './database';

export class BacktestRunRepository {
  constructor(private readonly db: Db) {}

  /** Stores the complete result and its parameters in one insert. */
  async save(symbolId: number, result: Record<string, unknown>) {
    const runId = randomUUID();
    const createdAt = Date.now();
    await this.db
      .insertInto('backtest_runs')
      .values({
        id: runId,
        symbol_id: symbolId,
        created_at: createdAt,
        result: JSON.stringify(result),
      })
      .execute();
    return { runId, createdAt };
  }

  async findById(runId: string) {
    const row = await this.db
      .selectFrom('backtest_runs')
      .select(['id', 'created_at', 'result'])
      .where('id', '=', runId)
      .executeTakeFirst();
    if (!row) return undefined;

    return {
      runId: row.id,
      createdAt: Number(row.created_at),
      result: JSON.parse(row.result) as Record<string, unknown>,
    };
  }
}
