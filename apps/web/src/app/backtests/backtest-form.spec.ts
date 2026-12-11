import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { BacktestForm } from './backtest-form';

async function setup() {
  await TestBed.configureTestingModule({
    imports: [BacktestForm],
    providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
  }).compileComponents();
  const fixture = TestBed.createComponent(BacktestForm);
  await fixture.whenStable();
  const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
  return { fixture, navigate, http: TestBed.inject(HttpTestingController), el: fixture.nativeElement as HTMLElement };
}

function field<T extends HTMLElement>(el: HTMLElement, name: string): T {
  const found = el.querySelector<T>(`[name=${name}]`);
  if (!found) throw new Error(`Expected field ${name}`);
  return found;
}

async function type(fixture: ComponentFixture<unknown>, input: HTMLInputElement, value: string) {
  input.value = value;
  input.dispatchEvent(new Event('input'));
  await fixture.whenStable();
}

const submit = (el: HTMLElement) => el.querySelector('form')?.dispatchEvent(new Event('submit'));
const button = (el: HTMLElement, text: string) =>
  [...el.querySelectorAll('button')].find((b) => b.textContent?.includes(text)) as HTMLButtonElement;

it('posts a backtest request and opens the run', async () => {
  const { fixture, navigate, http, el } = await setup();
  await type(fixture, field(el, 'symbol'), 'ETH/USDT');
  await type(fixture, field(el, 'fee'), '0.2');
  submit(el);

  const request = http.expectOne('/api/backtest');
  expect(request.request.method).toBe('POST');
  expect(request.request.body).toMatchObject({
    symbol: 'ETH/USDT',
    timeframe: '1h',
    strategy: { id: 'ema-cross', fast: 12, slow: 26 },
    fees: { makerFee: 0, takerFee: 0.002, slippage: 0.0005 },
  });
  expect(request.request.body.to > request.request.body.from).toBe(true);
  request.flush({ runId: 'run-1', status: 'queued' }, { status: 202, statusText: 'Accepted' });
  await fixture.whenStable();
  expect(navigate).toHaveBeenCalledWith(['/backtests', 'run-1']);
  http.verify();
});

it('blocks submission and explains why when the EMA periods are inconsistent', async () => {
  const { fixture, http, el } = await setup();
  await type(fixture, field(el, 'fast'), '30');
  await fixture.whenStable();

  expect(el.querySelector('.errors')?.textContent).toContain('fast EMA period must be smaller');
  expect(button(el, 'Run backtest').disabled).toBe(true);
  submit(el);
  http.expectNone('/api/backtest');
});

it('tells the user to download candles when the market is unknown', async () => {
  const { fixture, http, el } = await setup();
  submit(el);
  http.expectOne('/api/backtest').flush({ message: 'No candle history for okx BTC/USDT' }, { status: 404, statusText: 'Not Found' });
  await fixture.whenStable();
  expect(el.textContent).toContain('No candles for BTC/USDT yet. Use "Download candles" first.');
});

it('shows validation messages from the server', async () => {
  const { fixture, http, el } = await setup();
  submit(el);
  http.expectOne('/api/backtest').flush(
    { message: [{ message: 'to must be after from' }] },
    { status: 400, statusText: 'Bad Request' },
  );
  await fixture.whenStable();
  expect(el.textContent).toContain('to must be after from');
});

it('downloads the needed candles and reports the finished job', async () => {
  const { fixture, http, el } = await setup();
  vi.useFakeTimers();
  try {
    button(el, 'Download 1h candles').click();
    const start = http.expectOne('/api/backfill');
    expect(start.request.body).toEqual({ symbol: 'BTC/USDT', timeframe: '1h', days: 31 });
    start.flush({ id: 5, status: 'running', inserted: 0 }, { status: 202, statusText: 'Accepted' });

    http.expectOne('/api/backfill').flush([{ id: 5, status: 'running', inserted: 100 }]);
    await vi.advanceTimersByTimeAsync(2000);
    http.expectOne('/api/backfill').flush([{ id: 5, status: 'done', inserted: 720 }]);
    await vi.advanceTimersByTimeAsync(0);
    fixture.detectChanges();
    expect(el.textContent).toContain('Download finished: 720 candles saved.');
  } finally {
    vi.useRealTimers();
  }
});