import { DatePipe, DecimalPipe } from '@angular/common';
import { HttpClient, HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, input, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import type { RiskProfileId, RiskProfileSpec } from '@crypto-analyzer/core';
import { Button } from 'primeng/button';
import { Tag } from 'primeng/tag';

export interface RiskProfileResponse {
  profile: RiskProfileId;
  spec: RiskProfileSpec;
  changedAt: number | null;
  availableProfiles: RiskProfileSpec[];
}

/** Displays and switches the trading bot's active risk profile (conservative vs aggressive). */
@Component({
  selector: 'app-paper-risk-profile',
  imports: [DatePipe, DecimalPipe, FormsModule, Button, Tag],
  templateUrl: './paper-risk-profile.html',
  styleUrl: './paper-risk-profile.scss',
})
export class PaperRiskProfile {
  readonly state = input<RiskProfileResponse | null>(null);
  readonly switched = output<RiskProfileResponse>();

  private readonly http = inject(HttpClient);
  private readonly destroyRef = inject(DestroyRef);
  protected readonly selected = signal<RiskProfileId | null>(null);
  protected readonly token = signal('');
  protected readonly reason = signal('');
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly savedMessage = signal<string | null>(null);

  protected readonly targetSpec = computed(() => {
    const state = this.state();
    return state?.availableProfiles.find((profile) => profile.id === this.selected()) ?? state?.spec;
  });
  protected readonly canSubmit = computed(
    () => !this.saving() && this.isChanging() && this.token().trim().length > 0,
  );
  protected readonly isChanging = computed(
    () => !!this.state() && this.targetSpec()?.id !== this.state()?.profile,
  );

  protected pick(profile: RiskProfileId): void {
    this.selected.set(profile);
    this.error.set(null);
    this.savedMessage.set(null);
  }

  protected apply(): void {
    const target = this.targetSpec();
    if (!target || !this.canSubmit()) return;
    this.saving.set(true);
    this.error.set(null);
    this.savedMessage.set(null);

    const reason = this.reason().trim();
    const headers = new HttpHeaders({ Authorization: `Bearer ${this.token().trim()}` });
    this.http
      .put<RiskProfileResponse>(
        '/api/paper/control/profile',
        reason ? { profile: target.id, reason } : { profile: target.id },
        { headers },
      )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (current) => {
          this.saving.set(false);
          this.reason.set('');
          this.token.set('');
          this.selected.set(null);
          this.savedMessage.set(`Switched paper bot risk profile to ${current.spec.label}.`);
          this.switched.emit(current);
        },
        error: (err: HttpErrorResponse) => {
          this.saving.set(false);
          if (err.status === 503) {
            this.error.set('PAPER_CONTROL_TOKEN is not configured on the API server.');
          } else if (err.status === 403) {
            this.error.set('Switching requires a valid control token and paper mode.');
          } else {
            this.error.set('Could not switch the risk profile.');
          }
        },
      });
  }
}
