import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { BacktestDetail } from './backtest-detail';

vi.mock('lightweight-charts', () => {
  const series = { setData: vi.fn() };
  const chart = { addSeries: vi.fn(() => series), timeScale: () => ({ fitContent: vi.fn() }), remove: vi.fn() };
  return { CandlestickSeries: 'candlestick', createChart: vi.fn(() => chart), createSeriesMarkers: vi.fn() };
});

const HOUR = 3_600_000;
const parameters = {
  exchange: 'okx',
  symbol: 'BTC/USDT',
  timeframe: '1h',
  from: 0,
  to: 10 * HOUR,
  strategy: { fast: 12, slow: 26 },
  initialCash: 10_000,
  fees: { makerFee: 0, takerFee: 0.001, slippage: 0.0005 },
};
const completed = {
  runId: 'run-1',
  createdAt: 1,
  status: 'completed',
  parameters,
  returnPct: 1,
  maxDrawdownPct: 1,
  buyAndHoldReturnPct: 2,
  metrics: { tradeCount: 1, winRatePct: 100, profitFactor: null, expectancy: 5, sharpePerBar: null },
  trades: [{ entryTime: HOUR, exitTime: 3 * HOUR, entryPrice: 10, exitPrice: 11, quantity: 1, pnl: 5 }],
};

async function setup() {
  await TestBed.configureTestingModule({
    imports: [BacktestDetail],
    providers: [
      provideHttpClient(),
      provideHttpClientTesting(),
      provideRouter([]),
      { provide: ActivatedRoute, useValue: { paramMap: of(convertToParamMap({ runId: 'run-1' })) } },
    ],
  }).compileComponents();
  const fixture = TestBed.createComponent(BacktestDetail);
  await fixture.whenStable();
  return { fixture, http: TestBed.inject(HttpTestingController), el: fixture.nativeElement as HTMLElement };
}

it('loads the candles of a completed run for the chart', async () => {
  const { fixture, http, el } = await setup();
  http.expectOne('/api/backtests/run-1').flush({ ...completed, parameters: { ...parameters, aggregateFrom: '1m' } });
  await fixture.whenStable();

  const request = http.expectOne((req) => req.url === '/api/candles');
  expect(request.request.params.keys().sort()).toEqual(['aggregateFrom', 'exchange', 'from', 'symbol', 'timeframe', 'to']);
  expect(request.request.params.get('symbol')).toBe('BTC/USDT');
  expect(request.request.params.get('aggregateFrom')).toBe('1m');
  request.flush({ candles: [0, 1, 2, 3].map((i) => ({ openTime: i * HOUR, open: 1, high: 2, low: 0.5, close: 1.5, volume: 1 })) });
  await fixture.whenStable();

  expect(el.querySelector('app-backtest-chart')).not.toBeNull();
  expect(el.textContent).toContain('Price and trades');
  http.verify();
});

it('says so when no candles are stored and when loading them fails', async () => {
  const { fixture, http, el } = await setup();
  http.expectOne('/api/backtests/run-1').flush(completed);
  await fixture.whenStable();
  http.expectOne((req) => req.url === '/api/candles').flush({ candles: [] });
  await fixture.whenStable();
  expect(el.textContent).toContain('No stored candles for this period.');
  expect(el.querySelector('app-backtest-chart')).toBeNull();
});

it('shows a chart error when the candle request fails', async () => {
  const { fixture, http, el } = await setup();
  http.expectOne('/api/backtests/run-1').flush(completed);
  await fixture.whenStable();
  http.expectOne((req) => req.url === '/api/candles').flush('boom', { status: 500, statusText: 'Server Error' });
  await fixture.whenStable();
  expect(el.textContent).toContain('Could not load candles for the chart.');
});

it('polls a running backtest until it completes, without reloading the page', async () => {
  const { fixture, http, el } = await setup();
  vi.useFakeTimers();
  try {
    http.expectOne('/api/backtests/run-1').flush({ ...completed, status: 'running', trades: undefined, metrics: undefined });
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();
    expect(el.textContent).toContain('The worker is calculating this run.');
    http.expectNone((req) => req.url === '/api/candles');

    await vi.advanceTimersByTimeAsync(2000);
    http.expectOne('/api/backtests/run-1').flush(completed);
    await vi.advanceTimersByTimeAsync(0);
    http.expectOne((req) => req.url === '/api/candles').flush({ candles: [] });
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();
    expect(el.textContent).not.toContain('The worker is calculating this run.');

    await vi.advanceTimersByTimeAsync(10_000); // completed: no further polling
    http.verify();
  } finally {
    vi.useRealTimers();
  }
});