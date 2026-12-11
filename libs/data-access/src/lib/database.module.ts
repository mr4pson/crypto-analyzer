import {
  Global,
  Inject,
  Injectable,
  Module,
  type DynamicModule,
  type OnApplicationShutdown,
} from '@nestjs/common';
import { BacktestRunRepository } from './backtest-run.repository';
import { CandleClosedOutboxRepository } from './candle-closed-outbox.repository';
import { CandleRepository } from './candle.repository';
import { createDb, type Db } from './database';
import { PaperExecutionRepository } from './paper-execution.repository';
import { PaperEntryControlRepository } from './paper-entry-control.repository';
import { PaperSignalRepository } from './paper-signal.repository';
import { SymbolRepository } from './symbol.repository';
import { TradingRiskProfileRepository } from './trading-risk-profile.repository';

export const DB = Symbol('KYSELY_DB');
const DB_URL = Symbol('DATABASE_URL');

@Injectable()
class DbLifecycle implements OnApplicationShutdown {
  constructor(@Inject(DB) private readonly db: Db) {}
  async onApplicationShutdown(): Promise<void> {
    await this.db.destroy();
  }
}

@Global()
@Module({})
export class DatabaseModule {
  static forRoot(databaseUrl: string): DynamicModule {
    return {
      module: DatabaseModule,
      providers: [
        { provide: DB_URL, useValue: databaseUrl },
        {
          provide: DB,
          useFactory: (url: string) => createDb(url),
          inject: [DB_URL],
        },
        {
          provide: SymbolRepository,
          useFactory: (db: Db) => new SymbolRepository(db),
          inject: [DB],
        },
        {
          provide: CandleRepository,
          useFactory: (db: Db) => new CandleRepository(db),
          inject: [DB],
        },
        {
          provide: BacktestRunRepository,
          useFactory: (db: Db) => new BacktestRunRepository(db),
          inject: [DB],
        },
        {
          provide: CandleClosedOutboxRepository,
          useFactory: (db: Db) => new CandleClosedOutboxRepository(db),
          inject: [DB],
        },
        {
          provide: PaperSignalRepository,
          useFactory: (db: Db) => new PaperSignalRepository(db),
          inject: [DB],
        },
        {
          provide: PaperExecutionRepository,
          useFactory: (db: Db) => new PaperExecutionRepository(db),
          inject: [DB],
        },
        {
          provide: PaperEntryControlRepository,
          useFactory: (db: Db) => new PaperEntryControlRepository(db),
          inject: [DB],
        },
        {
          provide: TradingRiskProfileRepository,
          useFactory: (db: Db) => new TradingRiskProfileRepository(db),
          inject: [DB],
        },
        DbLifecycle,
      ],
      exports: [
        DB,
        SymbolRepository,
        CandleRepository,
        BacktestRunRepository,
        CandleClosedOutboxRepository,
        PaperSignalRepository,
        PaperExecutionRepository,
        PaperEntryControlRepository,
        TradingRiskProfileRepository,
      ],
    };
  }
}
