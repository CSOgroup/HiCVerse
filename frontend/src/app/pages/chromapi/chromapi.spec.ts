import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ChromapiComponent } from './chromapi';

describe('ChromapiComponent', () => {
  let component: ChromapiComponent;
  let fixture: ComponentFixture<ChromapiComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ChromapiComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(ChromapiComponent);
    component = fixture.componentInstance;
    await fixture.whenStable();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });
});
