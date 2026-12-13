import { useCallback, useEffect, useRef, useState } from 'react';
import { StatTile } from '../analytics/components/Status';
import { fmtCount, fmtDecimal, fmtPercent } from '../analytics/format';
import { GoldMlUnavailable, alertDays, getGoldMl, getVesselDetail, type GoldMlData } from './api';
import { AlertHoursChart } from './components/AlertHoursChart';
import { Explanation } from './components/Explanation';
import { NATURE_LABELS, VESSEL_CATEGORIES, VESSEL_ORDERS, type CategoryCounts, type KpiDaily, type VesselCategory, type VesselDetail, type VesselOrder, type VesselProfile } from './types';

const PERIODS = [7, 30, 90];

type Props = { onSelectVessel: (mmsi: number) => void };

/**
 * Gold ML tab (DMA history, Danish waters): every dimension in its own column. A high score
 * means "unusual", a match keeps its nature and review status; nothing says "illicit".
 */
export function MlView({ onSelectVessel }: Props) {
  const [order, setOrder] = useState<VesselOrder>('unexplained');
  const [days, setDays] = useState(30);
  const [category, setCategory] = useState<VesselCategory>('behaviour');
  const [data, setData] = useState<GoldMlData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);

  const load = useCallback(() => {
    getGoldMl(order, days, category)
      .then(result => { setData(result); setError(null); })
      .catch(err => setError(err instanceof GoldMlUnavailable ? err.message : `Erreur de chargement : ${err.message}`));
  }, [order, days, category]);

  useEffect(() => { load(); }, [load]);

  const latest = data?.daily[data.daily.length - 1];
  const weather = data ? weatherShare(data.daily) : null;

  return <section className="analytics">
    <div className="filters" role="group" aria-label="Période et tri">
      {PERIODS.map(p => <button key={p} className={p === days ? 'chip active' : 'chip'} onClick={() => setDays(p)}>{p} jours</button>)}
      <label className="sub">Trier par{' '}
        <select value={order} onChange={e => setOrder(e.target.value as VesselOrder)}>
          {Object.entries(VESSEL_ORDERS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <span className="sub">Historique DMA (eaux danoises) · indicateurs, pas des preuves</span>
    </div>

    {error && <div className="notice" role="status">{error}</div>}
    {!data && !error && <p className="empty">Chargement du Gold ML…</p>}

    {data && <div className="dashboard">
      <div className="stat-row">
        <StatTile label="Jours traités" value={`${fmtCount(data.status.days_complete)} / ${fmtCount(data.status.days_total)}`}
                  hint={`du ${data.status.first_day ?? '—'} au ${data.status.last_complete_day ?? '—'}`} />
        <StatTile label="Jours notés par les modèles" value={fmtCount(data.status.days_scored)}
                  hint={data.status.model_versions ?? 'aucune version épinglée'} />
        <StatTile label="Météo en attente" value={fmtCount(data.status.days_weather_partial)} hint="jours à ré-enrichir (ERA5 publié avec retard)" />
        {latest && <StatTile label={`Navires observés (${latest.day})`} value={fmtCount(latest.vessels_observed)}
                             hint={`${fmtCount(latest.vessels_scored)} notés`} />}
        {latest && <StatTile label="En alerte ML" value={fmtPercent(latest.share_with_ml_alert)}
                             hint={`${fmtCount(latest.vessels_with_ml_alert)} sur ${fmtCount(latest.vessels_scored)} navires notés`} />}
        {weather && <StatTile label="Alertes ML expliquées par la météo" value={fmtPercent(weather.share)}
                              hint={`${fmtCount(weather.explained)} h sur ${fmtCount(weather.total)} h d'alerte · ${days} jours`} />}
        {latest && <StatTile label="Avec coupure AIS" value={fmtPercent(latest.share_with_dark_event)}
                             hint={`${fmtCount(latest.vessels_with_dark_event)} sur ${fmtCount(latest.vessels_observed)} · couverture possible`} />}
      </div>

      <article className="panel-card wide">
        <h2>Indicateurs par jour</h2>
        <p className="sub">Chaque valeur avec son dénominateur ; les candidats STS exclus (port, mouillage) restent comptés à part</p>
        <table className="data-table">
          <thead><tr><th>Jour</th><th className="num">Observés</th><th className="num">Alerte ML</th><th className="num" title="navires dont au moins une heure d'alerte n'est pas expliquée par le gros temps">hors météo</th><th className="num">Coupures</th>
            <th className="num">STS gardés</th><th className="num">STS exclus</th><th className="num">Identité</th><th className="num">Sauts</th></tr></thead>
          <tbody>{[...data.daily].reverse().slice(0, 31).map(d => <tr key={d.day}>
            <td>{d.day}</td><td className="num">{fmtCount(d.vessels_observed)}</td>
            <td className="num">{fmtCount(d.vessels_with_ml_alert)} <span className="muted">/ {fmtCount(d.vessels_scored)}</span></td>
            <td className="num">{d.vessels_with_unexplained_ml_alert == null ? '—' : fmtCount(d.vessels_with_unexplained_ml_alert)}</td>
            <td className="num">{fmtCount(d.dark_events)}</td><td className="num">{fmtCount(d.sts_candidates_kept)}</td>
            <td className="num">{fmtCount(d.sts_candidates_excluded)}</td><td className="num">{fmtCount(d.identity_events)}</td>
            <td className="num">{fmtCount(d.vessels_with_position_jump)}</td>
          </tr>)}</tbody>
        </table>
      </article>

      <article className="panel-card wide">
        <h2>Correspondances avec les listes</h2>
        <p className="sub">Par nature, jamais additionnées : une sanction n'est pas un signalement tiers ni une détention. Statut au jour du snapshot.</p>
        {data.sanctions.length === 0 ? <p className="empty">Aucune correspondance (lancer le DAG ais_referentials).</p> :
        <table className="data-table">
          <thead><tr><th>Nature</th><th>Revue</th><th>Méthode</th><th className="num">Navires</th><th className="num">dont régime russe</th><th className="num">Flotte</th></tr></thead>
          <tbody>{data.sanctions.map(s => <tr key={`${s.nature}-${s.review_status}-${s.match_method}`}>
            <td>{NATURE_LABELS[s.nature] ?? s.nature}</td><td>{s.review_status}</td><td>{s.match_method}</td>
            <td className="num">{fmtCount(s.vessels)}</td>
            <td className="num">{s.nature === 'sanction' ? fmtCount(s.vessels_russia_regime) : '—'}</td>
            <td className="num">{fmtCount(s.fleet_size)}</td>
          </tr>)}</tbody>
        </table>}
      </article>

      <article className="panel-card wide">
        <h2>Navires signalés — {VESSEL_ORDERS[order]}</h2>
        <CategoryTabs value={category} counts={data.counts} onChange={c => { setCategory(c); setSelected(null); }} />
        <p className="sub">{CATEGORY_HINTS[category]} · une colonne par dimension · cliquer une ligne pour les preuves</p>
        <div className="scroll tall"><VesselTable rows={data.vessels} selected={selected} onOpen={setSelected} /></div>
      </article>

      {selected !== null && <article className="panel-card wide">
        <VesselEvidence mmsi={selected} onClose={() => setSelected(null)} onShowOnMap={onSelectVessel} />
      </article>}
    </div>}
  </section>;
}

const CATEGORY_HINTS: Record<VesselCategory, string> = {
  behaviour: 'Alertes portées par le comportement du navire (vitesse, cap, coupures, trajectoire)',
  ais_quality: "Alertes portées par la qualité des messages AIS (messages invalides en continu) : un problème d'émetteur ou de saisie à corriger, pas un comportement",
};

/** Behaviour / AIS data quality switch, each with its count of flagged vessels. */
function CategoryTabs({ value, counts, onChange }: { value: VesselCategory; counts: CategoryCounts; onChange: (c: VesselCategory) => void }) {
  return <div className="segmented" role="tablist" aria-label="Catégorie d'alerte">
    {(Object.keys(VESSEL_CATEGORIES) as VesselCategory[]).map(key =>
      <button key={key} role="tab" aria-selected={key === value} className={key === value ? 'chip active' : 'chip'} onClick={() => onChange(key)}>
        {VESSEL_CATEGORIES[key]}{counts[key] != null && <span className="count"> {fmtCount(counts[key])}</span>}
      </button>)}
  </div>;
}

function VesselTable({ rows, selected, onOpen }: { rows: VesselProfile[]; selected: number | null; onOpen: (mmsi: number) => void }) {
  if (rows.length === 0) return <p className="empty">Aucun navire signalé sur la fenêtre.</p>;
  return <table className="data-table">
    <thead><tr><th>MMSI</th><th className="num">Score IF</th><th className="num">h alerte</th><th title="heures d'alerte expliquées par le gros temps">dont météo</th><th className="num">Score séquence</th>
      <th className="num">Coupures (h)</th><th className="num">Sauts</th><th className="num">STS</th><th className="num">Identité</th>
      <th>Listes</th><th>Revue</th></tr></thead>
    <tbody>{rows.map(r => <tr key={r.mmsi} className={r.mmsi === selected ? 'selected-row' : undefined}>
      <td><button className="link" onClick={() => onOpen(r.mmsi)}>{r.mmsi}</button></td>
      <td className="num">{fmtDecimal(r.anomaly_iforest_max)}</td>
      <td className="num">{fmtCount(r.anomaly_iforest_alert_hours + r.anomaly_sequence_alert_hours)}</td>
      <td><WeatherCell r={r} /></td>
      <td className="num">{fmtDecimal(r.anomaly_sequence_max)}</td>
      <td className="num">{fmtCount(r.dark_events)} <span className="sub">({fmtDecimal(r.dark_hours_total)})</span></td>
      <td className="num">{fmtCount(r.spoofing_position_jumps)}</td>
      <td className="num">{fmtCount(r.sts_candidates)}</td>
      <td className="num">{fmtCount(r.identity_events)}</td>
      <td>{listsLabel(r)}</td>
      <td>{r.matches_pending_review ? `${r.matches_pending_review} à revoir` : r.matches_confirmed ? 'confirmé' : '—'}</td>
    </tr>)}</tbody>
  </table>;
}

/** Share of the alert hours of the period that rough weather explains (null before the weather context). */
function weatherShare(daily: KpiDaily[]): { share: number | null; explained: number; total: number } | null {
  const known = daily.filter(d => d.ml_alert_hours != null);
  if (known.length === 0) return null;
  const total = known.reduce((sum, d) => sum + (d.ml_alert_hours ?? 0), 0);
  const explained = known.reduce((sum, d) => sum + (d.ml_alert_hours_weather_explained ?? 0), 0);
  return { share: total ? explained / total : null, explained, total };
}

/** Alert hours the weather explains, as a pill; nothing explained stays quiet. */
function WeatherCell({ r }: { r: VesselProfile }) {
  const alerts = r.anomaly_iforest_alert_hours + r.anomaly_sequence_alert_hours;
  const explained = (r.anomaly_iforest_weather_explained_hours ?? 0) + (r.anomaly_sequence_weather_explained_hours ?? 0);
  if (!alerts || r.anomaly_iforest_weather_explained_hours == null || !explained) return <span className="muted">—</span>;
  return <span className={explained >= alerts ? 'pill pill-weather' : 'pill'} title={`${explained} h d'alerte sur ${alerts} expliquées par le gros temps`}>
    <span aria-hidden="true">☁︎</span> {fmtCount(explained)} h
  </span>;
}

function listsLabel(r: VesselProfile): string {
  const parts = [];
  if (r.sanction_matches) parts.push(`sanction${r.russia_regime_designation ? ' (régime russe)' : ''}`);
  if (r.third_party_flags) parts.push('signalement tiers');
  if (r.port_state_detentions) parts.push('détention');
  return parts.join(' · ') || '—';
}

/** Headline numbers of the vessel over the window: alerts, weather, evidence. */
function VesselSummary({ profile: p }: { profile: VesselProfile }) {
  const alerts = p.anomaly_iforest_alert_hours + p.anomaly_sequence_alert_hours;
  const explained = (p.anomaly_iforest_weather_explained_hours ?? 0) + (p.anomaly_sequence_weather_explained_hours ?? 0);
  return <div className="stat-row compact">
    <StatTile label="Heures d'alerte ML" value={fmtCount(alerts)} hint={`forêt ${fmtCount(p.anomaly_iforest_alert_hours)} · séquence ${fmtCount(p.anomaly_sequence_alert_hours)}`} />
    <StatTile label="Hors météo" value={fmtCount(Math.max(0, alerts - explained))} hint="alertes que le gros temps n'explique pas" />
    <StatTile label="Gros temps rencontré" value={p.rough_weather_hours == null ? '—' : `${fmtCount(p.rough_weather_hours)} h`}
              hint={`rafales max ${fmtDecimal(p.wind_gusts_max_ms)} m/s · vagues max ${fmtDecimal(p.wave_height_max_m)} m`} />
    <StatTile label="Jours observés" value={fmtCount(p.days_observed)} hint={`du ${p.window_start} au ${p.window_end}`} />
  </div>;
}

function VesselEvidence({ mmsi, onClose, onShowOnMap }: { mmsi: number; onClose: () => void; onShowOnMap: (mmsi: number) => void }) {
  const [detail, setDetail] = useState<VesselDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const top = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    top.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setDetail(null);
    getVesselDetail(mmsi).then(setDetail).catch(err => setError(err.message));
  }, [mmsi]);

  return <div ref={top}>
    <button className="close" aria-label="Fermer" onClick={onClose}>×</button>
    <h2>Navire {mmsi} — preuves</h2>
    <p className="sub"><button className="link" onClick={() => onShowOnMap(mmsi)}>Voir sur la carte (temps réel)</button></p>
    {error && <div className="notice">{error}</div>}
    {detail && <>
      {detail.profile.ais_quality_driven && <div className="notice quality" role="note">
        <strong>Qualité des données AIS.</strong> Les alertes de ce navire viennent d'abord de messages AIS invalides
        (part de messages douteux en tête de l'explication) : c'est un signal sur l'émetteur ou la saisie, pas sur le comportement.
      </div>}
      <VesselSummary profile={detail.profile} />
      <div className="explain-grid">
        <Explanation title="Isolation Forest" measure="contribution SHAP" raw={detail.profile.anomaly_top_features}
                     alertHours={detail.profile.anomaly_iforest_alert_hours}
                     weatherHours={detail.profile.anomaly_iforest_weather_explained_hours}
                     empty="Pas d'alerte de la forêt, ou pas de modèle épinglé." />
        <Explanation title="Modèle de séquence (24 h)" measure="erreur de reconstruction" raw={detail.profile.anomaly_sequence_top_features}
                     alertHours={detail.profile.anomaly_sequence_alert_hours}
                     weatherHours={detail.profile.anomaly_sequence_weather_explained_hours}
                     empty="Pas d'alerte de séquence, ou pas de modèle de séquence épinglé." />
      </div>

      <h3>Heures d'alerte par jour</h3>
      <p className="sub">Une alerte est « expliquée par la météo » quand sa variable principale est une manœuvre (cap, vitesse) et que l'heure est de gros temps (vent, rafales, vagues ou houle au-delà du 95ᵉ centile). Elle reste visible : c'est un contexte, pas un effacement.</p>
      <AlertHoursChart days={alertDays(detail.scores)} />

      <h3>Correspondances avec les listes</h3>
      {detail.matches.length === 0 ? <p className="empty">Aucune.</p> :
        <table className="data-table"><thead><tr><th>Nature</th><th>Autorité</th><th>Entrée</th><th>Méthode</th><th className="num">Confiance</th><th>Revue</th></tr></thead>
          <tbody>{detail.matches.map(m => <tr key={m.match_id}>
            <td>{NATURE_LABELS[m.nature] ?? m.nature}</td>
            <td>{m.authority}{m.designation_date ? ` · ${m.designation_date}` : ''}</td>
            <td>{m.evidence_url ? <a href={m.evidence_url} target="_blank" rel="noreferrer">{m.list_name ?? '—'}</a> : m.list_name ?? '—'}
              {m.list_imo ? <span className="sub"> IMO {m.list_imo}</span> : null}</td>
            <td>{m.match_method}</td><td className="num">{fmtDecimal(m.confidence)}</td><td>{m.review_status}</td>
          </tr>)}</tbody></table>}

      <h3>Événements récents</h3>
      <ul className="plain">
        <li>{detail.dark_events.length} coupure(s) AIS — une coupure peut venir de la couverture des récepteurs</li>
        <li>{detail.sts_candidates.filter(s => !s.excluded).length} candidat(s) STS gardé(s), {detail.sts_candidates.filter(s => s.excluded).length} exclu(s) (port, mouillage) — une proximité n'est pas un transfert</li>
        <li>{detail.identity_events.length} événement(s) d'identité{detail.identity_events[0] ? ` — dernier : ${detail.identity_events[0].field} « ${detail.identity_events[0].old_value ?? '—'} » → « ${detail.identity_events[0].new_value ?? '—'} »` : ''}</li>
      </ul>
    </>}
  </div>;
}
