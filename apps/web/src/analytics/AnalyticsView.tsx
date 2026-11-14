import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ZoneFeature } from '../domain';
import { AnalyticsUnavailable, getAnalytics, type AnalyticsData } from './api';
import { AnomalyFeed } from './components/AnomalyFeed';
import { BarList } from './components/BarList';
import { RiskTable } from './components/RiskTable';
import { StatTile } from './components/Status';
import { ZoneTrafficChart } from './components/ZoneTrafficChart';
import { fmtAge, fmtCount, fmtDateTime, fmtDecimal, fmtDuration, fmtPercent, typeGroupLabel } from './format';
import { topBars } from './transform';

const PERIODS = [
  { hours: 24, label: '24 h' },
  { hours: 24 * 7, label: '7 jours' },
  { hours: 24 * 30, label: '30 jours' },
];
// dbt refreshes the analytics schema every 5 min.
const REFRESH_MS = 60_000;

type Props = {
  /** Zone selected in the header; null = whole world. */
  zone: ZoneFeature | null;
  onSelectVessel: (mmsi: number) => void;
};

export function AnalyticsView({ zone, onSelectVessel }: Props) {
  const zoneId = zone?.properties.id ?? null;
  const chartZone = useMemo(() => zone && { id: zone.properties.id, label: zone.properties.name }, [zone]);
  const [hours, setHours] = useState(24);
  const [data, setData] = useState<AnalyticsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    getAnalytics(hours, zoneId)
      .then(result => { setData(result); setError(null); })
      .catch(err => setError(err instanceof AnalyticsUnavailable ? err.message : `Erreur de chargement : ${err.message}`))
      .finally(() => setLoading(false));
  }, [hours, zoneId]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const derived = useMemo(() => data && {
    byZone: data.zoneVessels.slice(0, 12).map(z => ({ label: z.name, value: z.active_vessels })),
    byType: topBars(data.activeVessels, r => typeGroupLabel(r.vessel_type_group), r => r.active_vessels, 8),
    byFlag: topBars(data.activeVessels, r => r.flag_country, r => r.active_vessels, 8),
    ports: topBars(data.portTraffic, r => r.port_name ?? r.port_locode, r => r.arrivals, 8),
    destinations: topBars(data.destinations.filter(d => d.destination_status === 'reconnue'),
      d => d.destination_port_name, d => d.vessels, 8),
    etaStatus: {
      total: data.eta.length,
      missing: data.eta.filter(e => e.eta_status === 'manquante').length,
      expired: data.eta.filter(e => e.eta_status === 'expiree').length,
    },
    callMinutes: avg(data.portTraffic.filter(p => p.avg_call_minutes != null).map(p => p.avg_call_minutes!)),
    feedLast: data.feed[data.feed.length - 1],
    messages: data.feed.reduce((sum, f) => sum + f.messages, 0),
  }, [data]);

  return <section className="analytics">
    <div className="filters" role="group" aria-label="Période">
      {PERIODS.map(p => <button key={p.hours} className={p.hours === hours ? 'chip active' : 'chip'}
                                onClick={() => setHours(p.hours)}>{p.label}</button>)}
      <span className="sub">Zone : {zone ? zone.properties.name : 'monde entier'}</span>
      {data && <span className="sub">Calculé le {fmtDateTime(data.summary.generated_at)} · rafraîchi toutes les minutes</span>}
    </div>

    {error && <div className="notice" role="status">{error}</div>}
    {!data && !error && <p className="empty">Chargement des indicateurs…</p>}

    {data && derived && <div className={loading ? 'dashboard refreshing' : 'dashboard'}>
      <div className="stat-row">
        <StatTile label="Navires actifs (15 min)" value={fmtCount(data.summary.active_vessels)}
                  hint={`${fmtCount(data.summary.moving_vessels)} en mouvement · ${fmtCount(data.summary.stopped_vessels)} à l'arrêt`} />
        <StatTile label="Vitesse moyenne" value={`${fmtDecimal(data.summary.average_speed_knots)} nd`} hint="navires en mouvement" />
        <StatTile label="Anomalies (24 h)" value={fmtCount(data.summary.anomaly_events_24h)}
                  hint={`${fmtCount(data.summary.kpi_events_24h)} événements KPI`} />
        <StatTile label="Navires en alerte" value={fmtCount(data.summary.vessels_red + data.summary.vessels_orange)}
                  hint={`▲ ${data.summary.vessels_red} rouge · ◆ ${data.summary.vessels_orange} orange`} />
        <StatTile label="Destinations inconnues" value={fmtPercent(data.summary.destination_unknown_rate)} hint="vides ou non reconnues" />
        <StatTile label="Fraîcheur des données" value={fmtAge(data.summary.freshness_seconds)} hint="dernière position reçue" />
      </div>

      <article className="panel-card wide">
        <h2>Navires actifs par zone</h2>
        <p className="sub">Nombre de navires distincts par heure (S03)</p>
        <ZoneTrafficChart rows={data.traffic} zone={chartZone} />
      </article>

      <article className="panel-card wide">
        <h2>Navires par zone</h2>
        <p className="sub">{zone ? `Zones incluses dans ${zone.properties.name}` : 'Toutes les zones du catalogue'} · navires actifs sur 24 h, une zone qui en recoupe une autre compte aussi ses navires</p>
        <BarList bars={derived.byZone} empty="Aucun navire actif dans une zone du catalogue." />
      </article>

      <article className="panel-card wide">
        <h2>Navires à risque</h2>
        <p className="sub">Scores pêche INN (P7), narcotrafic (D8) et sanctions (E9) — cliquer un navire pour le voir sur la carte</p>
        <RiskTable rows={data.risks} onSelect={onSelectVessel} />
      </article>

      <article className="panel-card">
        <h2>Par type de navire</h2>
        <p className="sub">Navires actifs sur 24 h (S01)</p>
        <BarList bars={derived.byType} empty="Aucun navire actif." />
      </article>
      <article className="panel-card">
        <h2>Par pavillon</h2>
        <p className="sub">Navires actifs sur 24 h, pavillon déduit du MMSI</p>
        <BarList bars={derived.byFlag} empty="Aucun navire actif." />
      </article>

      <article className="panel-card wide">
        <h2>Anomalies détectées</h2>
        <p className="sub">Critères C01–C15 sur la période</p>
        <AnomalyFeed rows={data.anomalies} onSelect={onSelectVessel} />
      </article>

      <article className="panel-card">
        <h2>Arrivées par port</h2>
        <p className="sub">Escales détectées (S06) · durée moyenne {fmtDuration(derived.callMinutes)}</p>
        <BarList bars={derived.ports} empty="Aucune escale sur la période." />
      </article>
      <article className="panel-card">
        <h2>Destinations déclarées</h2>
        <p className="sub">Ports reconnus, navires actifs sur 24 h (S04)</p>
        <BarList bars={derived.destinations} empty="Aucune destination reconnue." />
      </article>

      <article className="panel-card">
        <h2>ETA</h2>
        <p className="sub">Navires actifs sur 24 h (S05)</p>
        <div className="stat-row compact">
          <StatTile label="Manquantes" value={fmtCount(derived.etaStatus.missing)} hint={`sur ${derived.etaStatus.total}`} />
          <StatTile label="Expirées" value={fmtCount(derived.etaStatus.expired)} />
        </div>
        <table className="data-table">
          <thead><tr><th>Navire</th><th>Destination</th><th className="num">Écart (h)</th></tr></thead>
          <tbody>{data.eta.filter(e => e.eta_deviation_hours != null).slice(0, 5).map(e => <tr key={e.mmsi}>
            <td><button className="link" onClick={() => onSelectVessel(e.mmsi)}>{e.vessel_name ?? e.mmsi}</button></td>
            <td>{e.destination_locode ?? '—'}</td>
            <td className="num">{fmtDecimal(e.eta_deviation_hours)}</td>
          </tr>)}</tbody>
        </table>
      </article>
      <article className="panel-card">
        <h2>Qualité du flux</h2>
        <p className="sub">Dernière heure (S07), tout le flux : non filtré par zone</p>
        <div className="stat-row compact">
          <StatTile label="Messages / min" value={fmtDecimal(derived.feedLast?.messages_per_minute)} hint={`${fmtCount(derived.messages)} sur la période`} />
          <StatTile label="Écartés au nettoyage" value={fmtPercent(derived.feedLast?.filtered_rate)} />
          <StatTile label="Sans données statiques" value={fmtPercent(derived.feedLast?.vessels_without_static_rate)} />
          <StatTile label="Latence P95" value={fmtAge(derived.feedLast?.p95_latency_seconds)} />
        </div>
      </article>
    </div>}
  </section>;
}

const avg = (values: number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null);
