import { bootstrapApplication } from '@angular/platform-browser';
import { AdminComponent } from './app/admin.component';
import { AppComponent } from './app/app.component';

// Dos páginas: el panel público (/) y la administración (/admin). nginx sirve index.html en ambas.
const admin = window.location.pathname.replace(/\/+$/, '') === '/admin';
bootstrapApplication(admin ? AdminComponent : AppComponent).catch(console.error);
