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
} from './backfill/backfill.service';
import { BacktestController } from './backtest/backtest.controller';
import { BacktestQueue } from './backtest/backtest.queue';
import { BacktestService } from './backtest/backtest.service';
import { CandleClosedPublisher } from './market-data/candle-closed-publisher';
import { CandleCollector } from './market-data/candle-collector';
import { MigrationService } from './migration.service';
import { PaperExecutionWorker } from './paper/paper-execution.worker';
import { PaperSignalConsumer } from './paper/paper-signal.consumer';
import { PaperSignalService } from './paper/paper-signal.service';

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
    CandleCollector,
    CandleClosedPublisher,
    PaperSignalService,
    PaperSignalConsumer,
    PaperExecutionWorker,
    { provide: APP_ENV, useValue: env },
    { provide: EXCHANGE_ID, useValue: env.EXCHANGE },
    {
      provide: CcxtMarketData,
      useFactory: () => new CcxtMarketData(createPublicExchange(env.EXCHANGE)),
    },
  ],
})
export class AppModule {}
