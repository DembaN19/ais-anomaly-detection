import { describe, expect, it } from 'vitest';
import { alertSplit, alertVessels, listCards, modelVersions, vesselSignals, weatherShare } from './overview';
import type { KpiDaily, KpiSanctions, VesselProfile } from './types';

const day = (values: Partial<KpiDaily>): KpiDaily => ({
  day: '2026-12-10', vessels_observed: 10, vessels_scored: 10, vessels_with_ml_alert: 0, share_with_ml_alert: 0,
  dark_events: 0, vessels_with_dark_event: 0, share_with_dark_event: 0, sts_candidates_kept: 0,
  sts_candidates_excluded: 0, identity_events: 0, vessels_with_position_jump: 0, ...values,
});

const profile = (values: Partial<VesselProfile>): VesselProfile => ({
  mmsi: 1, window_start: '2026-11-11', window_end: '2026-12-10', days_observed: 30,
  anomaly_iforest_max: null, anomaly_iforest_alert_hours: 0, anomaly_sequence_max: null, anomaly_sequence_alert_hours: 0,
  anomaly_top_features: null, dark_events: 0, dark_hours_total: 0, spoofing_position_jumps: 0,
  spoofing_max_calculated_speed_kn: null, sts_candidates: 0, sts_candidates_excluded: 0, identity_events: 0,
  sanction_matches: 0, sanction_authorities: null, sanction_best_confidence: null, russia_regime_designation: false,
  third_party_flags: 0, port_state_detentions: 0, matches_pending_review: 0, matches_confirmed: 0, matches_rejected: 0,
  evidence_sources: null, ...values,
});

describe('alertVessels', () => {
  it.each([
    ['split', { vessels_with_ml_alert: 5, vessels_with_unexplained_ml_alert: 3 }, [3, 2]],
    ['before the weather context', { vessels_with_ml_alert: 5 }, [5, 0]],
  ])('given %s, when split, then unexplained sit on the baseline', (_, values, expected) => {
    expect(alertVessels(day(values))).toEqual(expected);
  });
});

describe('weatherShare', () => {
  it('given days with and without the weather context, when summed, then only known days count', () => {
    const share = weatherShare([day({ ml_alert_hours: 10, ml_alert_hours_weather_explained: 2 }), day({}), day({ ml_alert_hours: 10, ml_alert_hours_weather_explained: 3 })]);
    expect(share).toEqual({ share: 0.25, explained: 5, total: 20 });
  });

  it('given no weather context at all, when summed, then there is no share', () => {
    expect(weatherShare([day({})])).toBeNull();
  });
});

describe('modelVersions', () => {
  it.each([
    ['iforest=v2;sequence=v4', [{ name: 'Isolation Forest', version: 'v2' }, { name: 'Séquence (attention)', version: 'v4' }]],
    ['other=v1', [{ name: 'other', version: 'v1' }]],
    [null, []],
    ['broken', []],
  ])('given %s, when parsed, then the models are named', (raw, expected) => {
    expect(modelVersions(raw)).toEqual(expected);
  });
});

describe('vesselSignals', () => {
  it('given a vessel with alerts, a gap and a list match, when read, then only those are lit, in a fixed order', () => {
    const signals = vesselSignals(profile({ anomaly_sequence_alert_hours: 12, dark_events: 2, dark_hours_total: 30, port_state_detentions: 1 }));
    expect(signals.map(s => s.key)).toEqual(['forest', 'sequence', 'dark', 'jumps', 'sts', 'identity', 'lists']);
    expect(signals.filter(s => s.value > 0).map(s => s.key)).toEqual(['sequence', 'dark', 'lists']);
  });
});

describe('alertSplit', () => {
  it.each([
    ['partly explained', { anomaly_iforest_alert_hours: 4, anomaly_sequence_alert_hours: 6, anomaly_iforest_weather_explained_hours: 3 }, { total: 10, unexplained: 7, weather: 3 }],
    ['profile without weather', { anomaly_iforest_alert_hours: 2 }, { total: 2, unexplained: 2, weather: 0 }],
  ])('given a %s vessel, when split, then hours add up', (_, values, expected) => {
    expect(alertSplit(profile(values))).toEqual(expected);
  });
});

describe('listCards', () => {
  const row = (values: Partial<KpiSanctions>): KpiSanctions => ({
    nature: 'sanction', review_status: 'pending', match_method: 'imo', vessels: 1, matches: 1,
    vessels_russia_regime: 0, fleet_size: 9000, snapshot_date: '2026-12-01', ...values,
  });

  it('given rows of two natures, when grouped, then natures stay apart and methods overlap without summing', () => {
    const cards = listCards([
      row({ match_method: 'imo', vessels: 900, vessels_russia_regime: 870 }),
      row({ match_method: 'name', vessels: 1500, vessels_russia_regime: 780 }),
      row({ nature: 'port_state_detention', match_method: 'name', vessels: 40 }),
    ]);
    expect(cards.map(c => c.nature)).toEqual(['sanction', 'port_state_detention']);
    expect(cards[0].methods.map(m => [m.method, m.vessels])).toEqual([['imo', 900], ['name', 1500]]);
    expect(cards[0].russia).toBe(870);
  });
});
