import {
  Inject,
  Injectable,
  Logger,
  type BeforeApplicationShutdown,
  type OnApplicationBootstrap,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { timeframeToMs } from '@crypto-analyzer/core';
import {
  CandleClosedOutboxRepository,
  CandleRepository,
  SymbolRepository,
} from '@crypto-analyzer/data-access';
import {
  CcxtMarketData,
  type MarketDataPort,
  type Unsubscribe,
} from '@crypto-analyzer/exchange';

@Injectable()
export class CandleCollector
  implements OnApplicationBootstrap, BeforeApplicationShutdown
{
  private readonly logger = new Logger(CandleCollector.name);
  private readonly subscriptions: Unsubscribe[] = [];
  private readonly writes = new Set<Promise<void>>();

  constructor(
    @Inject(APP_ENV) private readonly env: AppEnv,
    @Inject(CcxtMarketData)
    private readonly source: Pick<MarketDataPort, 'subscribeCandles'>,
    private readonly symbols: SymbolRepository,
    private readonly candles: CandleRepository,
    private readonly outbox: CandleClosedOutboxRepository,
  ) {}

  async onApplicationBootstrap(): Promise<void> {
    const { EXCHANGE: exchange, MARKET_DATA_SUBSCRIPTIONS: configured } =
      this.env;
    const streams = await Promise.all(
      configured.map(async ({ symbol, timeframe }) => {
        const id = await this.symbols.ensure(exchange, symbol);
        const latest = await this.candles.latestOpenTime(id, timeframe);
        const step = timeframeToMs(timeframe);
        const from = latest === null ? Date.now() - 2 * step : latest + step;
        return { id, symbol, timeframe, from };
      }),
    );

    for (const { id, symbol, timeframe, from } of streams) {
      const unsubscribe = this.source.subscribeCandles(
        symbol,
        timeframe,
        (candle) => {
          const write = this.outbox.save(id, {
            exchange,
            symbol,
            timeframe,
            candle,
          });
          this.writes.add(write);
          return write.finally(() => this.writes.delete(write));
        },
        {
          from,
          onError: (error) => {
            const message =
              error instanceof Error ? error.message : String(error);
            this.logger.warn(`${exchange} ${symbol} ${timeframe}: ${message}`);
          },
        },
      );
      this.subscriptions.push(unsubscribe);
      this.logger.log(
        `Collecting ${exchange} ${symbol} ${timeframe} from ${new Date(from).toISOString()}`,
      );
    }
  }

  async beforeApplicationShutdown(): Promise<void> {
    for (const stop of this.subscriptions.splice(0)) stop();
    await Promise.allSettled(this.writes);
  }
}
