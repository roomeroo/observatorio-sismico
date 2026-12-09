import { ChangeDetectionStrategy, Component, OnDestroy, effect, input, signal } from '@angular/core';

type Status = 'ok' | 'atencion' | 'critico' | 'nd';
export interface KpiResponse {
  generated: string;
  period: { hours: number; min_mag: number | null };
  freshness: { minutes: number | null; last_ok_poll: string | null; target: string; status: Status };
  activity: { events: number; expected_2025: number | null; ratio: number | null; note: string | null; status: Status };
  max_magnitude: { mag: number | null; place: string | null; time: string | null; country: string | null; status: Status };
  polls: { total: number; ok: number; pct_ok: number | null; quarantined: number; target: string; status: Status };
}

const STATUS: Record<Status, { icon: string; text: string }> = {
  ok: { icon: '●', text: 'OK' },
  atencion: { icon: '▲', text: 'Atención' },
  critico: { icon: '■', text: 'Crítico' },
  nd: { icon: '○', text: 'Sin referencia' },
};

/** Los cuatro KPIs del cuaderno de Colab: ¿funciona el pipeline? ¿es anormal la actividad? */
@Component({
  selector: 'app-kpi-strip',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="strip" aria-label="Indicadores clave (últimas 24 h)">
      @if (data(); as k) {
        <article class="tile" [attr.data-status]="k.freshness.status" data-testid="kpi-freshness">
          <header>Frescura del dato</header>
          <p class="value">{{ k.freshness.minutes === null ? 'ND' : fmt(k.freshness.minutes, 1) }}<small> min</small></p>
          <p class="ctx">desde el último sondeo correcto · objetivo {{ k.freshness.target }}</p>
          <p class="status"><span aria-hidden="true">{{ icon(k.freshness.status) }}</span> {{ text(k.freshness.status) }}</p>
        </article>
        <article class="tile" [attr.data-status]="k.activity.status" data-testid="kpi-activity">
          <header>Eventos M ≥ {{ k.period.min_mag }} · 24 h</header>
          <p class="value">{{ k.activity.events }}</p>
          <p class="ctx">
            @if (k.activity.expected_2025 !== null) {
              esperados {{ fmt(k.activity.expected_2025, 1) }} (media 2025) · {{ fmt(k.activity.ratio, 2) }}×
            } @else { {{ k.activity.note }} }
          </p>
          <p class="status"><span aria-hidden="true">{{ icon(k.activity.status) }}</span> {{ text(k.activity.status) }}</p>
        </article>
        <article class="tile" [attr.data-status]="k.max_magnitude.status" data-testid="kpi-maxmag">
          <header>Magnitud máxima · 24 h</header>
          <p class="value">{{ k.max_magnitude.mag === null ? 'ND' : 'M ' + fmt(k.max_magnitude.mag, 1) }}</p>
          <p class="ctx" [title]="k.max_magnitude.place ?? ''">{{ k.max_magnitude.place ?? 'Sin eventos' }}</p>
          <p class="status"><span aria-hidden="true">{{ icon(k.max_magnitude.status) }}</span> {{ text(k.max_magnitude.status) }}</p>
        </article>
        <article class="tile" [attr.data-status]="k.polls.status" data-testid="kpi-polls">
          <header>Sondeos correctos · 24 h</header>
          <p class="value">{{ k.polls.pct_ok === null ? 'ND' : fmt(k.polls.pct_ok, 1) }}<small> %</small></p>
          <p class="ctx">{{ k.polls.ok }} de {{ k.polls.total }} · objetivo {{ k.polls.target }} · {{ k.polls.quarantined }} en cuarentena</p>
          <p class="status"><span aria-hidden="true">{{ icon(k.polls.status) }}</span> {{ text(k.polls.status) }}</p>
        </article>
      } @else if (error()) {
        <p class="err" role="alert">No se pudieron leer los indicadores ({{ error() }}). Se reintentará en un minuto.</p>
      } @else {
        @for (i of [1, 2, 3, 4]; track i) { <div class="tile skeleton" aria-hidden="true"></div> }
      }
    </section>
  `,
  styles: [
    `
      .strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.75rem; }
      @media (max-width: 900px) { .strip { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
      .tile { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 0.8rem 0.95rem; box-shadow: var(--shadow); min-height: 118px; }
      .tile header { font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
      .value { margin: 0.25rem 0 0.1rem; font-size: 1.9rem; font-weight: 700; color: var(--text); font-variant-numeric: tabular-nums; }
      .value small { font-size: 0.9rem; font-weight: 500; color: var(--muted); }
      .ctx { margin: 0; font-size: 0.8rem; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .status { margin: 0.35rem 0 0; font-size: 0.82rem; font-weight: 600; }
      [data-status='ok'] .status { color: var(--ok); }
      [data-status='atencion'] .status { color: var(--warn); }
      [data-status='critico'] .status { color: var(--bad); }
      [data-status='nd'] .status { color: var(--nd); }
      [data-status='atencion'] { border-left: 4px solid var(--warn); }
      [data-status='critico'] { border-left: 4px solid var(--bad); }
      .skeleton { background: var(--surface-2); animation: pulse 1.4s ease-in-out infinite; }
      @keyframes pulse { 50% { opacity: 0.5; } }
      .err { grid-column: 1 / -1; margin: 0; color: var(--bad); }
    `,
  ],
})
export class KpiStripComponent implements OnDestroy {
  readonly apiUrl = input.required<string>();
  readonly data = signal<KpiResponse | null>(null);
  readonly error = signal<string | null>(null);
  private timer?: ReturnType<typeof setInterval>;

  constructor() {
    effect(() => {
      const base = this.apiUrl();
      clearInterval(this.timer);
      if (!base) return;
      void this.load(base);
      this.timer = setInterval(() => void this.load(base), 60_000);
    });
  }

  ngOnDestroy(): void {
    clearInterval(this.timer);
  }

  private async load(base: string): Promise<void> {
    try {
      const r = await fetch(`${base}/api/kpis?horas=24&min_mag=4`, { cache: 'no-store', signal: AbortSignal.timeout(15_000) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      this.data.set((await r.json()) as KpiResponse);
      this.error.set(null);
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : 'error');
    }
  }

  fmt(value: number | null, digits: number): string {
    return value === null ? 'ND' : value.toLocaleString('es-ES', { maximumFractionDigits: digits, minimumFractionDigits: 0 });
  }
  icon(s: Status): string { return STATUS[s].icon; }
  text(s: Status): string { return STATUS[s].text; }
}
