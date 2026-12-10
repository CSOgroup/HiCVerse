import { Component, AfterViewInit, ElementRef, inject } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { SiteConfigService } from '../../services/site-config.service';

@Component({
  selector: 'app-about',
  standalone: true,
  imports: [RouterLink],
  templateUrl: './about.html',
  styleUrl: './about.css'
})
export class About implements AfterViewInit {

  readonly currentYear = new Date().getFullYear();

  /** Download embargo: one line under 'Downloadable content' when it is on. */
  readonly site = inject(SiteConfigService);
  private route = inject(ActivatedRoute);
  private host = inject(ElementRef<HTMLElement>);

  ngAfterViewInit(): void {
    // /about#metadata-roadmap is still linked from elsewhere and named in a comment in
    // app.config.ts, so the anchor keeps working. The section it lands on is now a
    // pointer to Collection, where the schema lives — an anchor that silently resolves
    // to nothing is worse than one that explains where the thing went.
    if (this.route.snapshot.fragment === 'metadata-roadmap') {
      setTimeout(() => {
        this.host.nativeElement
          .querySelector('#metadata-roadmap')
          ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 60);
    }
  }
}
