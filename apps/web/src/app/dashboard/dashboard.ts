import { LucideRefreshCw } from '@lucide/angular';
import { HttpClient } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';

export interface Health {
  status: string;
  tradingMode: string;
  database: 'up' | 'down';
  time: string;
}

@Component({
  selector: 'app-dashboard',
  imports: [LucideRefreshCw],
  templateUrl: './dashboard.html',
  styleUrl: './dashboard.scss',
})
export class Dashboard {
  private readonly http = inject(HttpClient);

  protected readonly health = signal<Health | null>(null);
  protected readonly error = signal<string | null>(null);

  constructor() {
    this.refresh();
  }

  protected refresh(): void {
    this.error.set(null);
    this.http.get<Health>('/api/health').subscribe({
      next: (h) => this.health.set(h),
      error: () => {
        this.health.set(null);
        this.error.set('API is not reachable');
      },
    });
  }
}
