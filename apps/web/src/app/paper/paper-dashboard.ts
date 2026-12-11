import { TradeNumberPipe } from '../trade-number.pipe';
import { LucideRefreshCw } from '@lucide/angular';
import { DatePipe, DecimalPipe, UpperCasePipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import type { Side, SignalAction, Timeframe } from '@crypto-analyzer/core';
import { catchError, finalize, forkJoin, map, of, type Subscription } from 'rxjs';
import { PaperPortfolioHistory } from './paper-portfolio-history';
import { PaperRiskProfile, type RiskProfileResponse } from './paper-risk-profile';

interface Portfolio {
  quote: string;
  cash: number;
  equity: number;
  peakEquity: number;
  marketValue: number;
  realizedPnl: number;
  unrealizedPnl: number;
  openPositions: number;
  drawdownPct: number;
  maxDrawdownPct: number;
  drawdownLimitReached: boolean;
  updatedAt: number;
}

interface Activity {
  eventId: string;
  exchange: string;
  symbol: string;
  timeframe: Timeframe;
}

interface Fill extends Activity {
  filledAt: number;
  side: Side;
  price: number;
  quantity: number;
  fee: number;
  realizedPnl: number | null;
  executionReason: 'signal' | 'stop_loss';
}

interface Rejection extends Activity {
  openTime: number;
  action: SignalAction;
  reason: string;
}

interface Control {
  paused: boolean;
  changedAt: number | null;
}

interface PaperData {
  portfolios: Portfolio[] | null;
  fills: Fill[] | null;
  rejections: Rejection[] | null;
  control: Control | null;
  riskProfile: RiskProfileResponse | null;
}

@Component({
  selector: 'app-paper-dashboard',
  imports: [TradeNumberPipe, DatePipe, DecimalPipe, UpperCasePipe, PaperPortfolioHistory, PaperRiskProfile, LucideRefreshCw],
  templateUrl: './paper-dashboard.html',
  styleUrl: './paper-dashboard.scss',
})
export class PaperDashboard {
  private readonly http = inject(HttpClient);
  private readonly destroyRef = inject(DestroyRef);
  private refreshRequest?: Subscription;
  protected readonly data = signal<PaperData | null>(null);
  protected readonly loading = signal(false);
  protected readonly actionLabels: Record<SignalAction, string> = {
    open_long: 'Open long', close_long: 'Close long', open_short: 'Open short', close_short: 'Close short',
  };
  protected readonly rejectionLabels: Partial<Record<string, string>> = {
    manual_pause: 'Manual pause',
    daily_loss_limit: 'Daily loss limit',
    drawdown_limit: 'Drawdown limit',
    exposure_limit: 'Exposure limit',
    insufficient_cash: 'Insufficient paper cash',
    invalid_stop_distance: 'Invalid stop distance',
    position_limit: 'Position limit',
    position_already_open: 'Position already open',
    no_open_position: 'No open position',
    position_stopped: 'Position stopped at open',
    position_too_small: 'Position too small',
    invalid_market_price: 'Invalid market price',
    unsupported_market: 'Unsupported market',
    unsupported_action: 'Unsupported action',
  };

  constructor() {
    this.load();
  }

  protected load(): void {
    if (this.loading()) return;
    this.refresh();
  }

  protected onProfileSwitch(profile: RiskProfileResponse): void {
    this.data.update((data) => data && { ...data, riskProfile: profile });
    this.refresh();
  }

  private refresh(): void {
    this.refreshRequest?.unsubscribe();
    this.loading.set(true);
    this.refreshRequest = forkJoin({
      portfolios: this.read('/portfolios', ({ portfolios }: { portfolios: Portfolio[] }) => portfolios),
      fills: this.read('/fills', ({ fills }: { fills: Fill[] }) => fills),
      rejections: this.read('/rejections', ({ rejections }: { rejections: Rejection[] }) => rejections),
      control: this.read('/control', (control: Control) => control),
      riskProfile: this.read('/control/profile', (profile: RiskProfileResponse) => profile),
    }).pipe(
      takeUntilDestroyed(this.destroyRef),
      finalize(() => this.loading.set(false)),
    ).subscribe((data) => this.data.set(data));
  }

  private read<Response, Value>(path: string, select: (response: Response) => Value) {
    return this.http.get<Response>(`/api/paper${path}`).pipe(
      map(select),
      catchError(() => of(null)),
    );
  }
}
