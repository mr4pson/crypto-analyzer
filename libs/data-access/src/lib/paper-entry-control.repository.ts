import type { Db } from './database';
import type { PaperEntryControlTable } from './schema';

const CONTROL_ID = 1;

export function paperEntryControl(db: Db) {
  return db.selectFrom('paper_entry_control').select(['paused', 'changed_at']).where('id', '=', CONTROL_ID);
}

function statusView(row: Pick<PaperEntryControlTable, 'paused' | 'changed_at'>) {
  return { paused: row.paused === 1, changedAt: row.changed_at === null ? null : Number(row.changed_at) };
}

export class PaperEntryControlRepository {
  constructor(private readonly db: Db) {}

  async status() {
    return statusView(await paperEntryControl(this.db).executeTakeFirstOrThrow());
  }

  async setPaused(paused: boolean, reason: string | null) {
    return this.db.transaction().execute(async (transaction) => {
      const current = await paperEntryControl(transaction).forUpdate().executeTakeFirstOrThrow();
      const next = { paused: paused ? 1 : 0, changed_at: Date.now() } as const;
      if (current.paused === next.paused) return statusView(current);

      await transaction.updateTable('paper_entry_control').set(next).where('id', '=', CONTROL_ID).execute();
      await transaction.insertInto('paper_entry_control_history').values({ ...next, reason }).execute();
      return statusView(next);
    });
  }

  async history(limit: number) {
    const rows = await this.db.selectFrom('paper_entry_control_history').selectAll()
      .orderBy('id', 'desc').limit(limit).execute();
    return rows.map((row) => ({ id: String(row.id), ...statusView(row), reason: row.reason }));
  }
}
