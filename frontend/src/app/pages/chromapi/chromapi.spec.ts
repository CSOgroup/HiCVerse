import { ComponentFixture, TestBed } from '@angular/core/testing';

import { Chromapi } from './chromapi';

describe('Chromapi', () => {
  let component: Chromapi;
  let fixture: ComponentFixture<Chromapi>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [Chromapi],
    }).compileComponents();

    fixture = TestBed.createComponent(Chromapi);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
