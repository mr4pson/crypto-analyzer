import { setTimeout as delay } from 'node:timers/promises';
import { isDeepStrictEqual } from 'node:util';

export async function requestJson(url, init) {
  const response = await fetch(url, { ...init, signal: AbortSignal.timeout(15_000) });
  if (!response.ok) throw new Error(`${url} returned ${response.status}: ${await response.text()}`);
  return response.json();
}

/** Run an hourly spot-v1 research case against the same Conservative settings. */
export async function runResearchBacktest(api, settings) {
  const { runId } = await requestJson(api + '/backtest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(settings),
  });
  const step = 3_600_000;
  const from = Date.parse(settings.from);
  const to = Date.parse(settings.to);
  const firstFill = from + settings.warmupCandles * step;
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    const result = await requestJson(`${api}/backtest/${runId}`);
    if (result.status === 'failed') {
      throw new Error(`${settings.symbol} ${settings.strategy.id} ${settings.from}: ${result.error}`);
    }
    if (result.status === 'completed') {
      if (result.firstOpenTime !== from || result.lastOpenTime !== to - step
        || result.candleCount !== (to - from) / step
        || result.parameters?.execution?.version !== 'spot-v1'
        || result.parameters?.execution?.profile?.id !== 'conservative'
        || result.parameters?.execution?.profile?.maxDrawdownPct !== 5
        || result.parameters?.warmupCandles !== settings.warmupCandles
        || result.parameters?.fees?.takerFee !== settings.fees.takerFee
        || result.parameters?.fees?.slippage !== settings.fees.slippage
        || !isDeepStrictEqual(result.parameters?.strategy, settings.strategy)
        || result.trades.some((trade) => trade.entryTime < firstFill || trade.exitTime >= to)) {
        throw new Error(`Unexpected data or parameters in run ${runId}`);
      }
      return {
        returnPct: result.returnPct,
        drawdownPct: result.maxDrawdownPct,
        trades: result.metrics.tradeCount,
        stops: result.trades.filter((trade) => trade.exitReason === 'stop_loss').length,
      };
    }
    await delay(250);
  }
  throw new Error(`Timed out waiting for ${runId}`);
}
