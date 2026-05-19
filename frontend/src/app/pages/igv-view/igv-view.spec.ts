import { ComponentFixture, TestBed } from '@angular/core/testing';

import { IgvView } from './igv-view';

describe('IgvView', () => {
  let component: IgvView;
  let fixture: ComponentFixture<IgvView>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [IgvView],
    }).compileComponents();

    fixture = TestBed.createComponent(IgvView);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
