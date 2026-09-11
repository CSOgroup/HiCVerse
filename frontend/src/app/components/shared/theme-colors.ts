/**
 * Chart chrome colours, read back out of the CSS theme tokens.
 *
 * The D3 components paint into an SVG from TypeScript, so the token swap in
 * styles.css does not reach them: a `fill` written as a string literal stays
 * whatever it was when the page turned white. They need the values in JS.
 *
 * Reading them from the DOM rather than restating them here is deliberate. A
 * second copy of the palette in TypeScript is a copy that drifts — someone
 * adjusts --text-3 in styles.css, the charts keep the old grey, and nothing
 * fails loudly. getComputedStyle is the single source of truth instead.
 *
 * Fallbacks are the dark-theme values, used only if the tokens are missing
 * (a unit test with no stylesheet, or SSR with no document).
 */

/**
 * Element the palette is read from. Normally document.body, so the charts follow
 * the page. The SVG exporter points it at an off-screen `.theme-day` container
 * for the duration of an export, which makes a chart repaint in light colours
 * without touching ThemeService or the body class — nothing else on the page
 * changes, and the theme the user chose is never disturbed.
 */
let paletteRoot: HTMLElement | null = null;

export function setPaletteRoot(el: HTMLElement | null): void {
  paletteRoot = el;
}

function root(): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  return paletteRoot ?? document.body;
}

function cssVar(name: string, fallback: string): string {
  const el = root();
  if (!el || typeof getComputedStyle !== 'function') {
    return fallback;
  }
  const v = getComputedStyle(el).getPropertyValue(name).trim();
  return v || fallback;
}

/** rgba() built from one of the channel tokens, e.g. --fg-rgb. */
function cssRgba(name: string, alpha: number, fallback: string): string {
  const ch = cssVar(name, '');
  return ch ? `rgba(${ch}, ${alpha})` : fallback;
}

/**
 * A foreground overlay at the given alpha — hairlines, guide rules, markers.
 *
 * The charts had ~35 of these written as literal rgba(255,255,255,a), which are
 * invisible on a white page. Going through --fg-rgb inverts them to near-black
 * on light while keeping the exact alpha, the same trick the CSS uses.
 */
export function fgAlpha(alpha: number): string {
  return cssRgba('--fg-rgb', alpha, `rgba(255, 255, 255, ${alpha})`);
}

/**
 * A panel surface at the given alpha — tooltip backings, label plates.
 *
 * These were written as literal near-blacks like rgba(17,18,24,0.78), which the
 * white/black sweep did not match, so they stayed dark boxes on a white chart.
 */
export function surfaceAlpha(alpha: number): string {
  return cssRgba('--surface-rgb', alpha, `rgba(18, 19, 28, ${alpha})`);
}

/** A shadow/scrim at the given alpha. */
export function shadowAlpha(alpha: number): string {
  return cssRgba('--shadow-rgb', alpha, `rgba(0, 0, 0, ${alpha})`);
}

export interface ChartColors {
  text: string;
  textMuted: string;
  textFaint: string;
  axis: string;
  grid: string;
  border: string;
  surface: string;
  /** cells with no value — must read as "absent", not as a low value */
  missing: string;
  accent: string;
  groupA: string;
  groupB: string;
}

/** True when the palette root is in light theme. Reads the class the exporter also sets,
 *  so an off-screen .theme-day container resolves as day the way a real toggle does. */
function isDayTheme(): boolean {
  const el = root();
  return !!el && el.classList.contains('theme-day');
}

export function chartColors(): ChartColors {
  const day = isDayTheme();
  return {
    text:      cssVar('--text-1', '#f5f7ff'),
    textMuted: cssVar('--text-3', '#94a3b8'),
    textFaint: cssVar('--text-4', '#64748b'),
    axis:      cssVar('--border-1', '#2a2d3a'),
    grid:      cssRgba('--fg-rgb', 0.07, 'rgba(255,255,255,0.07)'),
    border:    cssVar('--border-1', '#2a2d3a'),
    surface:   cssRgba('--surface-rgb', 0.96, 'rgba(18,19,28,0.96)'),

    // Not tokens: these carry meaning rather than chrome. Grey for "no data" has
    // to stay distinguishable from both the palette and the page in either
    // theme, and the A/B group hues are tuned per theme for contrast — the
    // pastels that read on near-black wash out on white.
    missing: day ? '#c2c8d4' : '#6b7280',
    accent:  day ? '#7c3aed' : '#a855f7',
    groupA:  day ? '#6d28d9' : '#a78bfa',
    groupB:  day ? '#be185d' : '#f9a8d4',
  };
}

/**
 * Qualitative palette for categories that have no natural order.
 *
 * There was none, so every chart invented its own — PROFILE_COLORS in rank-profile,
 * schemeTableau10 in promoter-heatmap, a pair of hardcoded pastel maps in the metadata
 * roadmap. The result is that the same lineage is a different colour depending on which
 * chart you are looking at, and two of those sets are fixed for a light background and
 * wash out on the dark theme.
 *
 * Tuned per theme for the same reason groupA/groupB above are: a hue that reads on
 * near-black is not the hue that reads on white. Eight entries, then it wraps — beyond
 * eight, colour stops distinguishing anything and a label is the honest answer.
 */
export function categoricalColors(): string[] {
  const day = isDayTheme();
  return day
    ? ['#2563eb', '#ea580c', '#7c3aed', '#0f766e', '#be185d', '#a16207', '#4338ca', '#15803d']
    : ['#60a5fa', '#fb923c', '#c084fc', '#2dd4bf', '#f472b6', '#fbbf24', '#818cf8', '#4ade80'];
}

/** Stable colour for a value: same input, same colour, across every chart. */
export function categoricalColor(index: number): string {
  const palette = categoricalColors();
  return palette[((index % palette.length) + palette.length) % palette.length];
}
