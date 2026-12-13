import type { KpiDaily, KpiSanctions, VesselProfile } from './types';

/** Share of the alert hours of the period that rough weather explains (null before the weather context). */
export function weatherShare(daily: KpiDaily[]): { share: number | null; explained: number; total: number } | null {
  const known = daily.filter(d => d.ml_alert_hours != null);
  if (known.length === 0) return null;
  const total = known.reduce((sum, d) => sum + (d.ml_alert_hours ?? 0), 0);
  const explained = known.reduce((sum, d) => sum + (d.ml_alert_hours_weather_explained ?? 0), 0);
  return { share: total ? explained / total : null, explained, total };
}

/** Vessels in ML alert on one day: those with an hour the weather does not explain, and the others. */
export function alertVessels(d: KpiDaily): [number, number] {
  const unexplained = d.vessels_with_unexplained_ml_alert ?? d.vessels_with_ml_alert;
  return [unexplained, Math.max(0, d.vessels_with_ml_alert - unexplained)];
}

const MODEL_NAMES: Record<string, string> = { iforest: 'Isolation Forest', sequence: 'Séquence (attention)' };

/** "iforest=v2;sequence=v4" -> readable model names with their pinned version. */
export function modelVersions(raw: string | null | undefined): { name: string; version: string }[] {
  if (!raw) return [];
  return raw.split(';').map(part => part.split('=')).filter(kv => kv.length === 2 && kv[0])
    .map(([key, version]) => ({ name: MODEL_NAMES[key] ?? key, version }));
}

/** One dimension of a vessel profile, lit when it fired over the window. */
export type Signal = { key: string; label: string; short: string; value: number; detail: string };

/** The dimensions of a vessel, in a fixed order, each with its count (0 = not lit). */
export function vesselSignals(p: VesselProfile): Signal[] {
  const lists = p.sanction_matches + p.third_party_flags + p.port_state_detentions;
  return [
    { key: 'forest', label: 'Isolation Forest', short: 'IF', value: p.anomaly_iforest_alert_hours, detail: `${p.anomaly_iforest_alert_hours} h d'alerte de la forêt` },
    { key: 'sequence', label: 'Séquence', short: 'SEQ', value: p.anomaly_sequence_alert_hours ?? 0, detail: `${p.anomaly_sequence_alert_hours ?? 0} h d'alerte de séquence` },
    { key: 'dark', label: 'Coupures AIS', short: 'AIS', value: p.dark_events, detail: `${p.dark_events} coupure(s), ${Math.round(p.dark_hours_total)} h` },
    { key: 'jumps', label: 'Sauts de position', short: 'SAUT', value: p.spoofing_position_jumps, detail: `${p.spoofing_position_jumps} saut(s) de position` },
    { key: 'sts', label: 'Rencontres STS', short: 'STS', value: p.sts_candidates, detail: `${p.sts_candidates} candidat(s) STS gardé(s)` },
    { key: 'identity', label: 'Identité', short: 'ID', value: p.identity_events, detail: `${p.identity_events} changement(s) d'identité` },
    { key: 'lists', label: 'Listes', short: 'LISTE', value: lists, detail: `${lists} correspondance(s) avec une liste` },
  ];
}

/** Alert hours of a vessel split into those the weather does not explain and those it does. */
export function alertSplit(p: VesselProfile): { total: number; unexplained: number; weather: number } {
  const total = p.anomaly_iforest_alert_hours + (p.anomaly_sequence_alert_hours ?? 0);
  const weather = Math.min(total, (p.anomaly_iforest_weather_explained_hours ?? 0) + (p.anomaly_sequence_weather_explained_hours ?? 0));
  return { total, unexplained: total - weather, weather };
}

export type ListCard = {
  nature: KpiSanctions['nature'];
  methods: { method: string; vessels: number; pending: number }[];
  russia: number;
  fleet: number;
  snapshot: string | null;
};

const NATURE_ORDER: KpiSanctions['nature'][] = ['sanction', 'shadow_fleet_flag', 'port_state_detention', 'context'];

/** Matches per nature (natures never summed), with the vessels of each match method. */
export function listCards(rows: KpiSanctions[]): ListCard[] {
  return NATURE_ORDER.map(nature => {
    const mine = rows.filter(r => r.nature === nature);
    const methods = ['imo', 'mmsi', 'name'].map(method => {
      const m = mine.filter(r => r.match_method === method);
      return {
        method,
        vessels: m.reduce((sum, r) => sum + r.vessels, 0),
        pending: m.filter(r => r.review_status === 'pending').reduce((sum, r) => sum + r.vessels, 0),
      };
    }).filter(m => m.vessels > 0);
    return {
      nature,
      methods,
      // Methods overlap (one vessel can match by IMO and by name): the largest, never a sum.
      russia: Math.max(0, ...mine.map(r => r.vessels_russia_regime ?? 0)),
      fleet: Math.max(0, ...mine.map(r => r.fleet_size)),
      snapshot: mine.find(r => r.snapshot_date)?.snapshot_date ?? null,
    };
  }).filter(card => card.methods.length > 0);
}
