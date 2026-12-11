import { z } from 'zod';
import { RISK_PROFILES, TIMEFRAMES } from '@crypto-analyzer/core';

const bool = z
  .enum(['true', 'false', '1', '0'])
  .transform((v) => v === 'true' || v === '1');

const subscriptions = z
  .string()
  .default('')
  .transform((value) =>
    value.trim()
      ? value.split(',').map((item) => item.split('@').map((part) => part.trim()))
      : [],
  )
  .pipe(z.array(z.tuple([z.string().min(3).max(32), z.enum(TIMEFRAMES)])))
  .transform((items) => {
    const unique = new Map(
      items.map(([symbol, timeframe]) => [
        `${symbol}@${timeframe}`,
        { symbol, timeframe },
      ]),
    );
    return [...unique.values()];
  });

const schema = z
  .object({
    NODE_ENV: z
      .enum(['development', 'test', 'production'])
      .default('development'),
    TRADING_MODE: z.enum(['paper', 'live']).default('paper'),
    TRADING_RISK_PROFILE: z.enum(RISK_PROFILES).default('conservative'),
    /** Extra lock: live + aggressive requires an explicit opt-in flag. */
    ALLOW_AGGRESSIVE_TRADING: bool.default(false),
    PAPER_SIGNALS_ENABLED: bool.default(false),
    PAPER_MARKET_REGIME_FILTER: bool.default(false),
    PAPER_ATR_STOP: bool.default(false),
    PAPER_EXECUTION_ENABLED: bool.default(false),
    PAPER_MAX_DRAWDOWN_PCT: z.coerce.number().min(0.01).max(100).default(5),
    PAPER_CONTROL_TOKEN: z.string().regex(/^(?:[A-Za-z0-9._~+/-]+=*)?$/).default(''),
    /** Second lock: live trading needs both TRADING_MODE=live and this flag. */
    ALLOW_LIVE_TRADING: bool.default(false),
    EXCHANGE: z.string().min(1).default('okx'),
    EXCHANGE_API_KEY: z.string().default(''),
    EXCHANGE_API_SECRET: z.string().default(''),
    MARKET_DATA_SUBSCRIPTIONS: subscriptions,
    DATABASE_URL: z
      .string()
      .min(1)
      .default('mysql://crypto:crypto@localhost:3306/crypto_analyzer'),
    REDIS_URL: z.string().min(1).default('redis://localhost:6379'),
    PORT: z.coerce.number().int().positive().optional(),
  })
  .superRefine((env, ctx) => {
    if (env.PAPER_EXECUTION_ENABLED && (env.TRADING_MODE !== 'paper' || !env.PAPER_SIGNALS_ENABLED)) {
      ctx.addIssue({
        code: 'custom',
        path: ['PAPER_EXECUTION_ENABLED'],
        message: 'Paper execution requires TRADING_MODE=paper and PAPER_SIGNALS_ENABLED=true',
      });
    }
    if (env.TRADING_MODE === 'live') {
      if (!env.ALLOW_LIVE_TRADING) {
        ctx.addIssue({
          code: 'custom',
          path: ['ALLOW_LIVE_TRADING'],
          message: 'TRADING_MODE=live requires ALLOW_LIVE_TRADING=true',
        });
      }
      if (!env.EXCHANGE_API_KEY || !env.EXCHANGE_API_SECRET) {
        ctx.addIssue({
          code: 'custom',
          path: ['EXCHANGE_API_KEY'],
          message:
            'live mode requires EXCHANGE_API_KEY and EXCHANGE_API_SECRET',
        });
      }
      if (env.TRADING_RISK_PROFILE === 'aggressive' && !env.ALLOW_AGGRESSIVE_TRADING) {
        ctx.addIssue({
          code: 'custom',
          path: ['ALLOW_AGGRESSIVE_TRADING'],
          message: 'TRADING_MODE=live with TRADING_RISK_PROFILE=aggressive requires ALLOW_AGGRESSIVE_TRADING=true',
        });
      }
    }
  });

export type AppEnv = z.infer<typeof schema>;

/** Validates raw environment variables. Throws a readable error on failure. */
export function parseEnv(raw: Record<string, unknown>): AppEnv {
  // Treat empty strings (e.g. `FOO=` in .env) as unset so defaults apply.
  const cleaned = Object.fromEntries(
    Object.entries(raw).filter(([, v]) => v !== undefined && v !== ''),
  );
  const result = schema.safeParse(cleaned);
  if (!result.success) {
    const details = result.error.issues
      .map((i) => `  - ${i.path.join('.') || '(root)'}: ${i.message}`)
      .join('\n');
    throw new Error(`Invalid environment configuration:\n${details}`);
  }
  return result.data;
}
