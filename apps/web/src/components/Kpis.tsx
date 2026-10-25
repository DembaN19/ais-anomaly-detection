import type { KPI } from '../domain';

export function Kpis({ kpis }: { kpis: KPI | null }) {
  if (!kpis) return <section className="kpis"><div>Chargement des KPI…</div></section>;
  return <section className="kpis">
    <div className="card"><span>Navires actifs</span><strong>{kpis.active_vessels}</strong></div>
    <div className="card"><span>Vitesse moyenne</span><strong>{kpis.average_speed_knots?.toFixed(1) ?? '—'} kn</strong></div>
    <div className="card"><span>Destination renseignée</span><strong>{kpis.vessels_with_destination}</strong></div>
    <div className="card"><span>Fraîcheur</span><strong>{kpis.freshness_seconds?.toFixed(0) ?? '—'} s</strong></div>
  </section>;
}
