/**
 * HTML-escaping for values interpolated into d3 `.html()` tooltips.
 *
 * The D3 components build tooltip markup as template strings and hand it to
 * `selection.html()`, which parses it as HTML. Angular's own interpolation escapes,
 * but `.html()` bypasses Angular entirely — so any server-supplied string reaching one
 * of those templates is markup, not text.
 *
 * Most of the values involved (chromosome names, gene symbols, group labels) come from
 * operator-controlled files. The metadata fields do not: `POST /api/v1/submissions` is
 * public, its free-text fields are stored unsanitised, and once a curator approves a
 * submission those fields enter the curation CSV and — after an atlas rebuild — the
 * table served by `/api/v1/metadata`, which is exactly what the heatmap tooltip renders.
 * The CSP still carries `script-src 'unsafe-inline'` (needed while react/pixi/higlass
 * load from unpkg), so an injected inline handler would execute.
 *
 * `.text()` would also be safe but would drop the authored markup these tooltips rely on
 * (bold sample names, coloured series labels, line breaks). Escaping the interpolated
 * values instead keeps the rendering identical and removes the injection.
 *
 * Use for every `${...}` inside a `.html()` template that is not a literal or a number
 * this file produced.
 */
export function escapeHtml(value: unknown): string {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')   // must be first — otherwise it re-escapes the entities below
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
