import { describe, expect, it } from 'vitest';
import { withZone } from './api';

describe('zone filter of the analytics requests', () => {
  it('leaves the path unchanged for the whole world', () => {
    expect(withZone('/dashboard', null)).toBe('/dashboard');
  });

  it('adds the zone as the first query parameter', () => {
    expect(withZone('/dashboard', 'red-sea')).toBe('/dashboard?zone=red-sea');
  });

  it('appends the zone to existing query parameters', () => {
    expect(withZone('/traffic?hours=24', 'eez-8352')).toBe('/traffic?hours=24&zone=eez-8352');
  });
});
