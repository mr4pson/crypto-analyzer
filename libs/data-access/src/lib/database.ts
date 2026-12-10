import { Kysely, MysqlDialect, sql } from 'kysely';
import { createPool } from 'mysql2';
import type { Database } from './schema';

export type Db = Kysely<Database>;

/** Creates a Kysely instance with a lazy connection pool (no I/O until first query). */
export function createDb(databaseUrl: string, connectionLimit = 10): Db {
  return new Kysely<Database>({
    dialect: new MysqlDialect({
      pool: createPool({
        uri: databaseUrl,
        connectionLimit,
        timezone: 'Z',
        decimalNumbers: false,
      }),
    }),
  });
}

/** Resolves if the database answers, rejects otherwise. */
export async function pingDb(db: Db): Promise<void> {
  await sql`select 1`.execute(db);
}
