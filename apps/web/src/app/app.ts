import { LucideChartNoAxesCombined, LucideMoon, LucideSun } from '@lucide/angular';
import { Component, signal } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

@Component({
  imports: [RouterOutlet, RouterLink, RouterLinkActive, LucideChartNoAxesCombined, LucideSun, LucideMoon],
  selector: 'app-root',
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App {
  protected readonly dark = signal(true);

  constructor() {
    this.apply();
  }

  protected toggleTheme(): void {
    this.dark.update((v) => !v);
    this.apply();
  }

  private apply(): void {
    document.documentElement.classList.toggle('app-dark', this.dark());
  }
}
