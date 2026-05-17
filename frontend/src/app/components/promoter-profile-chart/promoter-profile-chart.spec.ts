import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PromoterProfileChart } from './promoter-profile-chart';

describe('PromoterProfileChart', () => {
  let component: PromoterProfileChart;
  let fixture: ComponentFixture<PromoterProfileChart>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [PromoterProfileChart],
    }).compileComponents();

    fixture = TestBed.createComponent(PromoterProfileChart);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
