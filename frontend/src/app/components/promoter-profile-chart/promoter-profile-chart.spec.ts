import { ComponentFixture, TestBed } from '@angular/core/testing';

import { PromoterProfileChartComponent } from './promoter-profile-chart';

describe('PromoterProfileChartComponent', () => {
  let component: PromoterProfileChartComponent;
  let fixture: ComponentFixture<PromoterProfileChartComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [PromoterProfileChartComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(PromoterProfileChartComponent);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
