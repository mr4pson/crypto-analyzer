import type { RiskProfileId } from '@crypto-analyzer/core';
import type { Db } from './database';
import type { TradingRiskProfileTable } from './schema';

const PROFILE_ID = 1;

export interface TradingRiskProfileStatus {
  profile: RiskProfileId;
  changedAt: number | null;
}

type ProfileRow = Pick<TradingRiskProfileTable, 'profile' | 'changed_at'>;

export function tradingRiskProfileRow(db: Db) {
  return db.selectFrom('trading_risk_profile').select(['profile', 'changed_at']).where('id', '=', PROFILE_ID);
}

export function resolveTradingRiskProfile(row: ProfileRow, fallback: RiskProfileId): RiskProfileId {
  return row.changed_at === null ? fallback : row.profile;
}

function statusView(row: ProfileRow, fallback: RiskProfileId = row.profile): TradingRiskProfileStatus {
  return {
    profile: resolveTradingRiskProfile(row, fallback),
    changedAt: row.changed_at === null ? null : Number(row.changed_at),
  };
}

export class TradingRiskProfileRepository {
  constructor(private readonly db: Db) {}

  async status(fallback: RiskProfileId = 'conservative'): Promise<TradingRiskProfileStatus> {
    const row = await tradingRiskProfileRow(this.db).executeTakeFirstOrThrow();
    return statusView(row, fallback);
  }

  async setProfile(profile: RiskProfileId, reason: string | null, fallback: RiskProfileId = 'conservative'): Promise<TradingRiskProfileStatus> {
    const write = async (transaction: Db) => {
      const current = await tradingRiskProfileRow(transaction).forUpdate().executeTakeFirstOrThrow();
      if (resolveTradingRiskProfile(current, fallback) === profile) return statusView(current, fallback);

      const next = { profile, changed_at: Date.now() };
      await transaction
        .updateTable('trading_risk_profile')
        .set(next)
        .where('id', '=', PROFILE_ID)
        .execute();
      await transaction
        .insertInto('trading_risk_profile_history')
        .values({ ...next, reason })
        .execute();
      return statusView(next);
    };
    return this.db.isTransaction ? write(this.db) : this.db.transaction().execute(write);
  }

  async history(limit: number) {
    const rows = await this.db
      .selectFrom('trading_risk_profile_history')
      .selectAll()
      .orderBy('id', 'desc')
      .limit(limit)
      .execute();
    return rows.map((row) => ({
      id: String(row.id),
      ...statusView(row),
      reason: row.reason,
    }));
  }
}
