import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConstellationChartComponent } from './constellation-chart';

describe('ConstellationChartComponent', () => {
  let component: ConstellationChartComponent;
  let fixture: ComponentFixture<ConstellationChartComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ConstellationChartComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(ConstellationChartComponent);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
