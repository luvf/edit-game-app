import { provideI18nTesting } from '../i18n/i18n.testing';
import { TestBed } from '@angular/core/testing';

import { TournamentService } from './tournament.service';

describe('TournamentService', () => {
  let service: TournamentService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideI18nTesting()],
    });
    service = TestBed.inject(TournamentService);
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });
});
