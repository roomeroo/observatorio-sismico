import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { ApiService, EVENTS_LIMIT, iso, num } from './api.service';
import { Bar, BarChartComponent } from './bar-chart.component';
import { EventsTableComponent } from './events-table.component';
import { FeaturedChartComponent } from './featured-chart.component';
import { KpiStripComponent } from './kpi-strip.component';
import { QuakeMapComponent } from './quake-map.component';
import { Mode, Range } from './query';

interface Option { value: string; label: string }

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [QuakeMapComponent, BarChartComponent, EventsTableComponent, KpiStripComponent, FeaturedChartComponent],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit, OnDestroy {
  readonly api = inject(ApiService);
  readonly iso = iso;
  readonly num = num;
  readonly filters = this.api.filters;
  readonly snapshot = this.api.snapshot;
  readonly eventsLimit = EVENTS_LIMIT;
  readonly countries = signal<Option[]>([]);
  readonly subregions = signal<string[]>([]);
  readonly now = signal(Date.now());
  private clock?: ReturnType<typeof setInterval>;

  readonly isReplay = computed(() => this.filters().mode === 'replay');
  readonly hourlyBars = computed<Bar[]>(() =>
    (this.snapshot()?.stats.hourly ?? []).map((h) => ({ label: h.hour_utc.slice(5, 13).replace('T', ' ') + ':00', value: h.count })),
  );
  readonly countryBars = computed<Bar[]>(() =>
    (this.snapshot()?.stats.by_country ?? []).slice(0, 12).map((c) => ({ label: c.country, value: c.count, missing: !c.country_id })),
  );
  readonly subregionBars = computed<Bar[]>(() =>
    (this.snapshot()?.stats.by_subregion ?? []).slice(0, 10).map((s) => ({ label: s.subregion, value: s.count, missing: s.subregion === 'Sin país asignado' })),
  );
  readonly magnitudeBars = computed<Bar[]>(() => {
    const m = this.snapshot()?.stats.magnitude;
    return m ? [...m.bins.map((b) => ({ label: b.label, value: b.count })), { label: 'ND', value: m.missing, missing: true }] : [];
  });
  readonly depthBars = computed<Bar[]>(() => {
    const d = this.snapshot()?.stats.depth;
    return d ? [...d.bins.map((b) => ({ label: b.label, value: b.count })), { label: 'ND', value: d.missing, missing: true }] : [];
  });
  readonly truncated = computed(() => {
    return this.snapshot()?.events.metadata.truncated ?? false;
  });
  readonly ratioText = computed(() => {
    const c = this.snapshot()?.stats.comparison;
    if (!c) return 'ND';
    return c.ratio === null ? 'ND' : `${c.ratio.toFixed(2)}×`;
  });

  /** Event selected from the map or the table (they stay linked). */
  readonly selectedId = signal<string | null>(null);
  readonly selectedFeature = computed(() => {
    const id = this.selectedId();
    return id ? (this.snapshot()?.events.features.find((f) => String(f.id) === id) ?? null) : null;
  });
  readonly theme = signal<'light' | 'dark'>('light');
  readonly health = computed<'ok' | 'warn' | 'bad'>(() => {
    if (this.api.failure() || this.api.configError()) return 'bad';
    if (!this.snapshot()) return 'warn';
    return this.api.ingestionOld() ? 'warn' : 'ok';
  });
  readonly healthLabel = computed(() => ({ ok: 'Operativo', warn: this.snapshot() ? 'Datos desactualizados' : 'Conectando', bad: 'Sin conexión' })[this.health()]);
  /** Widths (%) for the "last 24 h vs 2025 daily mean" comparison bars. */
  readonly comparison = computed(() => {
    const c = this.snapshot()?.stats.comparison;
    if (!c) return null;
    const max = Math.max(c.last_24h_count, c.historical_daily_mean, 1);
    return { last: (c.last_24h_count / max) * 100, mean: (c.historical_daily_mean / max) * 100 };
  });
  readonly chartTab = signal<'time' | 'place' | 'dist'>('time');

  async ngOnInit(): Promise<void> {
    this.initTheme();
    this.clock = setInterval(() => this.now.set(Date.now()), 15_000);
    void this.loadCatalog();
    await this.api.start();
  }

  ngOnDestroy(): void {
    clearInterval(this.clock);
  }

  private async loadCatalog(): Promise<void> {
    try {
      const response = await fetch('datos/paises.geojson');
      const data = (await response.json()) as { features: { properties: Record<string, string> }[] };
      const byId = new Map<string, string>();
      const subs = new Set<string>();
      for (const f of data.features) {
        byId.set(f.properties['ADM0_A3'], f.properties['NAME_ES'] ?? f.properties['ADMIN']);
        if (f.properties['SUBREGION']) subs.add(f.properties['SUBREGION']);
      }
      this.countries.set([...byId].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label, 'es')));
      this.subregions.set([...subs].sort());
    } catch {
      /* the selectors simply stay with their fixed options */
    }
  }

  onMode(value: string): void { this.api.setFilters({ mode: value as Mode }); }
  onRange(value: string): void { this.api.setFilters({ range: value as Range }); }
  onStart(value: string): void { this.api.setFilters({ start: value }); }
  onEnd(value: string): void { this.api.setFilters({ end: value }); }
  onMinMag(value: string): void {
    const n = value.trim() === '' ? null : Number(value);
    this.api.setFilters({ minMag: n !== null && Number.isFinite(n) ? n : null });
  }
  onCountry(value: string): void { this.api.setFilters({ country: value }); }
  onSubregion(value: string): void { this.api.setFilters({ subregion: value }); }
  resetFilters(): void {
    this.api.setFilters({ range: '24h', start: '', end: '', minMag: null, country: '', subregion: '' });
  }
  retry(): void { this.api.retryNow(); }
  onSelect(id: string): void { this.selectedId.set(id); }

  private initTheme(): void {
    let saved: string | null = null;
    try { saved = localStorage.getItem('theme'); } catch { /* storage may be blocked */ }
    const dark = saved ? saved === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches;
    this.applyTheme(dark ? 'dark' : 'light');
  }
  toggleTheme(): void {
    const next = this.theme() === 'dark' ? 'light' : 'dark';
    this.applyTheme(next);
    try { localStorage.setItem('theme', next); } catch { /* ignore */ }
  }
  private applyTheme(t: 'light' | 'dark'): void {
    this.theme.set(t);
    document.documentElement.setAttribute('data-theme', t);
  }
}
