import { Component, signal } from '@angular/core';
import {
  RouterOutlet,
  RouterLink,
  RouterLinkActive,
  Router,
  NavigationEnd,
  ActivatedRoute,
} from '@angular/router';
import { filter } from 'rxjs/operators';
import { environment } from '../environments/environment';
import { ThemeService } from './services/theme.service';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './app.html',
  styleUrl: './app.css'
})
export class App {
  protected readonly title = signal('atlas-ang');
  higlassUrl = environment.higlassUrl;

  // Data/tool routes flag `data: { wide: true }`; this drives a wider page shell so
  // heatmaps / matrices / browsers use more horizontal space (text pages stay narrow).
  readonly wide = signal(false);

  constructor(
    private router: Router,
    private route: ActivatedRoute,
    readonly theme: ThemeService,
  ) {
    this.router.events
      .pipe(filter((e) => e instanceof NavigationEnd))
      .subscribe(() => {
        let r = this.route;
        while (r.firstChild) r = r.firstChild;
        this.wide.set(!!r.snapshot.data['wide']);
      });
  }
}
