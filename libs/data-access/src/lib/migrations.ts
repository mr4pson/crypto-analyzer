import { sql, type Kysely } from 'kysely';
import {
  Migrator,
  type Migration,
  type MigrationProvider,
} from 'kysely/migration';

const migrations: Record<string, Migration> = {
  '001_init': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createTable('symbols')
        .addColumn('id', 'integer', (c) => c.primaryKey().autoIncrement())
        .addColumn('exchange', 'varchar(32)', (c) => c.notNull())
        .addColumn('symbol', 'varchar(32)', (c) => c.notNull())
        .addUniqueConstraint('uq_symbols_exchange_symbol', [
          'exchange',
          'symbol',
        ])
        .execute();

      await db.schema
        .createTable('candles')
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('timeframe', 'varchar(4)', (c) => c.notNull())
        .addColumn('open_time', 'bigint', (c) => c.notNull())
        .addColumn('open', sql`decimal(20,8)`, (c) => c.notNull())
        .addColumn('high', sql`decimal(20,8)`, (c) => c.notNull())
        .addColumn('low', sql`decimal(20,8)`, (c) => c.notNull())
        .addColumn('close', sql`decimal(20,8)`, (c) => c.notNull())
        .addColumn('volume', sql`decimal(28,8)`, (c) => c.notNull())
        .addPrimaryKeyConstraint('pk_candles', [
          'symbol_id',
          'timeframe',
          'open_time',
        ])
        .addForeignKeyConstraint(
          'fk_candles_symbol',
          ['symbol_id'],
          'symbols',
          ['id'],
        )
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('candles').execute();
      await db.schema.dropTable('symbols').execute();
    },
  },
  '002_backtest_runs': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createTable('backtest_runs')
        .addColumn('id', 'char(36)', (c) => c.primaryKey())
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('created_at', 'bigint', (c) => c.notNull())
        .addColumn('result', 'json', (c) => c.notNull())
        .addForeignKeyConstraint(
          'fk_backtest_runs_symbol',
          ['symbol_id'],
          'symbols',
          ['id'],
        )
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('backtest_runs').execute();
    },
  },
  '003_preserve_backtest_result': {
    async up(db: Kysely<unknown>) {
      // Keep the exact application JSON instead of converting numbers to MySQL JSON doubles.
      await sql`
        ALTER TABLE backtest_runs
          MODIFY COLUMN result LONGTEXT NOT NULL,
          ADD CONSTRAINT chk_backtest_run_result CHECK (JSON_VALID(result))
      `.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await sql`
        ALTER TABLE backtest_runs
          DROP CHECK chk_backtest_run_result,
          MODIFY COLUMN result JSON NOT NULL
      `.execute(db);
    },
  },
};

const provider: MigrationProvider = {
  async getMigrations() {
    return migrations;
  },
};

/** Applies all pending migrations. Safe to call on every start. */
export async function runMigrations<T>(db: Kysely<T>): Promise<string[]> {
  const migrator = new Migrator({
    db: db as unknown as Kysely<never>,
    provider,
  });
  const { error, results } = await migrator.migrateToLatest();
  if (error) throw error instanceof Error ? error : new Error(String(error));
  return (results ?? [])
    .filter((r) => r.status === 'Success')
    .map((r) => r.migrationName);
}
