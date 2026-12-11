import { parseEnv } from './env';

describe('parseEnv', () => {
  it('defaults and validates the paper drawdown percentage', () => {
    expect(parseEnv({}).PAPER_MAX_DRAWDOWN_PCT).toBe(5);
    expect(parseEnv({ PAPER_MAX_DRAWDOWN_PCT: '2.5' }).PAPER_MAX_DRAWDOWN_PCT).toBe(2.5);
    for (const value of ['0', '-5', '101', 'Infinity']) {
      expect(() => parseEnv({ PAPER_MAX_DRAWDOWN_PCT: value })).toThrow('PAPER_MAX_DRAWDOWN_PCT');
    }
  });

  it('requires explicit paper signals before enabling simulated execution', () => {
    expect(parseEnv({}).PAPER_EXECUTION_ENABLED).toBe(false);
    expect(() => parseEnv({ PAPER_EXECUTION_ENABLED: 'true' })).toThrow('PAPER_SIGNALS_ENABLED=true');
    const enabled = { PAPER_EXECUTION_ENABLED: 'true', PAPER_SIGNALS_ENABLED: 'true' };
    expect(parseEnv(enabled).PAPER_EXECUTION_ENABLED).toBe(true);
    expect(() => parseEnv({ ...enabled, TRADING_MODE: 'live' })).toThrow('TRADING_MODE=paper');
  });

  it('applies safe defaults (paper mode)', () => {
    const env = parseEnv({});
    expect(env.TRADING_MODE).toBe('paper');
    expect(env.TRADING_RISK_PROFILE).toBe('conservative');
    expect(env.ALLOW_AGGRESSIVE_TRADING).toBe(false);
    expect(env.ALLOW_LIVE_TRADING).toBe(false);
    expect(env.DATABASE_URL).toContain('mysql://');
    expect(env.MARKET_DATA_SUBSCRIPTIONS).toEqual([]);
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

  it('parses and deduplicates configured candle subscriptions', () => {
    const env = parseEnv({
      MARKET_DATA_SUBSCRIPTIONS: 'BTC/USDT@1m, ETH/USDT@5m, BTC/USDT@1m',
    });
    expect(env.MARKET_DATA_SUBSCRIPTIONS).toEqual([
      { symbol: 'BTC/USDT', timeframe: '1m' },
      { symbol: 'ETH/USDT', timeframe: '5m' },
    ]);
    expect(() =>
      parseEnv({ MARKET_DATA_SUBSCRIPTIONS: 'BTC/USDT@2m' }),
    ).toThrow(/MARKET_DATA_SUBSCRIPTIONS/);
  });

  it('allows aggressive profile in paper mode, and requires ALLOW_AGGRESSIVE_TRADING in live mode', () => {
    expect(parseEnv({ TRADING_RISK_PROFILE: 'aggressive' }).TRADING_RISK_PROFILE).toBe('aggressive');
    expect(() =>
      parseEnv({
        TRADING_MODE: 'live',
        ALLOW_LIVE_TRADING: 'true',
        EXCHANGE_API_KEY: 'k',
        EXCHANGE_API_SECRET: 's',
        TRADING_RISK_PROFILE: 'aggressive',
      }),
    ).toThrow(/ALLOW_AGGRESSIVE_TRADING/);
    const liveAggressive = parseEnv({
      TRADING_MODE: 'live',
      ALLOW_LIVE_TRADING: 'true',
      ALLOW_AGGRESSIVE_TRADING: 'true',
      EXCHANGE_API_KEY: 'k',
      EXCHANGE_API_SECRET: 's',
      TRADING_RISK_PROFILE: 'aggressive',
    });
    expect(liveAggressive.TRADING_RISK_PROFILE).toBe('aggressive');
  });
});
