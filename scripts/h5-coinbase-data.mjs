import { createHash } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

const start = Date.parse('2016-11-01');
const end = Date.parse('2021-07-01');
const day = 86_400_000;
const markets = ['BTC-USD', 'ETH-USD'];
const [output] = process.argv.slice(2);
if (!output) throw new Error('Usage: h5-coinbase-data.mjs OUTPUT');

async function request(url) {
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      const result = await fetch(url, {
        headers: { 'User-Agent': 'crypto-analyzer-research/1' },
        signal: AbortSignal.timeout(30_000),
      });
      if (result.ok) return await result.text();
      if (result.status !== 429 && result.status < 500) throw new Error(`Coinbase returned HTTP ${result.status}`);
      if (attempt === 3) throw new Error(`Coinbase returned HTTP ${result.status}`);
    } catch (error) {
      if (attempt === 3 || (error instanceof Error && /^Coinbase returned HTTP 4(?!29)/.test(error.message))) throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, 2 ** attempt * 500));
  }
  throw new Error('Coinbase candle request failed');
}

const inputs = Object.fromEntries(await Promise.all(markets.map(async (market) => {
  const rows = new Map();
  const requests = [];
  for (let cursor = start; cursor < end; cursor += 280 * day) {
    const until = Math.min(end, cursor + 280 * day);
    const url = new URL(`products/${market}/candles`, 'https://api.exchange.coinbase.com/');
    url.search = new URLSearchParams({ granularity: '86400',
      start: new Date(cursor).toISOString(), end: new Date(until).toISOString() });
    const input = await request(url);
    const archive = JSON.parse(input);
    if (!Array.isArray(archive)) throw new Error(`Unexpected candle response for ${market}`);
    requests.push({ url: url.href, sha256: createHash('sha256').update(input).digest('hex'), returned: archive.length });
    for (const bar of archive) {
      if (!Array.isArray(bar) || bar.length !== 6 || !bar.every(Number.isFinite)) {
        throw new Error(`Invalid candle row for ${market}`);
      }
      const ts = bar[0] * 1_000;
      // Coinbase may supply data before the requested start. Each batch owns only its half-open window.
      if (ts < cursor || ts >= until) continue;
      if (rows.has(ts)) throw new Error(`Duplicate candle for ${market} at ${ts}`);
      rows.set(ts, bar);
    }
  }
  console.log(market, rows.size, 'daily candles');
  return [market, { requests, candles: [...rows].sort(([a], [b]) => a - b).map(([, bar]) => bar) }];
})));
await mkdir(dirname(output), { recursive: true });
await writeFile(output, JSON.stringify(inputs) + '\n');
