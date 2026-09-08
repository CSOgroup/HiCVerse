import { setPaletteRoot } from './theme-colors';

/**
 * Download a chart as a standalone SVG, always on a white ground.
 *
 * The charts are pure SVG, so serialising them is easy; producing a file that
 * still *looks* like the chart is not, because the styling arrives by two routes
 * and a naive XMLSerializer call gets both wrong:
 *
 *   1. Presentation attributes written by d3 — .attr('fill', this.TC.text) —
 *      already resolved to a concrete colour for whichever theme was on screen.
 *      Exporting from dark mode would bake white text into the file.
 *   2. CSS rules on classes — `.axis text { fill: var(--text-2) }`. A detached
 *      SVG has neither the stylesheet nor the custom properties, so these come
 *      out unstyled.
 *
 * Route 1 is handled by repainting with the palette pointed at an off-screen
 * `.theme-day` container. Route 2 by mounting the *clone* inside that same
 * container and freezing getComputedStyle values inline — computed styles only
 * resolve for a mounted element, and mounting it under .theme-day is what makes
 * var(--text-2) resolve to the light value rather than the dark one.
 *
 * Everything runs synchronously, so the browser paints once and the chart on
 * screen never visibly flickers.
 */

/** Properties worth freezing. Anything not here is either irrelevant to a static
 *  figure or actively harmful to inline (display/visibility flatten layout). */
const STYLE_PROPS = [
  'fill', 'fill-opacity', 'fill-rule',
  'stroke', 'stroke-width', 'stroke-opacity', 'stroke-dasharray',
  'stroke-linecap', 'stroke-linejoin',
  'opacity',
  'font-family', 'font-size', 'font-weight', 'font-style',
  'text-anchor', 'dominant-baseline', 'letter-spacing',
  'paint-order',
];

function inlineStyles(src: Element, dst: Element, parentComputed: CSSStyleDeclaration | null) {
  const cs = getComputedStyle(src);
  const decl: string[] = [];
  for (const prop of STYLE_PROPS) {
    const v = cs.getPropertyValue(prop);
    if (!v) continue;
    // SVG paint and font properties inherit, so writing a value identical to the
    // parent's is pure noise. On the promoter heatmap that is ~60k cells worth of
    // it, which is the difference between a usable file and a 40 MB one.
    if (parentComputed && parentComputed.getPropertyValue(prop) === v) continue;
    decl.push(`${prop}:${v}`);
  }
  if (decl.length) {
    const existing = dst.getAttribute('style');
    dst.setAttribute('style', existing ? `${existing};${decl.join(';')}` : decl.join(';'));
  }
  const sKids = Array.from(src.children);
  const dKids = Array.from(dst.children);
  for (let i = 0; i < sKids.length; i++) {
    if (dKids[i]) inlineStyles(sKids[i], dKids[i], cs);
  }
}

function triggerDownload(blob: Blob, filename: string) {
  // Same pattern as the manifest download in pages/browse/browse.ts — same-origin,
  // so the `download` attribute is honoured.
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  window.URL.revokeObjectURL(url);
}

/** Strip characters that make for awkward filenames, keep it recognisable. */
export function safeFilename(parts: (string | number | null | undefined)[]): string {
  const stem = parts
    .filter((p) => p !== null && p !== undefined && `${p}`.length > 0)
    .join('_')
    .replace(/[^\w.\-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-|-$/g, '');
  return `${stem || 'hicverse-figure'}.svg`;
}

/**
 * @param container the element the chart draws into (draw() replaces its contents,
 *                  so the <svg> is looked up again after the repaint)
 * @param filename  including the .svg extension
 * @param redraw    the component's own draw(), called twice: once to paint in day
 *                  colours, once to restore
 */
export function exportChartSvg(container: HTMLElement, filename: string, redraw: () => void): void {
  const holder = document.createElement('div');
  holder.className = 'theme-day';
  holder.setAttribute(
    'style',
    'position:fixed;left:-99999px;top:0;width:1200px;height:0;overflow:hidden;pointer-events:none',
  );
  document.body.appendChild(holder);

  try {
    setPaletteRoot(holder);
    redraw();

    const svg = container.querySelector('svg');
    if (!svg) return;

    const rect = svg.getBoundingClientRect();
    const width = Math.max(1, Math.round(rect.width || svg.clientWidth));
    const height = Math.max(1, Math.round(rect.height || svg.clientHeight));

    const clone = svg.cloneNode(true) as SVGSVGElement;
    holder.appendChild(clone);
    inlineStyles(svg, clone, null);
    holder.removeChild(clone);

    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    clone.setAttribute('xmlns:xlink', 'http://www.w3.org/1999/xlink');
    clone.setAttribute('width', `${width}`);
    clone.setAttribute('height', `${height}`);
    if (!clone.getAttribute('viewBox')) {
      clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
    }

    // An SVG has no background of its own; without this the figure lands on
    // whatever the destination happens to be, and dark text on a dark slide is
    // the same problem in a new place.
    const bg = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    bg.setAttribute('x', '0');
    bg.setAttribute('y', '0');
    bg.setAttribute('width', '100%');
    bg.setAttribute('height', '100%');
    bg.setAttribute('fill', '#ffffff');
    clone.insertBefore(bg, clone.firstChild);

    const xml = new XMLSerializer().serializeToString(clone);
    triggerDownload(
      new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n', xml], {
        type: 'image/svg+xml;charset=utf-8',
      }),
      filename,
    );
  } finally {
    // Always restore, even if serialisation threw: leaving the palette pinned to
    // day would silently repaint every chart light on its next redraw.
    setPaletteRoot(null);
    holder.remove();
    redraw();
  }
}
