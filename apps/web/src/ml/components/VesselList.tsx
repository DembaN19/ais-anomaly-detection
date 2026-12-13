import { fmtCount, fmtDecimal } from '../../analytics/format';
import { alertSplit, vesselSignals } from '../overview';
import type { VesselProfile } from '../types';

/** The dimensions of a vessel as a row of small badges: lit ones carry their count. */
export function SignalBadges({ profile, full = false }: { profile: VesselProfile; full?: boolean }) {
  return <ul className="signals" aria-label="Signaux du navire">
    {vesselSignals(profile).map(s => <li key={s.key} className={s.value > 0 ? 'signal on' : 'signal'} title={s.value > 0 ? s.detail : `${s.label} : rien`}>
      <span className="signal-name">{full ? s.label : s.short}</span>
      {s.value > 0 && <span className="signal-count">{fmtCount(s.value)}</span>}
    </li>)}
  </ul>;
}

/** Alert hours as one bar scaled to the list: unexplained (series 1) then weather (series 2). */
function AlertBar({ profile, max }: { profile: VesselProfile; max: number }) {
  const { total, unexplained, weather } = alertSplit(profile);
  if (!total) return <span className="muted">—</span>;
  const pct = (v: number) => `${(v / max) * 100}%`;
  return <div className="alert-bar" title={`${total} h d'alerte : ${unexplained} h non expliquées, ${weather} h expliquées par la météo`}>
    <span className="alert-track">
      <span className="seg seg-1" style={{ width: pct(unexplained) }} />
      {weather > 0 && <span className="seg seg-2" style={{ width: pct(weather) }} />}
    </span>
    <span className="alert-value">{fmtCount(total)} h{weather > 0 && <span className="muted"> · ☁︎ {fmtCount(weather)}</span>}</span>
  </div>;
}

/** A model score as a short bar against the best of the list, with its value. */
function ScoreBar({ value, max }: { value: number | null; max: number }) {
  if (value == null) return <span className="muted">—</span>;
  return <span className="score-bar" title={fmtDecimal(value)}>
    <span className="score-track"><span className="bar" style={{ width: `${(value / max) * 100}%` }} /></span>
    <span className="score-value">{value.toFixed(2).replace('.', ',')}</span>
  </span>;
}

function listsLabel(r: VesselProfile): string {
  const parts = [];
  if (r.sanction_matches) parts.push(`sanction${r.russia_regime_designation ? ' (régime russe)' : ''}`);
  if (r.third_party_flags) parts.push('signalement tiers');
  if (r.port_state_detentions) parts.push('détention');
  return parts.join(' · ');
}

type Props = { rows: VesselProfile[]; selected: number | null; onOpen: (mmsi: number) => void };

/** Flagged vessels, one line each: alert hours, both model scores, the lit dimensions, the lists. */
export function VesselList({ rows, selected, onOpen }: Props) {
  if (rows.length === 0) return <p className="empty">Aucun navire signalé sur la fenêtre.</p>;
  const maxHours = Math.max(1, ...rows.map(r => alertSplit(r).total));
  const maxForest = Math.max(Number.EPSILON, ...rows.map(r => r.anomaly_iforest_max ?? 0));
  const maxSequence = Math.max(Number.EPSILON, ...rows.map(r => r.anomaly_sequence_max ?? 0));
  return <table className="data-table vessel-list">
    <thead><tr>
      <th>Navire</th><th>Heures d'alerte ML</th><th>Score forêt</th><th>Score séquence</th><th>Signaux</th><th>Listes</th>
    </tr></thead>
    <tbody>{rows.map(r => {
      const lists = listsLabel(r);
      return <tr key={r.mmsi} className={r.mmsi === selected ? 'selected-row' : undefined} onClick={() => onOpen(r.mmsi)}>
        <td><button className="link" onClick={event => { event.stopPropagation(); onOpen(r.mmsi); }}>{r.mmsi}</button>
          <span className="sub">{fmtCount(r.days_observed)} j observés</span></td>
        <td><AlertBar profile={r} max={maxHours} /></td>
        <td><ScoreBar value={r.anomaly_iforest_max} max={maxForest} /></td>
        <td><ScoreBar value={r.anomaly_sequence_max} max={maxSequence} /></td>
        <td><SignalBadges profile={r} /></td>
        <td>{lists ? <span className="pill pill-strong">{lists}</span> : <span className="muted">—</span>}
          {r.matches_pending_review > 0 && <span className="sub">{r.matches_pending_review} à revoir</span>}</td>
      </tr>;
    })}</tbody>
  </table>;
}
