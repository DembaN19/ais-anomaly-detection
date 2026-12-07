/** Gold ML API (/api/v1/ml): dimensions stay separate, never a single verdict. */

export type MlStatus = {
  days_total: number;
  days_complete: number;
  days_weather_partial: number;
  days_scored: number;
  first_day: string | null;
  last_complete_day: string | null;
  model_versions: string | null;
};

export type KpiDaily = {
  day: string;
  vessels_observed: number;
  vessels_scored: number;
  vessels_with_ml_alert: number;
  share_with_ml_alert: number | null;
  dark_events: number;
  vessels_with_dark_event: number;
  share_with_dark_event: number | null;
  sts_candidates_kept: number;
  sts_candidates_excluded: number;
  identity_events: number;
  vessels_with_position_jump: number;
};

export type KpiSanctions = {
  nature: 'sanction' | 'shadow_fleet_flag' | 'port_state_detention' | 'context';
  review_status: string;
  match_method: string;
  vessels: number;
  matches: number;
  vessels_russia_regime: number;
  fleet_size: number;
  snapshot_date: string | null;
};

export type VesselProfile = {
  mmsi: number;
  window_start: string;
  window_end: string;
  days_observed: number;
  anomaly_iforest_max: number | null;
  anomaly_iforest_alert_hours: number;
  anomaly_sequence_max: number | null;
  anomaly_sequence_alert_hours: number;
  anomaly_top_features: string | null;
  dark_events: number;
  dark_hours_total: number;
  spoofing_position_jumps: number;
  spoofing_max_calculated_speed_kn: number | null;
  sts_candidates: number;
  sts_candidates_excluded: number;
  identity_events: number;
  sanction_matches: number;
  sanction_authorities: string | null;
  sanction_best_confidence: number | null;
  russia_regime_designation: boolean;
  third_party_flags: number;
  port_state_detentions: number;
  matches_pending_review: number;
  matches_confirmed: number;
  matches_rejected: number;
  evidence_sources: string | null;
};

export type SanctionMatch = {
  match_id: string;
  authority: string;
  nature: KpiSanctions['nature'];
  list_name: string | null;
  list_imo: number | null;
  programme: string | null;
  designation_date: string | null;
  match_method: 'imo' | 'mmsi' | 'name';
  confidence: number;
  review_status: string;
  evidence_url: string | null;
  snapshot_date: string | null;
};

export type VesselDetail = {
  profile: VesselProfile;
  matches: SanctionMatch[];
  dark_events: { event_id: string; gap_start_ts: string; duration_s: number }[];
  sts_candidates: { event_id: string; mmsi_a: number; mmsi_b: number; start_ts: string; duration_s: number; excluded: boolean | null; exclusion_reason: string | null }[];
  identity_events: { event_id: string; event_type: string; field: string; old_value: string | null; new_value: string | null; observed_day: string }[];
  scores: { day: string; iforest_max_score: number | null; iforest_alert_hours: number; sequence_max_score: number | null }[];
};


export const VESSEL_ORDERS = {
  anomaly: 'Anomalie ML (Isolation Forest)',
  sequence: 'Anomalie de séquence',
  dark: 'Coupures AIS',
  sts: 'Candidats STS',
  identity: "Changements d'identité",
  sanction: 'Correspondances de sanctions',
} as const;
export type VesselOrder = keyof typeof VESSEL_ORDERS;

export const NATURE_LABELS: Record<KpiSanctions['nature'], string> = {
  sanction: 'Sanction (autorité)',
  shadow_fleet_flag: 'Signalement tiers « flotte fantôme » — pas une sanction',
  port_state_detention: "Détention par l'État du port",
  context: 'Contexte',
};
