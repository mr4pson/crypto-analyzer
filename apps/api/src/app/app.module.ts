import { Module } from '@nestjs/common';
import { APP_ENV, loadEnv } from '@crypto-analyzer/config';
import { DatabaseModule } from '@crypto-analyzer/data-access';
import { AppController } from './app.controller';
import { AppService } from './app.service';
import { BacktestsController } from './backtests.controller';
import { CandlesController } from './candles.controller';
import { PaperControlController } from './paper-control.controller';
import { PaperSignalsController } from './paper-signals.controller';

const env = loadEnv();

@Module({
  imports: [DatabaseModule.forRoot(env.DATABASE_URL)],
  controllers: [AppController, BacktestsController, CandlesController, PaperSignalsController, PaperControlController],
  providers: [AppService, { provide: APP_ENV, useValue: env }],
})
export class AppModule {}
