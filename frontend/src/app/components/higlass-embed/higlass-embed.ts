import { Component,
  Input,
  ElementRef,
  ViewChild,
  AfterViewInit,
  OnChanges,
  OnDestroy,
  SimpleChanges, ChangeDetectionStrategy } from '@angular/core';

declare var hglib: any;

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  selector: 'app-higlass-embed',
  standalone: true,
  template: `<div #hgc style="width:100%;height:100%;"></div>`,
  styles: [':host { display: block; width: 100%; height: 100%; }'],
})
export class HiglassEmbedComponent implements AfterViewInit, OnChanges, OnDestroy {
  @Input() viewconf: object | null = null;
  @ViewChild('hgc') containerRef!: ElementRef<HTMLDivElement>;

  private api: any = null;
  private ready = false;

  ngAfterViewInit() {
    this.ready = true;
    if (this.viewconf) this.mount();
  }

  ngOnChanges(changes: SimpleChanges) {
    if (!changes['viewconf'] || !this.ready || !this.viewconf) return;
    if (this.api) {
      this.api.setViewConfig(this.viewconf);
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
    this.api?.zoomTo(viewUid, x[0], x[1], y[0], y[1], ms);
  }

  private mount() {
    if (typeof hglib === 'undefined') {
      console.error('HiGlass (hglib) not loaded — check angular.json scripts');
      return;
    }
    if (typeof hglib.viewer !== 'function') {
      console.error('hglib.viewer not found.');
      console.error('Object.keys:', Object.keys(hglib));
      console.error('getOwnPropertyNames:', Object.getOwnPropertyNames(hglib));
      console.error('hglib itself:', hglib);
      return;
    }
    this.api = hglib.viewer(
      this.containerRef.nativeElement,
      this.viewconf,
      { bounded: true }
    );
  }

  ngOnDestroy() {
    this.api?.destroy?.();
    this.api = null;
  }
}
