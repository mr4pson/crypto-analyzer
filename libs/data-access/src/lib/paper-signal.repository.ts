import type { Db } from './database';
import type { Insertable } from 'kysely';
import type { PaperSignalEvaluationsTable } from './schema';

export class PaperSignalRepository {
  constructor(private readonly db: Db) {}

  async hasEvaluated(eventId: string): Promise<boolean> {
    const row = await this.db
      .selectFrom('paper_signal_evaluations')
      .select('event_id')
      .where('event_id', '=', eventId)
      .executeTakeFirst();
    return row !== undefined;
  }

  async save(evaluation: Insertable<PaperSignalEvaluationsTable>): Promise<void> {
    await this.db
      .insertInto('paper_signal_evaluations')
      .values(evaluation)
      // Keep the first result if two consumers process the same event.
      .onDuplicateKeyUpdate({ event_id: evaluation.event_id })
      .execute();
  }

  async listSignals(limit: number) {
    const rows = await this.db
      .selectFrom('paper_signal_evaluations as e')
      .innerJoin('symbols as s', 's.id', 'e.symbol_id')
      .select([
        'e.event_id as eventId',
        's.exchange',
        's.symbol',
        'e.timeframe',
        'e.open_time as openTime',
        'e.evaluated_at as evaluatedAt',
        'e.action',
        'e.stop_distance as stopDistance',
        'e.reason',
      ])
      .where('e.action', 'is not', null)
      .orderBy('e.open_time', 'desc')
      .orderBy('e.event_id', 'desc')
      .limit(limit)
      .execute();
    return rows.map((row) => ({
      ...row,
      openTime: Number(row.openTime),
      evaluatedAt: Number(row.evaluatedAt),
      stopDistance: row.stopDistance === null ? null : Number(row.stopDistance),
    }));
  }
}
