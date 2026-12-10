import {
  Global,
  Inject,
  Injectable,
  Module,
  type DynamicModule,
  type OnApplicationShutdown,
} from '@nestjs/common';
import { CandleRepository } from './candle.repository';
import { createDb, type Db } from './database';
import { SymbolRepository } from './symbol.repository';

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
        DbLifecycle,
      ],
      exports: [DB, SymbolRepository, CandleRepository],
    };
  }
}
