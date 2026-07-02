import { Routes } from '@angular/router';
import { Home } from './pages/home/home';
import { About } from './pages/about/about';
import { Browse } from './pages/browse/browse';
import { IgvView } from './pages/igv-view/igv-view';
import { PromoterProfileComponent } from './pages/visualization/visualization';
import { ChromapiComponent } from './pages/chromapi/chromapi';
import { HiglassViewer } from './pages/higlass-viewer/higlass-viewer';

export const routes: Routes = [
    { path: '', component: Home },
    { path: 'about', component: About },
    { path: 'collection', component: Browse },
    { path: 'browse', redirectTo: 'collection', pathMatch: 'full' },
    { path: 'igv-view', component : IgvView },
    { path: 'chromapi', component: ChromapiComponent },
    { path: 'visualization', component: PromoterProfileComponent },
    { path: 'hic-viewer', component: HiglassViewer },
];
