import { useEffect, useRef, useState } from 'react';
import { fmtCount, fmtDecimal } from '../../analytics/format';
import { alertDays, getVesselDetail } from '../api';
import { alertSplit } from '../overview';
import { NATURE_LABELS, type VesselDetail, type VesselProfile } from '../types';
import { AlertHoursChart } from './AlertHoursChart';
import { Explanation } from './Explanation';
import { safeExternalUrl } from '../../endpoints';
import { SignalBadges } from './VesselList';

/** Headline numbers of the vessel over the window: alerts, weather, observation. */
function VesselSummary({ profile: p }: { profile: VesselProfile }) {
  const { total, unexplained } = alertSplit(p);
  return <div className="summary-grid">
    <div><span className="stat-label">Heures d'alerte ML</span><strong className="stat-value">{fmtCount(total)}</strong>
      <span className="stat-hint">forêt {fmtCount(p.anomaly_iforest_alert_hours)} · séquence {fmtCount(p.anomaly_sequence_alert_hours)}</span></div>
    <div><span className="stat-label">Hors météo</span><strong className="stat-value">{fmtCount(unexplained)}</strong>
      <span className="stat-hint">que le gros temps n'explique pas</span></div>
    <div><span className="stat-label">Gros temps rencontré</span>
      <strong className="stat-value">{p.rough_weather_hours == null ? '—' : `${fmtCount(p.rough_weather_hours)} h`}</strong>
      <span className="stat-hint">rafales {fmtDecimal(p.wind_gusts_max_ms)} m/s · vagues {fmtDecimal(p.wave_height_max_m)} m</span></div>
    <div><span className="stat-label">Jours observés</span><strong className="stat-value">{fmtCount(p.days_observed)}</strong>
      <span className="stat-hint">{p.window_start} → {p.window_end}</span></div>
  </div>;
}

type Props = { mmsi: number; onClose: () => void; onShowOnMap: (mmsi: number) => void };

/** Evidence of one vessel in a side drawer: signals, model explanations, daily alerts, lists, events. */
export function VesselDrawer({ mmsi, onClose, onShowOnMap }: Props) {
  const [detail, setDetail] = useState<VesselDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const body = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setDetail(null);
    setError(null);
    body.current?.scrollTo({ top: 0 });
    getVesselDetail(mmsi).then(setDetail).catch(err => setError(err.message));
  }, [mmsi]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return <>
    <div className="drawer-backdrop" onClick={onClose} />
    <aside className="drawer" role="dialog" aria-label={`Navire ${mmsi}`} ref={body}>
      <div className="drawer-head">
        <div>
          <span className="eyebrow">Navire · MMSI</span>
          <h2>{mmsi}</h2>
          <button className="link" onClick={() => onShowOnMap(mmsi)}>Voir sur la carte (temps réel)</button>
        </div>
        <button className="close" aria-label="Fermer" onClick={onClose}>×</button>
      </div>
      {error && <div className="notice">{error}</div>}
      {!detail && !error && <p className="empty">Chargement des preuves…</p>}
      {detail && <Evidence detail={detail} />}
    </aside>
  </>;
}

function Evidence({ detail }: { detail: VesselDetail }) {
  const p = detail.profile;
  const kept = detail.sts_candidates.filter(s => !s.excluded).length;
  const lastIdentity = detail.identity_events[0];
  return <>
    <SignalBadges profile={p} full />
    {p.ais_quality_driven && <div className="notice quality" role="note">
      <strong>Qualité des données AIS.</strong> Les alertes viennent d'abord de messages AIS invalides
      (part de messages douteux en tête de l'explication) : un signal sur l'émetteur ou la saisie, pas sur le comportement.
    </div>}
    <VesselSummary profile={p} />

    <h3>Pourquoi les modèles le trouvent inhabituel</h3>
    <div className="explain-grid">
      <Explanation title="Isolation Forest" measure="contribution SHAP" raw={p.anomaly_top_features}
                   alertHours={p.anomaly_iforest_alert_hours} weatherHours={p.anomaly_iforest_weather_explained_hours}
                   empty="Pas d'alerte de la forêt, ou pas de modèle épinglé." />
      <Explanation title="Séquence (24 h)" measure="erreur de reconstruction" raw={p.anomaly_sequence_top_features}
                   alertHours={p.anomaly_sequence_alert_hours} weatherHours={p.anomaly_sequence_weather_explained_hours}
                   empty="Pas d'alerte de séquence, ou pas de modèle de séquence épinglé." />
    </div>

    <h3>Heures d'alerte par jour</h3>
    <p className="sub">Expliquée par la météo = variable principale de manœuvre (cap, vitesse) pendant une heure de gros temps (au-delà du 95ᵉ centile). C'est un contexte, pas un effacement.</p>
    <AlertHoursChart days={alertDays(detail.scores)} />

    <h3>Correspondances avec les listes</h3>
    {detail.matches.length === 0 ? <p className="empty">Aucune.</p> :
      <table className="data-table"><thead><tr><th>Nature</th><th>Autorité</th><th>Entrée</th><th>Méthode</th><th className="num">Confiance</th><th>Revue</th></tr></thead>
        <tbody>{detail.matches.map(m => <tr key={m.match_id}>
          <td>{NATURE_LABELS[m.nature] ?? m.nature}</td>
          <td>{m.authority}{m.designation_date ? ` · ${m.designation_date}` : ''}</td>
          <td>{safeExternalUrl(m.evidence_url) ? <a href={safeExternalUrl(m.evidence_url)!} target="_blank" rel="noopener noreferrer">{m.list_name ?? '—'}</a> : m.list_name ?? '—'}
            {m.list_imo ? <span className="sub"> IMO {m.list_imo}</span> : null}</td>
          <td>{m.match_method}</td><td className="num">{fmtDecimal(m.confidence)}</td><td>{m.review_status}</td>
        </tr>)}</tbody></table>}

    <h3>Événements de la fenêtre</h3>
    <ul className="event-list">
      <li><strong>{fmtCount(detail.dark_events.length)}</strong><span>coupure(s) AIS</span><span className="sub">une coupure peut venir de la couverture des récepteurs</span></li>
      <li><strong>{fmtCount(kept)}</strong><span>rencontre(s) STS gardée(s)</span><span className="sub">{detail.sts_candidates.length - kept} exclue(s) (port, mouillage) · une proximité n'est pas un transfert</span></li>
      <li><strong>{fmtCount(detail.identity_events.length)}</strong><span>changement(s) d'identité</span>
        <span className="sub">{lastIdentity ? `dernier : ${lastIdentity.field} « ${lastIdentity.old_value ?? '—'} » → « ${lastIdentity.new_value ?? '—'} »` : 'aucun'}</span></li>
    </ul>
  </>;
}
