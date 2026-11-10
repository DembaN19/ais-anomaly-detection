import { useEffect, useState } from 'react';
import { getVesselProfile } from '../analytics/api';
import { ACTIVITY_LABELS, fmtDateTime, fmtDateTimeSeconds, fmtDecimal } from '../analytics/format';
import { RiskBadge } from '../analytics/components/Status';
import type { VesselProfile } from '../analytics/types';
import { useAISStore } from '../store';

export function VesselPanel() {
  const mmsi = useAISStore(s => s.selectedMmsi);
  const vessel = useAISStore(s => mmsi ? s.vessels[mmsi] : undefined);
  const select = useAISStore(s => s.select);
  const [profile, setProfile] = useState<VesselProfile | null>(null);

  useEffect(() => {
    setProfile(null);
    if (!mmsi) return;
    // Analytics may not exist yet for this vessel (or dbt has not run): the panel still works.
    getVesselProfile(mmsi).then(setProfile).catch(() => setProfile(null));
  }, [mmsi]);

  if (!vessel) return null;
  const alerts = profile?.risk_scores.filter(r => r.risk_level !== 'vert') ?? [];
  return <aside className="panel">
    <button className="close" onClick={() => select(null)}>×</button>
    <h2>{vessel.vessel_name ?? 'Navire'}</h2>
    <dl>
      <dt>MMSI</dt><dd>{vessel.mmsi}</dd>
      <dt>IMO</dt><dd>{vessel.imo ?? '—'}</dd>
      <dt>Pavillon</dt><dd>{profile?.vessel.flag_country ?? '—'}{profile?.vessel.is_flag_of_convenience ? ' (complaisance)' : ''}</dd>
      <dt>Destination</dt><dd>{vessel.destination ?? '—'}</dd>
      <dt>Vitesse</dt><dd>{vessel.sog_knots?.toFixed(1) ?? '—'} kn</dd>
      <dt>Position</dt><dd>{vessel.latitude.toFixed(4)}, {vessel.longitude.toFixed(4)}</dd>
      <dt>Observé</dt><dd>{fmtDateTimeSeconds(vessel.observed_at)}</dd>
    </dl>
    {profile && <>
      <h3>Risque</h3>
      {alerts.length === 0 ? <p className="sub">Aucune alerte sur 7 jours.</p> :
        <ul className="plain">{alerts.map(r => <li key={r.activity}>
          <RiskBadge level={r.risk_level} /> {ACTIVITY_LABELS[r.activity]} · {fmtDecimal(r.risk_score)}
          <span className="sub">{r.contributing_kpis}</span>
        </li>)}</ul>}
      <h3>Dernières anomalies</h3>
      {profile.anomalies.length === 0 ? <p className="sub">Aucune sur 7 jours.</p> :
        <ul className="plain">{profile.anomalies.slice(0, 5).map(a => <li key={a.anomaly_id}>
          <span className="criterion">{a.criterion_id}</span> {a.criterion_label}
          <span className="sub">{fmtDateTime(a.started_at)} · {a.details}</span>
        </li>)}</ul>}
    </>}
  </aside>;
}
