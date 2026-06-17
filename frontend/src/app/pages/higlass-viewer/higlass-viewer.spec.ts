import { ComponentFixture, TestBed } from '@angular/core/testing';

import { HiglassViewer } from './higlass-viewer';

describe('HiglassViewer', () => {
  let component: HiglassViewer;
  let fixture: ComponentFixture<HiglassViewer>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [HiglassViewer],
    }).compileComponents();

    fixture = TestBed.createComponent(HiglassViewer);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
