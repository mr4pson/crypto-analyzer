import { Module } from '@nestjs/common';
import { APP_ENV, loadEnv } from '@crypto-analyzer/config';
import { DatabaseModule } from '@crypto-analyzer/data-access';
import {
  CcxtMarketData,
  createPublicExchange,
} from '@crypto-analyzer/exchange';
import { AppController } from './app.controller';
import { AppService } from './app.service';
import { BackfillController } from './backfill/backfill.controller';
import {
  BackfillService,
  EXCHANGE_ID,
  HISTORY_SOURCE,
} from './backfill/backfill.service';
import { BacktestController } from './backtest/backtest.controller';
import { BacktestQueue } from './backtest/backtest.queue';
import { BacktestService } from './backtest/backtest.service';
import { MigrationService } from './migration.service';

const env = loadEnv();

@Module({
  imports: [DatabaseModule.forRoot(env.DATABASE_URL)],
  controllers: [AppController, BackfillController, BacktestController],
  providers: [
    AppService,
    MigrationService,
    BackfillService,
    BacktestService,
    BacktestQueue,
    { provide: APP_ENV, useValue: env },
    { provide: EXCHANGE_ID, useValue: env.EXCHANGE },
    {
      provide: HISTORY_SOURCE,
      useFactory: () => new CcxtMarketData(createPublicExchange(env.EXCHANGE)),
    },
  ],
})
export class AppModule {}
