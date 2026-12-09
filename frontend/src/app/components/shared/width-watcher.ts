import { DestroyRef, inject } from '@angular/core';

/**
 * Redraw a chart when its container's width changes, at most once per animation frame.
 *
 * Replaces `@HostListener('window:resize')` handlers that rebuilt whole charts on every resize event
 * (dozens per second while dragging a window edge, including height-only changes), and gives a width
 * to charts that measured once and never again (they overflowed or left a gap after a resize or a
 * phone rotation). A ResizeObserver also sees container changes that are not window resizes, such
 * as a side panel collapsing.
 *
 * Create it in a field initializer (it needs the injection context for DestroyRef) and call
 * `observe(el)` once the element exists, e.g. in ngAfterViewInit. The first observation only
 * records the width: the component draws itself on init.
 */
export class WidthWatcher {
  private ro: ResizeObserver | null = null;
  private frame = 0;
  private last = -1;

  constructor(private readonly onWidthChange: () => void) {
    inject(DestroyRef).onDestroy(() => this.disconnect());
  }

  observe(el: HTMLElement | undefined | null): void {
    if (!el || this.ro || typeof ResizeObserver === 'undefined') return;
    this.ro = new ResizeObserver(entries => {
      const w = Math.round(entries[entries.length - 1].contentRect.width);
      if (this.last < 0) { this.last = w; return; }
      if (w === this.last || w === 0) return;          // height-only change, or hidden
      this.last = w;
      if (!this.frame) {
        this.frame = requestAnimationFrame(() => { this.frame = 0; this.onWidthChange(); });
      }
    });
    this.ro.observe(el);
  }

  disconnect(): void {
    this.ro?.disconnect();
    this.ro = null;
    if (this.frame) cancelAnimationFrame(this.frame);
    this.frame = 0;
  }
}
