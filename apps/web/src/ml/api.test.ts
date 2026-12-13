import { describe, expect, it } from 'vitest';
import { alertDays, parseTopFeatures } from './api';
import { featureValue } from './components/Explanation';

describe('parseTopFeatures', () => {
  it.each([
    ['SHAP contribution of the forest', { feature: 'n_jumps', value: 40, contribution: -0.12 }, 0.12],
    ['reconstruction error of the sequence model', { feature: 'sog_mean', value: 3.5, error: 0.8 }, 0.8],
  ])('reads the %s as the weight of the feature', (_, item, weight) => {
    // Given an explanation stored as JSON
    const raw = JSON.stringify([item]);
    // When it is parsed
    const parsed = parseTopFeatures(raw);
    // Then the feature, its value and the size of its weight are kept
    expect(parsed).toEqual([{ feature: item.feature, value: item.value, weight }]);
  });

  it.each([null, undefined, '{oops', '{"a":1}', '[{"value":1}]'])(
    'returns an empty list for a missing or malformed explanation (%s)',
    raw => {
      expect(parseTopFeatures(raw)).toEqual([]);
    },
  );
});

describe('alertDays', () => {
  it('splits the alert hours of each day into unexplained and explained by the weather', () => {
    // Given a day with 3 forest and 2 sequence alert hours, 1 + 1 of them explained by the weather
    const scores = [{
      day: '2026-11-02', iforest_max_score: 0.7, iforest_alert_hours: 3, iforest_weather_explained_hours: 1,
      sequence_max_score: 0.4, sequence_alert_hours: 2, sequence_weather_explained_hours: 1,
      rough_weather_hours: 6, wind_gusts_max_ms: 21.5, wave_height_max_m: 3.1,
    }];
    // When the days are built
    const [day] = alertDays(scores);
    // Then 3 alert hours stay unexplained and 2 are explained by the weather
    expect(day).toMatchObject({ day: '2026-11-02', unexplained: 3, weather: 2, roughHours: 6 });
  });

  it('reads scores loaded before the weather context as fully unexplained', () => {
    // Given a day scored before the weather columns existed
    const scores = [{ day: '2026-01-02', iforest_max_score: 0.6, iforest_alert_hours: 2, sequence_max_score: null }];
    // When the days are built
    const [day] = alertDays(scores);
    // Then its alerts are unexplained and its weather is unknown
    expect(day).toMatchObject({ unexplained: 2, weather: 0, roughHours: null });
  });
});

describe('featureValue', () => {
  it.each([
    [1181167, 's', '13,7 j'],
    [7200, 's', '2 h'],
    [90, 's', '1,5 min'],
    [12, 's', '12 s'],
    [3.4, '°', '3,4 °'],
    [null, 'nd', '—'],
  ])('given %s %s, when formatted, then it reads %s', (value, unit, expected) => {
    expect(featureValue(value, unit)).toBe(expected);
  });
});
