import { ChangeDetectionStrategy, Component, OnDestroy, computed, effect, input, signal } from '@angular/core';

export interface ChartInfo {
  version: number | null;
  published_at: string | null;
  title: string;
  subtitle: string;
  spec: Record<string, unknown>;
}

const REFRESH_MS = 5 * 60_000;

/** Gráfica que el administrador configura con la IA. Aquí solo se muestra (imagen PNG del servidor). */
@Component({
  selector: 'app-featured-chart',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card featured" aria-label="Gráfica destacada" data-testid="featured-chart">
      <div class="head">
        <h2>Gráfica destacada</h2>
        @if (info(); as i) {
          <span class="meta">
            @if (i.published_at) { Configurada el {{ i.published_at.slice(0, 16).replace('T', ' ') }} UTC } @else { Gráfica por defecto }
            · se actualiza cada 5 min
          </span>
        }
      </div>
      @if (src(); as s) {
        <img [src]="s" [alt]="info()?.title ?? 'Gráfica destacada'" (error)="failed.set(true)" (load)="failed.set(false)" />
      }
      @if (failed()) { <p class="err" role="alert">No se pudo cargar la gráfica. Se reintentará automáticamente.</p> }
    </section>
  `,
  styles: [
    `
      .featured { padding: 1rem; }
      .head { display: flex; justify-content: space-between; align-items: baseline; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 0.5rem; }
      h2 { margin: 0; font-size: 1rem; }
      .meta { font-size: 0.8rem; color: var(--muted); }
      img { display: block; width: 100%; height: auto; border-radius: 8px; background: #fff; }
      .err { color: var(--bad); margin: 0.5rem 0 0; }
    `,
  ],
})
export class FeaturedChartComponent implements OnDestroy {
  readonly apiUrl = input.required<string>();
  readonly info = signal<ChartInfo | null>(null);
  readonly failed = signal(false);
  private readonly tick = signal(0);
  private timer?: ReturnType<typeof setInterval>;

  readonly src = computed(() => {
    const base = this.apiUrl();
    const info = this.info();
    if (!base || !info) return null;
    return `${base}/api/grafica.png?v=${info.version ?? 0}&t=${this.tick()}`;
  });

  constructor() {
    effect(() => {
      const base = this.apiUrl();
      clearInterval(this.timer);
      if (!base) return;
      void this.load(base);
      this.timer = setInterval(() => {
        this.tick.update((t) => t + 1);
        void this.load(base);
      }, REFRESH_MS);
    });
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  private async load(base: string): Promise<void> {
    try {
      const r = await fetch(`${base}/api/grafica`, { cache: 'no-store', signal: AbortSignal.timeout(15_000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      this.info.set((await r.json()) as ChartInfo);
    } catch {
      this.failed.set(true);
    }
  }
}
