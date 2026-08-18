import { Component,
  Input,
  ElementRef,
  ViewChild,
  AfterViewInit,
  OnChanges,
  OnDestroy,
  signal,
  SimpleChanges, ChangeDetectionStrategy } from '@angular/core';

declare var hglib: any;

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-higlass-embed',
  standalone: true,
  template: `
    @if (error()) {
      <div class="hg-error" role="alert">
        <strong>The contact map could not be displayed.</strong>
        <p>{{ error() }}</p>
        <p class="hg-error__hint">
          The data itself is fine — this is a problem loading the viewer in your
          browser. The browser console has the full error.
        </p>
      </div>
    }
    <div #hgc [style.display]="error() ? 'none' : 'block'"
         style="width:100%;height:100%;"></div>
  `,
  styles: [`
    :host { display: block; width: 100%; height: 100%; }
    .hg-error {
      padding: 20px 24px;
      border: 1px solid #7f1d1d;
      border-radius: 8px;
      background: rgba(127, 29, 29, 0.15);
      color: #fca5a5;
    }
    .hg-error strong { display: block; margin-bottom: 8px; color: #fecaca; }
    .hg-error p { margin: 4px 0; font-size: 0.9rem; }
    .hg-error__hint { color: #f87171; opacity: 0.85; }
  `],
})
export class HiglassEmbedComponent implements AfterViewInit, OnChanges, OnDestroy {
  @Input() viewconf: object | null = null;
  @ViewChild('hgc') containerRef!: ElementRef<HTMLDivElement>;

  /** Non-null once the viewer has failed; rendered in place of the canvas.
   *
   * This exists because the failure mode it reports actually happened in production
   * and cost a full day to find: the CSP was missing 'unsafe-eval', pixi threw during
   * renderer construction, and the only trace was a console line nobody was looking
   * at. The page showed an empty box that looked like a slow load. Anything that stops
   * the viewer from mounting has to say so on the page.
   */
  readonly error = signal<string | null>(null);

  private api: any = null;
  private ready = false;

  ngAfterViewInit() {
    this.ready = true;
    if (this.viewconf) this.mount();
  }

  ngOnChanges(changes: SimpleChanges) {
    if (!changes['viewconf'] || !this.ready || !this.viewconf) return;
    if (this.api) {
      // setViewConfig reaches deep into pixi and React and can throw on a viewconf the
      // tile server will not serve. Left uncaught it escapes through change detection,
      // which is not a failure the rest of the page should have to survive.
      try {
        this.api.setViewConfig(this.viewconf);
      } catch (err) {
        this.fail(err);
      }
    } else {
      this.mount();
    }
  }

  /** Animate the view to a genomic window, in cumulative genome coordinates.
   *
   * Exposed rather than having callers rebuild the viewconf: setViewConfig would
   * regenerate every track uid and discard the colour scale and any track tweaks
   * the user made. Fine for a full reset, wrong for "show me a different region".
   *
   * No-ops before the viewer has mounted, so an early call is harmless.
   */
  zoomTo(viewUid: string, x: [number, number], y: [number, number], ms = 500): void {
    try {
      this.api?.zoomTo(viewUid, x[0], x[1], y[0], y[1], ms);
    } catch (err) {
      // A failed pan is not worth blanking the map over — the view simply stays put.
      console.error('HiGlass zoomTo failed', err);
    }
  }

  private mount() {
    if (typeof hglib === 'undefined') {
      this.fail('The HiGlass library did not load. If an ad or script blocker is ' +
                'active, allowing unpkg.com for this site should fix it.');
      return;
    }
    if (typeof hglib.viewer !== 'function') {
      this.fail('The HiGlass library loaded but is missing its viewer entry point, ' +
                'which usually means a partial or mismatched script.');
      return;
    }
    // hglib.viewer builds a pixi renderer synchronously, and pixi throws outright when
    // the page's CSP forbids unsafe-eval. Uncaught, that exception propagates out of
    // ngAfterViewInit into change detection and can leave the router unable to paint a
    // subsequent navigation — the nav bar appears dead rather than the viewer.
    try {
      this.api = hglib.viewer(
        this.containerRef.nativeElement,
        this.viewconf,
        { bounded: true }
      );
      this.error.set(null);
    } catch (err) {
      this.api = null;
      this.fail(err);
    }
  }

  private fail(err: unknown) {
    const msg = typeof err === 'string'
      ? err
      : (err instanceof Error ? err.message : 'Unknown error.');
    console.error('HiGlass viewer failed to mount:', err);
    this.error.set(msg);
  }

  ngOnDestroy() {
    // `?.destroy?.()` guards a *missing* destroy, not a *throwing* one, and HiGlass
    // does throw here while tearing down pixi and React — particularly after a failed
    // mount, when api is half-built. An exception in ngOnDestroy aborts the router's
    // navigation, so leaving the viewer strands you on the page you tried to leave.
    try {
      this.api?.destroy?.();
    } catch (err) {
      console.error('HiGlass teardown failed (navigation continues):', err);
    }
    this.api = null;
  }
}
