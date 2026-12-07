import { useCallback, useEffect, useState } from 'react';
import { StatTile } from '../analytics/components/Status';
import { fmtCount, fmtDecimal, fmtPercent } from '../analytics/format';
import { GoldMlUnavailable, getGoldMl, getVesselDetail, parseTopFeatures, type GoldMlData } from './api';
import { NATURE_LABELS, VESSEL_ORDERS, type VesselDetail, type VesselOrder, type VesselProfile } from './types';

const PERIODS = [7, 30, 90];

type Props = { onSelectVessel: (mmsi: number) => void };

/**
 * Gold ML tab (DMA history, Danish waters): every dimension in its own column. A high score
 * means "unusual", a match keeps its nature and review status; nothing says "illicit".
 */
export function MlView({ onSelectVessel }: Props) {
  const [order, setOrder] = useState<VesselOrder>('anomaly');
  const [days, setDays] = useState(30);
  const [data, setData] = useState<GoldMlData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);

  const load = useCallback(() => {
    getGoldMl(order, days)
      .then(result => { setData(result); setError(null); })
      .catch(err => setError(err instanceof GoldMlUnavailable ? err.message : `Erreur de chargement : ${err.message}`));
  }, [order, days]);

  useEffect(() => { load(); }, [load]);

  const latest = data?.daily[data.daily.length - 1];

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
        {latest && <StatTile label="Avec coupure AIS" value={fmtPercent(latest.share_with_dark_event)}
                             hint={`${fmtCount(latest.vessels_with_dark_event)} sur ${fmtCount(latest.vessels_observed)} · couverture possible`} />}
      </div>

      <article className="panel-card wide">
        <h2>Indicateurs par jour</h2>
        <p className="sub">Chaque valeur avec son dénominateur ; les candidats STS exclus (port, mouillage) restent comptés à part</p>
        <table className="data-table">
          <thead><tr><th>Jour</th><th className="num">Observés</th><th className="num">Alerte ML</th><th className="num">Coupures</th>
            <th className="num">STS gardés</th><th className="num">STS exclus</th><th className="num">Identité</th><th className="num">Sauts</th></tr></thead>
          <tbody>{[...data.daily].reverse().slice(0, 31).map(d => <tr key={d.day}>
            <td>{d.day}</td><td className="num">{fmtCount(d.vessels_observed)}</td>
            <td className="num">{fmtCount(d.vessels_with_ml_alert)} <span className="sub">/ {fmtCount(d.vessels_scored)}</span></td>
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
        <p className="sub">Une colonne par dimension · cliquer une ligne pour les preuves</p>
        <VesselTable rows={data.vessels} onOpen={setSelected} />
      </article>

      {selected !== null && <article className="panel-card wide">
        <VesselEvidence mmsi={selected} onClose={() => setSelected(null)} onShowOnMap={onSelectVessel} />
      </article>}
    </div>}
  </section>;
}

function VesselTable({ rows, onOpen }: { rows: VesselProfile[]; onOpen: (mmsi: number) => void }) {
  if (rows.length === 0) return <p className="empty">Aucun navire signalé sur la fenêtre.</p>;
  return <table className="data-table">
    <thead><tr><th>MMSI</th><th className="num">Score IF</th><th className="num">h alerte</th><th className="num">Score séquence</th>
      <th className="num">Coupures (h)</th><th className="num">Sauts</th><th className="num">STS</th><th className="num">Identité</th>
      <th>Listes</th><th>Revue</th></tr></thead>
    <tbody>{rows.map(r => <tr key={r.mmsi}>
      <td><button className="link" onClick={() => onOpen(r.mmsi)}>{r.mmsi}</button></td>
      <td className="num">{fmtDecimal(r.anomaly_iforest_max)}</td>
      <td className="num">{fmtCount(r.anomaly_iforest_alert_hours + r.anomaly_sequence_alert_hours)}</td>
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

function listsLabel(r: VesselProfile): string {
  const parts = [];
  if (r.sanction_matches) parts.push(`sanction${r.russia_regime_designation ? ' (régime russe)' : ''}`);
  if (r.third_party_flags) parts.push('signalement tiers');
  if (r.port_state_detentions) parts.push('détention');
  return parts.join(' · ') || '—';
}

function VesselEvidence({ mmsi, onClose, onShowOnMap }: { mmsi: number; onClose: () => void; onShowOnMap: (mmsi: number) => void }) {
  const [detail, setDetail] = useState<VesselDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setDetail(null);
    getVesselDetail(mmsi).then(setDetail).catch(err => setError(err.message));
  }, [mmsi]);

  return <div>
    <button className="close" aria-label="Fermer" onClick={onClose}>×</button>
    <h2>Navire {mmsi} — preuves</h2>
    <p className="sub"><button className="link" onClick={() => onShowOnMap(mmsi)}>Voir sur la carte (temps réel)</button></p>
    {error && <div className="notice">{error}</div>}
    {detail && <>
      <h3>Pourquoi le modèle le juge inhabituel (SHAP)</h3>
      {parseTopFeatures(detail.profile.anomaly_top_features).length === 0 ? <p className="empty">Pas d'alerte ML ou pas de modèle épinglé.</p> :
        <ul className="plain">{parseTopFeatures(detail.profile.anomaly_top_features).map(f =>
          <li key={f.feature}>{f.feature} = {fmtDecimal(f.value)} <span className="sub">(contribution {fmtDecimal(f.contribution)})</span></li>)}</ul>}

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
