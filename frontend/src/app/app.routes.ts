import { Routes } from '@angular/router';

// Routes are lazy-loaded: a visitor who only opens Home no longer downloads the
// genome browser, HiGlass embed and every D3 visualisation component up front.
export const routes: Routes = [
    { path: '', loadComponent: () => import('./pages/home/home').then(m => m.Home) },
    { path: 'about', loadComponent: () => import('./pages/about/about').then(m => m.About) },
    { path: 'collection', loadComponent: () => import('./pages/browse/browse').then(m => m.Browse) },

    // Visualize — hub page; the genome browsers are reached from its card gallery.
    {
        path: 'visualize',
        loadComponent: () =>
            import('./pages/visualization/visualization').then(m => m.PromoterProfileComponent),
    },
    {
        path: 'igv-view',
        loadComponent: () => import('./pages/igv-view/igv-view').then(m => m.IgvView),
    },
    {
        path: 'hic-viewer',
        loadComponent: () =>
            import('./pages/higlass-viewer/higlass-viewer').then(m => m.HiglassViewer),
    },

    // Query & Export — loop annotation + chromosome export.
    {
        path: 'query-export',
        loadComponent: () => import('./pages/chromapi/chromapi').then(m => m.ChromapiComponent),
    },

    // Legacy paths kept working.
    { path: 'browse', redirectTo: 'collection', pathMatch: 'full' },
    { path: 'visualization', redirectTo: 'visualize', pathMatch: 'full' },
    { path: 'chromapi', redirectTo: 'query-export', pathMatch: 'full' },
];
