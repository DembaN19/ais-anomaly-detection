import type { Vessel } from '../domain';
import { useAISStore } from '../store';

export function VesselPanel() {
  const mmsi = useAISStore(s => s.selectedMmsi);
  const vessel = useAISStore(s => mmsi ? s.vessels[mmsi] : undefined);
  const select = useAISStore(s => s.select);
  if (!vessel) return null;
  return <aside className="panel">
    <button className="close" onClick={() => select(null)}>×</button>
    <h2>{vessel.vessel_name ?? 'Navire'}</h2>
    <dl>
      <dt>MMSI</dt><dd>{vessel.mmsi}</dd>
      <dt>IMO</dt><dd>{vessel.imo ?? '—'}</dd>
      <dt>Destination</dt><dd>{vessel.destination ?? '—'}</dd>
      <dt>Vitesse</dt><dd>{vessel.sog_knots?.toFixed(1) ?? '—'} kn</dd>
      <dt>Position</dt><dd>{vessel.latitude.toFixed(4)}, {vessel.longitude.toFixed(4)}</dd>
      <dt>Observé</dt><dd>{new Date(vessel.observed_at).toLocaleString('fr-FR')}</dd>
    </dl>
  </aside>;
}
