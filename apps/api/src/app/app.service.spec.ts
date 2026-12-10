import {
  DummyDriver,
  Kysely,
  MysqlAdapter,
  MysqlIntrospector,
  MysqlQueryCompiler,
} from 'kysely';
import type { Db } from '@crypto-analyzer/data-access';
import { AppService } from './app.service';

const env = { TRADING_MODE: 'paper' as const };

const dummyDb = () =>
  new Kysely({
    dialect: {
      createAdapter: () => new MysqlAdapter(),
      createDriver: () => new DummyDriver(),
      createIntrospector: (d) => new MysqlIntrospector(d),
      createQueryCompiler: () => new MysqlQueryCompiler(),
    },
  }) as unknown as Db;

describe('AppService', () => {
  it('reports database up when the query succeeds', async () => {
    const health = await new AppService(env, dummyDb()).getHealth();
    expect(health.status).toBe('ok');
    expect(health.tradingMode).toBe('paper');
    expect(health.database).toBe('up');
  });

  it('reports database down (but stays ok) when the query fails', async () => {
    const broken = {
      getExecutor: () => {
        throw new Error('no db');
      },
    } as unknown as Db;
    const health = await new AppService(env, broken).getHealth();
    expect(health.status).toBe('ok');
    expect(health.database).toBe('down');
  });
});
