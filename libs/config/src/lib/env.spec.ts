import { parseEnv } from './env';

describe('parseEnv', () => {
  it('applies safe defaults (paper mode)', () => {
    const env = parseEnv({});
    expect(env.TRADING_MODE).toBe('paper');
    expect(env.ALLOW_LIVE_TRADING).toBe(false);
    expect(env.DATABASE_URL).toContain('mysql://');
  });

  it('treats empty strings as unset', () => {
    expect(
      parseEnv({ EXCHANGE_API_KEY: '', REDIS_URL: '' }).REDIS_URL,
    ).toContain('redis://');
  });

  it('refuses live mode without the explicit allow flag', () => {
    expect(() =>
      parseEnv({
        TRADING_MODE: 'live',
        EXCHANGE_API_KEY: 'k',
        EXCHANGE_API_SECRET: 's',
      }),
    ).toThrow(/ALLOW_LIVE_TRADING/);
  });

  it('refuses live mode without API keys', () => {
    expect(() =>
      parseEnv({ TRADING_MODE: 'live', ALLOW_LIVE_TRADING: 'true' }),
    ).toThrow(/EXCHANGE_API_KEY/);
  });

  it('accepts a fully configured live mode', () => {
    const env = parseEnv({
      TRADING_MODE: 'live',
      ALLOW_LIVE_TRADING: 'true',
      EXCHANGE_API_KEY: 'k',
      EXCHANGE_API_SECRET: 's',
    });
    expect(env.TRADING_MODE).toBe('live');
  });
});
