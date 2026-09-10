import { Component, Input, ChangeDetectionStrategy, computed, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ThemeService } from '../../services/theme.service';

/**
 * "Working on it" for cohort queries.
 *
 * A cohort query over a few hundred samples takes seconds, and the only thing the page
 * said was that the button read "Loading..." — the results area below it kept showing the
 * *previous* answer meanwhile, which reads as "nothing happened" rather than "still
 * running". This goes where the new result will appear, so the wait is visibly attached
 * to the thing being waited for.
 *
 * The mark is the hicVerse spiral rather than a generic ring: it is already the site's
 * loading vocabulary on the splash, and a familiar shape turning is read as progress
 * faster than an unfamiliar one.
 *
 * Motion is opt-out via prefers-reduced-motion — the spiral then holds still and the
 * label carries the message, which is why there is always a label.
 */
@Component({
  selector: 'app-loading-spiral',
  standalone: true,
  imports: [CommonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="spiral" [class.spiral--inline]="inline" role="status" aria-live="polite">
      <img class="spiral__mark" [src]="mark()" alt="" aria-hidden="true">
      <span class="spiral__label">{{ label }}</span>
    </div>
  `,
  styles: [`
    .spiral {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 12px;
      padding: 32px 16px;
      color: var(--text-2, rgba(var(--fg-rgb), 0.7));
    }
    /* Beside a control rather than standing in for a result. */
    .spiral--inline {
      flex-direction: row;
      gap: 8px;
      padding: 0;
      font-size: 0.85rem;
    }
    .spiral__mark {
      width: 48px;
      height: 48px;
      object-fit: contain;
      animation: spiral-spin 1.6s linear infinite;
    }
    .spiral--inline .spiral__mark { width: 20px; height: 20px; }

    .spiral__label { letter-spacing: 0.02em; }

    @keyframes spiral-spin {
      from { transform: rotate(0deg); }
      to   { transform: rotate(360deg); }
    }
    /* Holding still is the point; the label is what carries the message then. */
    @media (prefers-reduced-motion: reduce) {
      .spiral__mark { animation: none; }
    }
  `],
})
export class LoadingSpiralComponent {
  private readonly themeSvc = inject(ThemeService);

  /** The white-on-dark mark is invisible on a light page; home.ts:logoFor makes the
   *  same swap for every other logo on the site. */
  readonly mark = computed(() =>
    this.themeSvc.isDay() ? 'assets/logos/hicverse-day.png' : 'assets/logos/hicverse.png'
  );

  /** Said aloud by screen readers, so it should name what is being fetched. */
  @Input() label = 'Running query…';
  /** Row layout for use beside a button instead of in a results panel. */
  @Input() inline = false;
}
