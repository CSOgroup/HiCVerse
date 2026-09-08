import { Injectable, signal } from '@angular/core';
import { chartColors, ChartColors } from '../components/shared/theme-colors';

export type Theme = 'night' | 'day';
export type ColorRamp = [number, number, number][];

const STORAGE_KEY = 'hicverse.theme';

/**
 * Site theme.
 *
 * `theme` is a signal so the D3 components can react to it: they paint into an
 * SVG from TypeScript rather than from stylesheets, so a CSS variable swap alone
 * leaves every chart on its old palette. `chart` below is the counterpart of the
 * CSS tokens in styles.css and must be kept in step with them.
 *
 * Night stays the default. The people who asked for a light theme are a minority
 * of the audience, and flipping the default would change the site under everyone
 * else; the choice is remembered per browser once made.
 */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly theme = signal<Theme>(this.initial());

  constructor() {
    this.apply(this.theme());
  }

  private initial(): Theme {
    // Deliberately not consulting prefers-color-scheme: most browsers report
    // dark, which would be read as an explicit request for a theme the user
    // never chose. Only a stored choice overrides the default.
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === 'day' || saved === 'night') return saved;
    } catch {
      // Private mode or storage disabled — fall through to the default.
    }
    return 'night';
  }

  private apply(t: Theme) {
    // className, not classList.add: the two theme classes are mutually
    // exclusive and the old one must go.
    document.body.classList.remove('theme-night', 'theme-day');
    document.body.classList.add(`theme-${t}`);
  }

  set(t: Theme) {
    this.theme.set(t);
    this.apply(t);
    try {
      localStorage.setItem(STORAGE_KEY, t);
    } catch {
      // Not fatal: the theme still applies for this page view.
    }
  }

  toggle() {
    this.set(this.theme() === 'night' ? 'day' : 'night');
  }

  isDay() {
    return this.theme() === 'day';
  }

  /** Heatmap ramp for the HiC viewer. */
  colorRamp(): ColorRamp {
    if (this.theme() === 'night') return [
      [5,   5,   7],    // 0.0  background
      [88,  28, 135],   // 0.25 deep purple
      [168, 85, 247],   // 0.5  purple
      [236, 72, 153],   // 0.75 pink
      [255, 255, 255],  // 1.0  white
    ];
    return [
      [255, 255, 255],  // 0.0  white
      [254, 243, 199],  // 0.25 light yellow
      [249, 115,  22],  // 0.5  orange
      [220,  38,  38],  // 0.75 red
      [26,   10,   0],  // 1.0  near black
    ];
  }

  bgColor(): string {
    return this.theme() === 'night' ? '#050507' : '#f7f8fc';
  }

  /**
   * Palette for the D3 charts.
   *
   * Delegates to chartColors(), which reads the CSS tokens back out of the DOM,
   * so there is exactly one definition of every colour. Calling theme() here is
   * what makes an effect() that reads this palette re-run on toggle.
   */
  chart(): ChartColors {
    this.theme();
    return chartColors();
  }
}
