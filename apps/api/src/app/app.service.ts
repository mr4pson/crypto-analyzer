import { Inject, Injectable } from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { DB, pingDb, type Db } from '@crypto-analyzer/data-access';

export interface Health {
  status: 'ok';
  tradingMode: string;
  database: 'up' | 'down';
  time: string;
}

@Injectable()
export class AppService {
  constructor(
    @Inject(APP_ENV) private readonly env: Pick<AppEnv, 'TRADING_MODE'>,
    @Inject(DB) private readonly db: Db,
  ) {}

  getData(): { message: string } {
    return { message: 'Crypto Analyzer API' };
  }

  async getHealth(): Promise<Health> {
    let database: Health['database'] = 'down';
    try {
      await pingDb(this.db);
      database = 'up';
    } catch {
      // reported as "down"; the API itself stays alive
    }
    return {
      status: 'ok',
      tradingMode: this.env.TRADING_MODE,
      database,
      time: new Date().toISOString(),
    };
  }
}
