import { ChangeDetectionStrategy, Component, OnInit, computed, signal } from '@angular/core';
import { ChartInfo } from './featured-chart.component';

interface Proposal extends ChartInfo { created_at: string; latency_ms: number }
interface HistoryItem {
  id: number;
  created_at: string;
  prompt: string;
  title: string;
  subtitle: string;
  model: string | null;
  latency_ms: number | null;
  published_at: string | null;
  current: boolean;
}

const SUGGESTIONS = [
  'Terremotos por hora en las últimas 24 horas',
  'Evolución diaria de la última semana en líneas, solo M ≥ 4',
  'Los 10 países con más terremotos esta semana',
  'Compara las últimas 24 horas con el mismo día del año pasado',
  'Mapa de calor de día de la semana contra hora del día este mes',
  'El 17 de julio de 2025 por horas, solo Europa',
];

/** Panel de administración: inicio de sesión y gráfica configurable con IA. */
@Component({
  selector: 'app-root',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="admin">
      <header class="topbar">
        <div>
          <h1>Administración · Gráfica destacada</h1>
          <p class="sub"><a href="/">← Volver al panel público</a></p>
        </div>
        @if (user(); as u) {
          <div class="who"><span>{{ u }}</span><button type="button" class="ghost" (click)="logout()">Cerrar sesión</button></div>
        }
      </header>

      @if (checking()) {
        <p class="muted">Comprobando sesión…</p>
      } @else if (!user()) {
        <form class="card login" (submit)="login($event)" data-testid="login-form">
          <h2>Iniciar sesión</h2>
          <label>Correo<input name="email" type="email" autocomplete="username" required [value]="email()" (input)="email.set($any($event.target).value)" /></label>
          <label>Contraseña<input name="password" type="password" autocomplete="current-password" required [value]="password()" (input)="password.set($any($event.target).value)" /></label>
          @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
          <button type="submit" [disabled]="busy()">{{ busy() ? 'Entrando…' : 'Entrar' }}</button>
        </form>
      } @else {
        <main class="grid">
          <section class="card">
            <h2>1 · Describe la gráfica</h2>
            <p class="muted">La IA (modelo local en una EC2 privada) solo puede elegir entre tipos de gráfica, datos y filtros predefinidos. No escribe en la base de datos ni puede poner textos en el panel.</p>
            <textarea rows="4" maxlength="500" placeholder="Ej.: quiero ver los terremotos por día de la última semana en líneas, comparados con 2025"
              [value]="prompt()" (input)="prompt.set($any($event.target).value)" data-testid="prompt"></textarea>
            <div class="row">
              <span class="muted">{{ prompt().length }}/500</span>
              <button type="button" (click)="propose()" [disabled]="busy() || !prompt().trim()" data-testid="propose">{{ busy() ? 'La IA está pensando…' : 'Generar vista previa' }}</button>
            </div>
            <div class="chips">
              @for (s of suggestions; track s) { <button type="button" class="chip" (click)="prompt.set(s)">{{ s }}</button> }
            </div>
            @if (busy()) { <p class="muted">Se ejecuta en CPU: puede tardar entre 20 segundos y 2 minutos.</p> }
            @if (error()) { <p class="err" role="alert">{{ error() }}</p> }
          </section>

          <section class="card">
            <h2>2 · Vista previa</h2>
            @if (proposal(); as p) {
              <p class="title">{{ p.title }}</p>
              <p class="muted">{{ p.subtitle }} · generada en {{ (p.latency_ms / 1000).toFixed(1) }} s</p>
              <img [src]="previewSrc()" [alt]="p.title" data-testid="preview" />
              <details><summary>Especificación validada</summary><pre>{{ json(p.spec) }}</pre></details>
              <div class="row end">
                <button type="button" (click)="publish(p.version!)" [disabled]="busy()" data-testid="publish">Publicar en el panel</button>
              </div>
            } @else {
              <p class="muted">Aquí aparecerá la gráfica propuesta antes de publicarla.</p>
            }
          </section>

          <section class="card wide">
            <h2>Publicada ahora</h2>
            @if (published(); as c) {
              <p class="muted">{{ c.title }} · {{ c.subtitle }}</p>
              <img [src]="publicSrc()" [alt]="c.title" />
            }
          </section>

          <section class="card wide">
            <h2>Historial</h2>
            @if (history().length === 0) { <p class="muted">Todavía no hay versiones.</p> }
            <table>
              <thead><tr><th>#</th><th>Creada (UTC)</th><th>Petición</th><th>Gráfica</th><th></th></tr></thead>
              <tbody>
                @for (h of history(); track h.id) {
                  <tr [class.current]="h.current">
                    <td>{{ h.id }}</td>
                    <td>{{ h.created_at.slice(0, 16).replace('T', ' ') }}</td>
                    <td class="prompt">{{ h.prompt }}</td>
                    <td>{{ h.title }}<br /><span class="muted">{{ h.subtitle }}</span></td>
                    <td class="actions">
                      @if (h.current) { <span class="badge">Publicada</span> }
                      @else { <button type="button" class="ghost" (click)="publish(h.id)" [disabled]="busy()">{{ h.published_at ? 'Restaurar' : 'Publicar' }}</button> }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </section>
        </main>
      }
    </div>
  `,
  styles: [
    `
      .admin { max-width: 1280px; margin: 0 auto; padding: 1rem; color: var(--text); }
      .topbar { display: flex; justify-content: space-between; align-items: center; gap: 1rem; margin-bottom: 1rem; }
      h1 { margin: 0; font-size: 1.3rem; }
      h2 { margin: 0 0 0.6rem; font-size: 1rem; }
      .sub { margin: 0.2rem 0 0; font-size: 0.85rem; }
      a { color: var(--accent); }
      .who { display: flex; gap: 0.6rem; align-items: center; font-size: 0.9rem; color: var(--muted); }
      .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1rem; box-shadow: var(--shadow); }
      .login { max-width: 380px; margin: 3rem auto; display: grid; gap: 0.8rem; }
      label { display: grid; gap: 0.3rem; font-size: 0.85rem; color: var(--muted); }
      input, textarea { font: inherit; padding: 0.55rem 0.65rem; border: 1px solid var(--border); border-radius: 8px; background: var(--surface-2); color: var(--text); }
      textarea { width: 100%; box-sizing: border-box; resize: vertical; }
      button { font: inherit; padding: 0.5rem 0.9rem; border-radius: 8px; border: 1px solid var(--accent); background: var(--accent); color: #fff; cursor: pointer; }
      button:disabled { opacity: 0.55; cursor: progress; }
      button.ghost { background: transparent; color: var(--accent); }
      .grid { display: grid; grid-template-columns: 1fr 1.4fr; gap: 1rem; }
      .wide { grid-column: 1 / -1; }
      @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
      .row { display: flex; justify-content: space-between; align-items: center; margin-top: 0.6rem; gap: 0.5rem; }
      .row.end { justify-content: flex-end; }
      .chips { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.8rem; }
      .chip { background: var(--accent-soft); color: var(--text); border-color: transparent; font-size: 0.8rem; padding: 0.3rem 0.6rem; }
      .muted { color: var(--muted); font-size: 0.85rem; }
      .err { color: var(--bad); margin: 0.6rem 0 0; }
      .title { margin: 0; font-weight: 700; }
      img { display: block; width: 100%; height: auto; border-radius: 8px; margin-top: 0.6rem; background: #fff; }
      pre { font-size: 0.8rem; background: var(--surface-2); padding: 0.6rem; border-radius: 8px; overflow: auto; }
      details { margin-top: 0.6rem; font-size: 0.85rem; }
      table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
      th, td { text-align: left; padding: 0.45rem; border-bottom: 1px solid var(--border); vertical-align: top; }
      tr.current { background: var(--accent-soft); }
      .prompt { max-width: 340px; }
      .actions { text-align: right; white-space: nowrap; }
      .badge { font-size: 0.75rem; font-weight: 700; color: var(--ok); }
    `,
  ],
})
export class AdminComponent implements OnInit {
  readonly suggestions = SUGGESTIONS;
  readonly apiUrl = signal('');
  readonly checking = signal(true);
  readonly user = signal<string | null>(null);
  readonly email = signal('');
  readonly password = signal('');
  readonly prompt = signal('');
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly proposal = signal<Proposal | null>(null);
  readonly published = signal<ChartInfo | null>(null);
  readonly history = signal<HistoryItem[]>([]);
  private readonly bust = signal(Date.now());

  readonly previewSrc = computed(() => {
    const p = this.proposal();
    return p ? `${this.apiUrl()}/api/admin/grafica/${p.version}.png?t=${this.bust()}` : '';
  });
  readonly publicSrc = computed(() => `${this.apiUrl()}/api/grafica.png?v=${this.published()?.version ?? 0}&t=${this.bust()}`);

  async ngOnInit(): Promise<void> {
    document.documentElement.setAttribute('data-theme', 'light');
    try {
      const cfg = (await (await fetch('config.json', { cache: 'no-store' })).json()) as { apiUrl?: string };
      this.apiUrl.set((cfg.apiUrl ?? '').replace(/\/$/, ''));
    } catch {
      this.apiUrl.set('');
    }
    try {
      const me = await this.call<{ user: string }>('GET', '/api/admin/sesion');
      this.user.set(me.user);
      await this.refresh();
    } catch {
      this.user.set(null);
    } finally {
      this.checking.set(false);
    }
  }

  json(value: unknown): string {
    return JSON.stringify(value, null, 2);
  }

  async login(event: Event): Promise<void> {
    event.preventDefault();
    await this.run(async () => {
      const r = await this.call<{ user: string }>('POST', '/api/admin/login', { email: this.email(), password: this.password() });
      this.password.set('');
      this.user.set(r.user);
      await this.refresh();
    });
  }

  async logout(): Promise<void> {
    await this.run(async () => {
      await this.call('POST', '/api/admin/logout');
      this.user.set(null);
      this.proposal.set(null);
    });
  }

  async propose(): Promise<void> {
    await this.run(async () => {
      this.proposal.set(null);
      const p = await this.call<Proposal>('POST', '/api/admin/grafica/propuestas', { prompt: this.prompt().trim() }, 300_000);
      this.bust.set(Date.now());
      this.proposal.set(p);
      await this.loadHistory();
    });
  }

  async publish(id: number): Promise<void> {
    await this.run(async () => {
      await this.call('POST', `/api/admin/grafica/${id}/publicar`);
      this.bust.set(Date.now());
      await this.refresh();
    });
  }

  private async refresh(): Promise<void> {
    this.published.set(await this.call<ChartInfo>('GET', '/api/grafica'));
    await this.loadHistory();
  }

  private async loadHistory(): Promise<void> {
    const h = await this.call<{ items: HistoryItem[] }>('GET', '/api/admin/grafica/historial');
    this.history.set(h.items);
  }

  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await action();
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : 'Error desconocido');
    } finally {
      this.busy.set(false);
    }
  }

  private async call<T = unknown>(method: 'GET' | 'POST', path: string, body?: unknown, timeoutMs = 20_000): Promise<T> {
    const response = await fetch(`${this.apiUrl()}${path}`, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'X-Requested-With': 'panel', ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status === 401 && path !== '/api/admin/login') {
      this.user.set(null);
    }
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const data = (await response.json()) as { detail?: unknown };
        if (typeof data.detail === 'string') detail = data.detail;
      } catch { /* respuesta sin JSON */ }
      throw new Error(detail);
    }
    return (await response.json()) as T;
  }
}
