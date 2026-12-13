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
  /** Absent before the weather-context profile (PROFILE_VERSION 2). */
  ml_alert_hours?: number | null;
  ml_alert_hours_weather_explained?: number | null;
  vessels_with_unexplained_ml_alert?: number | null;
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
  anomaly_iforest_weather_explained_hours?: number | null;
  anomaly_sequence_top_features?: string | null;
  anomaly_sequence_weather_explained_hours?: number | null;
  rough_weather_hours?: number | null;
  wind_gusts_max_ms?: number | null;
  wave_height_max_m?: number | null;
  /** True when every model that alerted is led by the AIS data quality, not the behaviour. */
  ais_quality_driven?: boolean | null;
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
  scores: DailyScore[];
};

export type DailyScore = {
  day: string;
  iforest_max_score: number | null;
  iforest_alert_hours: number;
  iforest_weather_explained_hours?: number | null;
  sequence_max_score: number | null;
  sequence_alert_hours?: number | null;
  sequence_weather_explained_hours?: number | null;
  rough_weather_hours?: number | null;
  wind_gusts_max_ms?: number | null;
  wave_height_max_m?: number | null;
};

/** One line of a model explanation: SHAP contribution (forest) or reconstruction error (sequence). */
export type FeatureExplanation = { feature: string; value: number | null; weight: number };


export const VESSEL_ORDERS = {
  unexplained: 'Alertes ML non expliquées par la météo',
  anomaly: 'Anomalie ML (Isolation Forest)',
  sequence: 'Anomalie de séquence',
  dark: 'Coupures AIS',
  sts: 'Candidats STS',
  identity: "Changements d'identité",
  sanction: 'Correspondances de sanctions',
} as const;
export type VesselOrder = keyof typeof VESSEL_ORDERS;

/** Flagged vessels are listed apart when their ML alerts come from the AIS data quality. */
export const VESSEL_CATEGORIES = {
  behaviour: 'Comportement',
  ais_quality: 'Qualité des données AIS',
} as const;
export type VesselCategory = keyof typeof VESSEL_CATEGORIES;
export type CategoryCounts = Partial<Record<VesselCategory, number>>;

export const NATURE_LABELS: Record<KpiSanctions['nature'], string> = {
  sanction: 'Sanction (autorité)',
  shadow_fleet_flag: 'Signalement tiers « flotte fantôme » — pas une sanction',
  port_state_detention: "Détention par l'État du port",
  context: 'Contexte',
};

/** Model inputs in plain French, with their unit (raw name shown when unknown). */
export const FEATURE_LABELS: Record<string, { label: string; unit?: string; weather?: boolean }> = {
  n_obs: { label: 'Messages AIS dans l\'heure' },
  sog_mean: { label: 'Vitesse moyenne', unit: 'nd' },
  sog_std: { label: 'Variations de vitesse', unit: 'nd' },
  sog_max: { label: 'Vitesse maximale', unit: 'nd' },
  calc_speed_max: { label: 'Vitesse calculée maximale', unit: 'nd' },
  speed_inconsistency_abs_mean: { label: 'Écart vitesse déclarée / calculée', unit: 'nd' },
  distance_m_sum: { label: 'Distance parcourue', unit: 'm' },
  dt_prev_max_s: { label: 'Plus long silence AIS', unit: 's' },
  n_gaps: { label: 'Coupures AIS' },
  n_jumps: { label: 'Sauts de position' },
  course_change_rate_mean: { label: 'Vitesse de changement de cap', unit: '°/s' },
  course_change_max_deg: { label: 'Plus grand changement de cap', unit: '°' },
  heading_cog_diff_mean: { label: 'Écart cap / route fond', unit: '°' },
  rot_abs_mean: { label: 'Taux de giration', unit: '°/min' },
  quality_flag_rate: { label: 'Part de messages douteux' },
  wind_speed_mean: { label: 'Vent moyen', unit: 'm/s', weather: true },
  wind_gusts_max: { label: 'Rafales maximales', unit: 'm/s', weather: true },
  pressure_mean: { label: 'Pression', unit: 'hPa', weather: true },
  wave_height_mean: { label: 'Hauteur des vagues', unit: 'm', weather: true },
  swell_height_mean: { label: 'Houle', unit: 'm', weather: true },
  current_velocity_mean: { label: 'Courant', unit: 'km/h', weather: true },
};
