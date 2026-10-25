import { ACTIVITY_LABELS, fmtDecimal, typeGroupLabel } from '../format';
import type { RiskScore } from '../types';
import { RiskBadge } from './Status';

export function RiskTable({ rows, onSelect }: { rows: RiskScore[]; onSelect: (mmsi: number) => void }) {
  if (rows.length === 0) return <p className="empty">Aucun navire en alerte orange ou rouge.</p>;
  return <table className="data-table">
    <thead><tr><th>Niveau</th><th>Navire</th><th>Activité</th><th className="num">Score</th><th>KPI déclenchés</th></tr></thead>
    <tbody>{rows.map(r => <tr key={`${r.mmsi}-${r.activity}`}>
      <td><RiskBadge level={r.risk_level} /></td>
      <td>
        <button className="link" onClick={() => onSelect(r.mmsi)}>{r.vessel_name ?? r.mmsi}</button>
        <span className="sub">{r.mmsi} · {typeGroupLabel(r.vessel_type_group)} · {r.flag_country ?? '—'}</span>
      </td>
      <td>{ACTIVITY_LABELS[r.activity]} <span className="sub">{r.score_kpi_id}</span></td>
      <td className="num">{fmtDecimal(r.risk_score)}</td>
      <td>{r.contributing_kpis ?? '—'}</td>
    </tr>)}</tbody>
  </table>;
}
