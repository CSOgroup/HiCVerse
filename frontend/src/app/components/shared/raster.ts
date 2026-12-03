import { Selection } from 'd3';

/**
 * Paint a grid of cells into one bitmap and place it in the SVG as a single <image>.
 *
 * The heatmaps used to draw one SVG <rect> per cell: a 1.8 Mb comparison at 10 kb is ~16k
 * pixels per group (~50k elements with the diff view), and a promoter heatmap of 600
 * samples x 201 bins is ~120k, each with its own listeners. Building and laying out that
 * many DOM nodes froze the page for seconds on every redraw (palette, slider, sort).
 * One canvas pass is milliseconds, and the result is still part of the SVG, so axes,
 * labels, scaling via viewBox and the SVG export keep working (the image is a data URI).
 *
 * `cols` x `rows` is the grid; each cell is `cellPx` canvas pixels (> 1 only where a cell
 * needs internal detail, such as stripes). The image is stretched to `width` x `height`
 * in SVG units with nearest-neighbour scaling, so cell edges stay sharp.
 */
export function rasterImage(
  parent: Selection<SVGGElement, unknown, null, undefined>,
  cols: number, rows: number, cellPx: number,
  width: number, height: number,
  paint: (ctx: CanvasRenderingContext2D, cellPx: number) => void,
): void {
  if (cols <= 0 || rows <= 0) return;
  const canvas = document.createElement('canvas');
  canvas.width = cols * cellPx;
  canvas.height = rows * cellPx;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.imageSmoothingEnabled = false;
  paint(ctx, cellPx);
  parent.append('image')
    .attr('x', 0).attr('y', 0)
    .attr('width', width).attr('height', height)
    .attr('preserveAspectRatio', 'none')
    .style('image-rendering', 'pixelated')
    .attr('href', canvas.toDataURL('image/png'));
}

/** A diagonal-stripe fill (base colour with a stripe colour), for cells whose meaning is
 *  not a value on the colour scale. Drawn per cell, so it needs cellPx >= 4. */
export function stripeFill(ctx: CanvasRenderingContext2D, base: string, stripe: string): CanvasPattern | string {
  const tile = document.createElement('canvas');
  tile.width = 4; tile.height = 4;
  const t = tile.getContext('2d');
  if (!t) return base;
  t.fillStyle = base; t.fillRect(0, 0, 4, 4);
  t.fillStyle = stripe;
  for (let k = 0; k < 4; k++) { t.fillRect(k, 3 - k, 1, 1); t.fillRect((k + 2) % 4, 3 - k, 1, 1); }
  return ctx.createPattern(tile, 'repeat') ?? base;
}
