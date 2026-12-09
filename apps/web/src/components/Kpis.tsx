import type { KPI } from '../domain';

/** `scope`: name of the zone the KPIs are restricted to, null for the whole world. */
export function Kpis({ kpis, scope = null }: { kpis: KPI | null; scope?: string | null }) {
  if (!kpis) return <section className="kpis"><div>Chargement des KPI…</div></section>;
  const where = scope ? <small className="kpi-scope" title={scope}>{scope}</small> : null;
  return <section className="kpis">
    <div className="card"><span>Navires actifs</span><strong>{kpis.active_vessels}</strong>{where}</div>
    <div className="card"><span>Vitesse moyenne</span><strong>{kpis.average_speed_knots?.toFixed(1) ?? '—'} kn</strong>{where}</div>
    <div className="card"><span>Destination renseignée</span><strong>{kpis.vessels_with_destination}</strong>{where}</div>
    <div className="card"><span>Fraîcheur</span><strong>{kpis.freshness_seconds?.toFixed(0) ?? '—'} s</strong>{where}</div>
  </section>;
}
