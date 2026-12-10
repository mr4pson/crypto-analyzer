import {
  Inject,
  Injectable,
  Logger,
  type BeforeApplicationShutdown,
  type OnApplicationBootstrap,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { CANDLE_CLOSED_STREAM } from '@crypto-analyzer/core';
import { CandleClosedOutboxRepository } from '@crypto-analyzer/data-access';
import Redis from 'ioredis';

const FLUSH_INTERVAL_MS = 1_000;
const MAX_EVENTS_PER_FLUSH = 100;

@Injectable()
export class CandleClosedPublisher
  implements OnApplicationBootstrap, BeforeApplicationShutdown
{
  private readonly logger = new Logger(CandleClosedPublisher.name);
  private client?: Redis;
  private timer?: ReturnType<typeof setInterval>;
  private flushing?: Promise<void>;
  private stopping = false;

  constructor(
    @Inject(APP_ENV) private readonly env: AppEnv,
    private readonly outbox: CandleClosedOutboxRepository,
  ) {}

  onApplicationBootstrap(): void {
    const client = new Redis(this.env.REDIS_URL, {
      enableOfflineQueue: false,
      maxRetriesPerRequest: 0,
      commandTimeout: 3_000,
      connectTimeout: 2_000,
    });
    this.client = client;
    client.on('error', (error) => this.logger.warn(error.message));
    client.on('ready', () => this.flush(client));
    this.timer = setInterval(() => this.flush(client), FLUSH_INTERVAL_MS);
  }

  async beforeApplicationShutdown(): Promise<void> {
    this.stopping = true;
    clearInterval(this.timer);
    await this.flushing;
    this.client?.disconnect();
  }

  private flush(client: Redis): void {
    if (this.stopping || this.flushing || client.status !== 'ready') return;
    this.flushing = this.publishPending(client)
      .catch((error: unknown) => this.logger.warn(error))
      .finally(() => {
        this.flushing = undefined;
      });
  }

  private async publishPending(client: Redis): Promise<void> {
    for (let index = 0; index < MAX_EVENTS_PER_FLUSH && !this.stopping; index++) {
      const delivered = await this.outbox.deliverNext(async (eventId, payload) => {
        await client.xadd(CANDLE_CLOSED_STREAM, '*', 'eventId', eventId, 'payload', payload);
      });
      if (!delivered) return;
    }
  }
}
