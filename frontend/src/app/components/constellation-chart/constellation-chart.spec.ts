import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConstellationChart } from './constellation-chart';

describe('ConstellationChart', () => {
  let component: ConstellationChart;
  let fixture: ComponentFixture<ConstellationChart>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ConstellationChart],
    }).compileComponents();

    fixture = TestBed.createComponent(ConstellationChart);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
