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
  '004_queue_backtest_runs': {
    async up(db: Kysely<unknown>) {
      await sql`
        ALTER TABLE backtest_runs
          MODIFY COLUMN result LONGTEXT NULL,
          ADD COLUMN status VARCHAR(10) NOT NULL DEFAULT 'completed',
          ADD COLUMN request LONGTEXT NULL,
          ADD COLUMN error VARCHAR(255) NULL,
          ADD INDEX ix_backtest_runs_status (status, created_at, id),
          ADD CONSTRAINT chk_backtest_run_request CHECK (JSON_VALID(request))
      `.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await sql`
        ALTER TABLE backtest_runs
          MODIFY COLUMN result LONGTEXT NOT NULL,
          DROP CHECK chk_backtest_run_request,
          DROP INDEX ix_backtest_runs_status,
          DROP COLUMN error,
          DROP COLUMN request,
          DROP COLUMN status
      `.execute(db);
    },
  },
  '005_backtest_history_index': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createIndex('ix_backtest_runs_history')
        .on('backtest_runs')
        .columns(['created_at', 'id'])
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema
        .dropIndex('ix_backtest_runs_history')
        .on('backtest_runs')
        .execute();
    },
  },
  '006_candle_closed_outbox': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createTable('candle_closed_outbox')
        .addColumn('id', 'bigint', (c) => c.primaryKey().autoIncrement())
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('timeframe', 'varchar(4)', (c) => c.notNull())
        .addColumn('open_time', 'bigint', (c) => c.notNull())
        .addColumn('payload', 'text', (c) => c.notNull())
        .addColumn('delivered_at', 'bigint')
        .addUniqueConstraint('uq_candle_closed_outbox_candle', [
          'symbol_id',
          'timeframe',
          'open_time',
        ])
        .addCheckConstraint('chk_candle_closed_payload', sql`JSON_VALID(payload)`)
        .addIndex('ix_candle_closed_outbox_pending', ['delivered_at', 'id'])
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('candle_closed_outbox').execute();
    },
  },
  '007_paper_signal_evaluations': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createTable('paper_signal_evaluations')
        .addColumn('event_id', 'varchar(20)', (c) => c.primaryKey())
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('timeframe', 'varchar(4)', (c) => c.notNull())
        .addColumn('open_time', 'bigint', (c) => c.notNull())
        .addColumn('evaluated_at', 'bigint', (c) => c.notNull())
        .addColumn('action', 'varchar(12)')
        .addColumn('reason', 'varchar(255)')
        .addForeignKeyConstraint('fk_paper_signal_symbol', ['symbol_id'], 'symbols', ['id'])
        .addIndex('ix_paper_signal_open_time', ['open_time', 'event_id'])
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('paper_signal_evaluations').execute();
    },
  },
  '008_paper_fills': {
    async up(db: Kysely<unknown>) {
      await db.schema
        .createTable('paper_fills')
        .ifNotExists()
        .addColumn('candle_event_id', 'bigint', (c) => c.primaryKey())
        .addColumn('signal_event_id', 'varchar(20)', (c) => c.notNull().unique())
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('timeframe', 'varchar(4)', (c) => c.notNull())
        .addColumn('filled_at', 'bigint', (c) => c.notNull())
        .addColumn('side', 'varchar(4)', (c) => c.notNull())
        .addColumn('market_open', sql`decimal(38,12)`, (c) => c.notNull())
        .addColumn('price', sql`decimal(38,12)`, (c) => c.notNull())
        .addColumn('quantity', sql`decimal(38,12)`, (c) => c.notNull())
        .addColumn('fee', sql`decimal(38,12)`, (c) => c.notNull())
        .addColumn('realized_pnl', sql`decimal(38,12)`)
        .addForeignKeyConstraint('fk_paper_fill_symbol', ['symbol_id'], 'symbols', ['id'])
        .addIndex('ix_paper_fills_market_time', ['symbol_id', 'timeframe', 'filled_at'])
        .addIndex('ix_paper_fills_time', ['filled_at', 'candle_event_id'])
        .execute();
      const tables = await db.introspection.getTables();
      const outbox = tables.find((table) => table.name === 'candle_closed_outbox');
      if (outbox?.columns.some((column) => column.name === 'paper_processed')) return;
      await sql`
        ALTER TABLE candle_closed_outbox
          ADD COLUMN paper_processed TINYINT NOT NULL DEFAULT 0,
          ADD INDEX ix_outbox_paper_pending (paper_processed, id),
          ADD INDEX ix_outbox_paper_market (symbol_id, timeframe, paper_processed, open_time)
      `.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await sql`
        ALTER TABLE candle_closed_outbox
          DROP INDEX ix_outbox_paper_pending,
          DROP INDEX ix_outbox_paper_market,
          DROP COLUMN paper_processed
      `.execute(db);
      await db.schema.dropTable('paper_fills').execute();
    },
  },
  '009_paper_risk': {
    async up(db: Kysely<unknown>) {
      await db.schema.createTable('paper_risk_books').ifNotExists()
        .addColumn('quote', 'varchar(32)', (c) => c.primaryKey())
        .execute();
      await db.schema.createTable('paper_rejections').ifNotExists()
        .addColumn('candle_event_id', 'bigint', (c) => c.primaryKey())
        .addColumn('signal_event_id', 'varchar(20)', (c) => c.notNull().unique())
        .addColumn('symbol_id', 'integer', (c) => c.notNull())
        .addColumn('timeframe', 'varchar(4)', (c) => c.notNull())
        .addColumn('open_time', 'bigint', (c) => c.notNull())
        .addColumn('action', 'varchar(12)', (c) => c.notNull())
        .addColumn('reason', 'varchar(32)', (c) => c.notNull())
        .addForeignKeyConstraint('fk_paper_rejection_symbol', ['symbol_id'], 'symbols', ['id'])
        .addIndex('ix_paper_rejections_time', ['open_time', 'candle_event_id'])
        .execute();

      const fills = (await db.introspection.getTables()).find((table) => table.name === 'paper_fills');
      if (fills?.columns.some((column) => column.name === 'stop_price')) return;
      await sql`
        ALTER TABLE paper_fills
          MODIFY COLUMN signal_event_id VARCHAR(20) NULL,
          ADD COLUMN stop_price DECIMAL(38,12) NULL,
          ADD COLUMN execution_reason VARCHAR(10) NOT NULL DEFAULT 'signal',
          DROP PRIMARY KEY,
          ADD PRIMARY KEY (candle_event_id, side)
      `.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await sql`
        ALTER TABLE paper_fills
          MODIFY COLUMN signal_event_id VARCHAR(20) NOT NULL,
          DROP COLUMN stop_price,
          DROP COLUMN execution_reason,
          DROP PRIMARY KEY,
          ADD PRIMARY KEY (candle_event_id)
      `.execute(db);
      await db.schema.dropTable('paper_rejections').execute();
      await db.schema.dropTable('paper_risk_books').execute();
    },
  },
  '010_paper_daily_loss_halts': {
    async up(db: Kysely<unknown>) {
      await db.schema.createTable('paper_daily_loss_halts').ifNotExists()
        .addColumn('quote', 'varchar(32)', (c) => c.notNull())
        .addColumn('day_start', 'bigint', (c) => c.notNull())
        .addColumn('candle_event_id', 'bigint', (c) => c.notNull())
        .addColumn('realized_pnl', sql`decimal(38,12)`, (c) => c.notNull())
        .addPrimaryKeyConstraint('pk_paper_daily_loss_halts', ['quote', 'day_start'])
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('paper_daily_loss_halts').execute();
    },
  },
  '011_paper_portfolios': {
    async up(db: Kysely<unknown>) {
      const money = sql`decimal(38,12)`;
      await db.schema.createTable('paper_portfolios').ifNotExists()
        .addColumn('quote', 'varchar(32)', (c) => c.primaryKey())
        .addColumn('initial_capital', money, (c) => c.notNull())
        .addColumn('realized_pnl', money, (c) => c.notNull())
        .addColumn('open_cost', money, (c) => c.notNull())
        .addColumn('market_value', money, (c) => c.notNull())
        .addColumn('open_positions', 'integer', (c) => c.notNull())
        .addColumn('equity', money, (c) => c.notNull())
        .addColumn('peak_equity', money, (c) => c.notNull())
        .addColumn('updated_at', 'bigint', (c) => c.notNull())
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('paper_portfolios').execute();
    },
  },
  '012_paper_entry_control': {
    async up(db: Kysely<unknown>) {
      await db.schema.createTable('paper_entry_control').ifNotExists()
        .addColumn('id', 'integer', (c) => c.primaryKey())
        .addColumn('paused', sql`tinyint`, (c) => c.notNull())
        .addColumn('changed_at', 'bigint')
        .addCheckConstraint('chk_paper_entry_control_singleton', sql`id = 1`)
        .execute();
      await db.schema.createTable('paper_entry_control_history').ifNotExists()
        .addColumn('id', 'bigint', (c) => c.primaryKey().autoIncrement())
        .addColumn('paused', sql`tinyint`, (c) => c.notNull())
        .addColumn('changed_at', 'bigint', (c) => c.notNull())
        .addColumn('reason', 'varchar(255)')
        .execute();
      await sql`INSERT INTO paper_entry_control (id, paused) VALUES (1, 0) ON DUPLICATE KEY UPDATE id = 1`.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('paper_entry_control_history').execute();
      await db.schema.dropTable('paper_entry_control').execute();
    },
  },
  '013_paper_portfolio_history': {
    async up(db: Kysely<unknown>) {
      await db.schema.createTable('paper_portfolio_history').ifNotExists()
        .addColumn('id', 'bigint', (c) => c.primaryKey().autoIncrement())
        .addColumn('quote', 'varchar(32)', (c) => c.notNull())
        .addColumn('candle_event_id', 'bigint', (c) => c.notNull().unique())
        .addColumn('observed_at', 'bigint', (c) => c.notNull())
        .addColumn('equity', sql`decimal(38,12)`, (c) => c.notNull())
        .addColumn('peak_equity', sql`decimal(38,12)`, (c) => c.notNull())
        .addIndex('ix_paper_portfolio_history_quote', ['quote', 'id'])
        .execute();
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('paper_portfolio_history').execute();
    },
  },
  '014_trading_risk_profile': {
    async up(db: Kysely<unknown>) {
      await db.schema.createTable('trading_risk_profile').ifNotExists()
        .addColumn('id', 'integer', (c) => c.primaryKey())
        .addColumn('profile', 'varchar(32)', (c) => c.notNull())
        .addColumn('changed_at', 'bigint')
        .addCheckConstraint('chk_trading_risk_profile_singleton', sql`id = 1`)
        .execute();
      await db.schema.createTable('trading_risk_profile_history').ifNotExists()
        .addColumn('id', 'bigint', (c) => c.primaryKey().autoIncrement())
        .addColumn('profile', 'varchar(32)', (c) => c.notNull())
        .addColumn('changed_at', 'bigint', (c) => c.notNull())
        .addColumn('reason', 'varchar(255)')
        .execute();
      await sql`INSERT INTO trading_risk_profile (id, profile) VALUES (1, 'conservative') ON DUPLICATE KEY UPDATE id = 1`.execute(db);
    },
    async down(db: Kysely<unknown>) {
      await db.schema.dropTable('trading_risk_profile_history').execute();
      await db.schema.dropTable('trading_risk_profile').execute();
    },
  },
  '015_paper_signal_stop_distance': {
    async up(db: Kysely<unknown>) {
      const table = (await db.introspection.getTables()).find(({ name }) => name === 'paper_signal_evaluations');
      if (!table?.columns.some(({ name }) => name === 'stop_distance')) {
        await db.schema.alterTable('paper_signal_evaluations')
          .addColumn('stop_distance', sql`decimal(38,12)`).execute();
      }
    },
    async down(db: Kysely<unknown>) {
      await db.schema.alterTable('paper_signal_evaluations').dropColumn('stop_distance').execute();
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
