import { Routes } from '@angular/router';
import { Home } from './pages/home/home';
import { About } from './pages/about/about';
import { Browse } from './pages/browse/browse';
import { ChromapiComponent } from './pages/chromapi/chromapi';
import { Stats } from './pages/stats/stats';

export const routes: Routes = [
    { path: '', component: Home },
  { path: 'about', component: About },
  { path: 'browse', component: Browse },
  { path: 'stats', component: Stats },
  { path: 'chromapi', component: ChromapiComponent },
];
