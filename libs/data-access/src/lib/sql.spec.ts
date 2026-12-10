import {
  DummyDriver,
  Kysely,
  MysqlAdapter,
  MysqlIntrospector,
  MysqlQueryCompiler,
} from 'kysely';
import { CandleRepository } from './candle.repository';
import type { Database } from './schema';

/** Kysely with a dummy driver that records compiled SQL instead of executing it. */
function recordingDb() {
  const queries: { sql: string; parameters: readonly unknown[] }[] = [];
  const db = new Kysely<Database>({
    dialect: {
      createAdapter: () => new MysqlAdapter(),
      createDriver: () => new DummyDriver(),
      createIntrospector: (d) => new MysqlIntrospector(d),
      createQueryCompiler: () => new MysqlQueryCompiler(),
    },
    log: (e) => {
      if (e.level === 'query')
        queries.push({ sql: e.query.sql, parameters: e.query.parameters });
    },
  });
  return { db, queries };
}

describe('CandleRepository SQL', () => {
  it('upserts with ON DUPLICATE KEY UPDATE', async () => {
    const { db, queries } = recordingDb();
    await new CandleRepository(db).upsertMany(1, '1m', [
      { openTime: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
    ]);
    expect(queries[0].sql).toMatch(/insert into `candles`/i);
    expect(queries[0].sql).toMatch(/on duplicate key update/i);
    expect(queries[0].parameters).toContain(1000);
  });

  it('splits large batches into chunks of 1000', async () => {
    const { db, queries } = recordingDb();
    const candles = Array.from({ length: 2500 }, (_, i) => ({
      openTime: i,
      open: 1,
      high: 1,
      low: 1,
      close: 1,
      volume: 1,
    }));
    await new CandleRepository(db).upsertMany(1, '1m', candles);
    expect(queries).toHaveLength(3);
  });

  it('range query is half-open and ordered', async () => {
    const { db, queries } = recordingDb();
    await new CandleRepository(db).range(1, '1m', 0, 100);
    expect(queries[0].sql).toMatch(/`open_time` >= \? and `open_time` < \?/);
    expect(queries[0].sql).toMatch(/order by `open_time` asc/);
  });
});
