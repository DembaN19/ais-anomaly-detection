import { describe, expect, it } from 'vitest';
import { fmtDateTime, fmtDateTimeSeconds, fmtHour } from './format';

// The API serves UTC instants; display must be Paris time whatever the viewer's or CI's timezone.
describe('date formatting in Europe/Paris', () => {
  it('shows a winter UTC instant at UTC+1', () => {
    expect(fmtDateTime('2026-11-10T08:28:00Z')).toBe('10/11/2026 09:28');
  });

  it('shows a summer UTC instant at UTC+2', () => {
    expect(fmtDateTime('2026-07-14T08:28:00Z')).toBe('14/07/2026 10:28');
  });

  it('moves an instant past midnight UTC+1 to the next Paris day', () => {
    expect(fmtHour('2026-11-10T23:30:00Z')).toBe('11 00:30');
  });

  it('keeps the seconds for the vessel observation time', () => {
    expect(fmtDateTimeSeconds('2026-11-10T08:28:05Z')).toBe('10/11/2026 09:28:05');
  });

  it('shows a dash when there is no date', () => {
    expect(fmtDateTime(null)).toBe('—');
  });
});
