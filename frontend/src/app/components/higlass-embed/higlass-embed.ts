import { Component,
  Input,
  ElementRef,
  ViewChild,
  AfterViewInit,
  OnChanges,
  OnDestroy,
  signal,
  SimpleChanges, ChangeDetectionStrategy } from '@angular/core';

import { loadHiglass } from '../shared/higlass-loader';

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
    <div #hgc class="hg-canvas" [style.display]="error() ? 'none' : 'block'"></div>
  `,
  styles: [`
    :host { display: block; width: 100%; height: 100%; }
    /* HiGlass is light in both site themes (see buildViewconf in higlass-viewer.ts),
       but it paints only its heatmap: the track strips around it are transparent. On
       the night page the dark showed through there, and the white boxes HiGlass draws
       behind every gene name, and the white halo round each coordinate label, turned
       into white bars and fuzzy text. Painting the canvas white is what makes those
       boxes and halos invisible, as they are in day mode. Not on :host -- the error
       box below is styled for the dark page. */
    .hg-canvas { width: 100%; height: 100%; background: #fff; }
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
  private loadingLib = false;
  private destroyed = false;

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

  /** Release the WebGL context this viewer holds, and drop its canvas.
   *
   * HiGlass 1.13's destroy() unmounts React and tears down pixi, but does not release
   * the WebGL context — pixi 5 leaves that to garbage collection, which may never come
   * while a listener still references the canvas. Browsers cap live contexts (Chrome at
   * about 16), and past the cap pixi's renderer constructor throws
   * "This browser does not support WebGL. Try using the canvas renderer".
   *
   * That is why the error looks like a browser problem and appears only after using the
   * page for a while: every remount — navigating away and back, or clearing and
   * reselecting a sample — took one more context and never gave it back. Nothing about
   * the browser changed; the tab simply ran out.
   *
   * WEBGL_lose_context is the only way to hand one back on demand.
   */
  private releaseWebGL(host: HTMLElement | undefined) {
    if (!host) return;
    host.querySelectorAll('canvas').forEach((canvas) => {
      for (const kind of ['webgl2', 'webgl', 'experimental-webgl']) {
        const gl = canvas.getContext(kind) as WebGLRenderingContext | null;
        if (!gl) continue;
        (gl.getExtension('WEBGL_lose_context') as any)?.loseContext();
        break;
      }
      canvas.width = 0;
      canvas.height = 0;
      canvas.remove();
    });
  }

  /** Load HiGlass on first use (it is no longer in index.html), then mount. If the viewconf
   *  changes while loading, the latest one is mounted; if the page is left first, nothing is. */
  private mount() {
    if (typeof hglib !== 'undefined') { this.mountNow(); return; }
    if (this.loadingLib) return;
    this.loadingLib = true;
    loadHiglass()
      .then(() => {
        this.loadingLib = false;
        if (!this.destroyed && !this.api && this.viewconf) this.mountNow();
      })
      .catch(() => {
        this.loadingLib = false;
        if (!this.destroyed) this.mountNow();   // reports the missing library on the page
      });
  }

  private mountNow() {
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
      // A failed construction can still have created a context before throwing, and a
      // half-built viewer is exactly the case someone retries — so give it back here
      // too, or each retry costs one more.
      this.releaseWebGL(this.containerRef?.nativeElement);
      this.fail(err);
    }
  }

  private fail(err: unknown) {
    let msg = typeof err === 'string'
      ? err
      : (err instanceof Error ? err.message : 'Unknown error.');
    // pixi reports an exhausted context pool with the same words it uses for a browser
    // that genuinely has no WebGL, which sends people to their graphics settings for a
    // problem that a reload fixes.
    if (/does not support WebGL/i.test(msg)) {
      msg = 'The viewer could not get a WebGL context. If the map worked earlier in ' +
            'this tab, reloading the page will free one. If it has never worked, ' +
            'WebGL is disabled or unavailable in this browser.';
    }
    console.error('HiGlass viewer failed to mount:', err);
    this.error.set(msg);
  }

  ngOnDestroy() {
    this.destroyed = true;
    // `?.destroy?.()` guards a *missing* destroy, not a *throwing* one, and HiGlass
    // does throw here while tearing down pixi and React — particularly after a failed
    // mount, when api is half-built. An exception in ngOnDestroy aborts the router's
    // navigation, so leaving the viewer strands you on the page you tried to leave.
    try {
      this.api?.destroy?.();
    } catch (err) {
      console.error('HiGlass teardown failed (navigation continues):', err);
    }
    // After destroy(), not instead of it: destroy() is what detaches the listeners still
    // holding the canvas. Outside the try because it must run even when destroy throws,
    // which is the case that leaks.
    this.releaseWebGL(this.containerRef?.nativeElement);
    this.api = null;
  }
}
