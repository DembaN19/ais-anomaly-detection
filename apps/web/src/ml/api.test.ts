import { describe, expect, it } from 'vitest';
import { parseTopFeatures } from './api';

describe('parseTopFeatures', () => {
  it('reads the SHAP features stored as JSON', () => {
    const raw = JSON.stringify([{ feature: 'n_jumps', value: 40, contribution: 0.12 }]);
    expect(parseTopFeatures(raw)).toEqual([{ feature: 'n_jumps', value: 40, contribution: 0.12 }]);
  });

  it('returns an empty list for a missing or malformed explanation', () => {
    expect(parseTopFeatures(null)).toEqual([]);
    expect(parseTopFeatures('{oops')).toEqual([]);
    expect(parseTopFeatures('{"a":1}')).toEqual([]);
  });
});
