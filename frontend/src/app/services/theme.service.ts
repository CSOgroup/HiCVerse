import { Injectable, signal } from '@angular/core';

export type Theme = 'night' | 'day';
export type ColorRamp = [number, number, number][];

@Injectable({ providedIn: 'root' })
export class ThemeService {
  theme = signal<Theme>('night');

  constructor() {
    document.body.classList.add('theme-night');
  }

  toggle() {
    const next: Theme = this.theme() === 'night' ? 'day' : 'night';
    this.theme.set(next);
    document.body.className = `theme-${next}`;
  }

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
    return this.theme() === 'night' ? '#050507' : '#ffffff';
  }
}
