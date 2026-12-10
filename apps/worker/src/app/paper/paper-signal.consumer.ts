import { randomUUID } from 'node:crypto';
import {
  Inject,
  Injectable,
  Logger,
  type BeforeApplicationShutdown,
  type OnApplicationBootstrap,
} from '@nestjs/common';
import { APP_ENV, type AppEnv } from '@crypto-analyzer/config';
import { CANDLE_CLOSED_STREAM, TIMEFRAMES } from '@crypto-analyzer/core';
import Redis from 'ioredis';
import { z } from 'zod';
import { PaperSignalService } from './paper-signal.service';

const GROUP = 'crypto-analyzer-paper-signals';
const POLL_INTERVAL_MS = 1_000;
const MIN_IDLE_MS = 30_000;
const BATCH_SIZE = 20;
type StreamEntry = [id: string, fields: string[]];

const message = z.object({
  eventId: z.string().regex(/^[1-9]\d{0,19}$/),
  payload: z
    .string()
    .transform((value, ctx): unknown => {
      try {
        return JSON.parse(value);
      } catch {
        ctx.addIssue({ code: 'custom', message: 'Invalid candle JSON' });
        return z.NEVER;
      }
    })
    .pipe(z.object({
      exchange: z.string().min(1).max(32),
      symbol: z.string().min(1).max(32),
      timeframe: z.enum(TIMEFRAMES),
      candle: z.object({
        openTime: z.number().int().nonnegative(),
        open: z.number(),
        high: z.number(),
        low: z.number(),
        close: z.number(),
        volume: z.number(),
      }),
    })),
});

@Injectable()
export class PaperSignalConsumer implements OnApplicationBootstrap, BeforeApplicationShutdown {
  private readonly logger = new Logger(PaperSignalConsumer.name);
  private readonly name = randomUUID();
  private client?: Redis;
  private timer?: ReturnType<typeof setInterval>;
  private polling?: Promise<void>;
  private stopping = false;
  private groupReady = false;
  private claimCursor = '0-0';

  constructor(
    @Inject(APP_ENV) private readonly env: AppEnv,
    private readonly signals: PaperSignalService,
  ) {}

  onApplicationBootstrap(): void {
    if (!this.env.PAPER_SIGNALS_ENABLED || this.env.TRADING_MODE !== 'paper') return;

    const client = new Redis(this.env.REDIS_URL, {
      enableOfflineQueue: false,
      maxRetriesPerRequest: 0,
      commandTimeout: 3_000,
      connectTimeout: 2_000,
    });
    this.client = client;
    client.on('error', (error) => this.logger.warn(error.message));
    client.on('ready', () => {
      this.groupReady = false;
      this.claimCursor = '0-0';
      this.poll(client);
    });
    this.timer = setInterval(() => this.poll(client), POLL_INTERVAL_MS);
  }

  async beforeApplicationShutdown(): Promise<void> {
    this.stopping = true;
    clearInterval(this.timer);
    await this.polling;
    this.client?.disconnect();
  }

  private poll(client: Redis): void {
    if (this.stopping || this.polling || client.status !== 'ready') return;

    this.polling = this.consume(client)
      .catch((error: unknown) => {
        if (error instanceof Error && error.message.startsWith('NOGROUP ')) {
          this.groupReady = false;
          this.claimCursor = '0-0';
        }
        this.logger.warn(error);
      })
      .finally(() => {
        this.polling = undefined;
      });
  }

  private async consume(client: Redis): Promise<void> {
    if (!this.groupReady) {
      try {
        await client.xgroup('CREATE', CANDLE_CLOSED_STREAM, GROUP, '0-0', 'MKSTREAM');
      } catch (error) {
        if (!(error instanceof Error && error.message.startsWith('BUSYGROUP '))) throw error;
      }
      this.groupReady = true;
    }

    const [cursor, reclaimed] = await client.xautoclaim(
      CANDLE_CLOSED_STREAM, GROUP, this.name, MIN_IDLE_MS, this.claimCursor, 'COUNT', BATCH_SIZE,
    ) as [string, StreamEntry[]];
    this.claimCursor = cursor;
    await this.processEntries(client, reclaimed);
    if (this.stopping) return;

    const streams = await client.xreadgroup(
      'GROUP', GROUP, this.name, 'COUNT', BATCH_SIZE, 'STREAMS', CANDLE_CLOSED_STREAM, '>',
    ) as [string, StreamEntry[]][] | null;
    await this.processEntries(client, streams?.[0]?.[1] ?? []);
  }

  private async processEntries(client: Redis, entries: StreamEntry[]): Promise<void> {
    for (const [id, fields] of entries) {
      if (this.stopping) return;
      const values = new Map<string, string>();
      for (let index = 0; index < fields.length; index += 2) {
        values.set(fields[index], fields[index + 1]);
      }
      const parsed = message.safeParse({ eventId: values.get('eventId'), payload: values.get('payload') });
      if (parsed.success) {
        await this.signals.evaluate(parsed.data.eventId, parsed.data.payload);
      } else {
        this.logger.warn(`Ignoring invalid candle.closed entry ${id}`);
      }
      await client.xack(CANDLE_CLOSED_STREAM, GROUP, id);
    }
  }
}
