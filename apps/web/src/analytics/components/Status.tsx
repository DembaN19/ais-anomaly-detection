import { RISK_LEVELS } from '../format';
import type { RiskLevel } from '../types';

/** Risk level: status color always paired with an icon and a label, never color alone. */
export function RiskBadge({ level }: { level: RiskLevel }) {
  const { label, icon } = RISK_LEVELS[level];
  return <span className={`risk-badge risk-${level}`}><span aria-hidden="true">{icon}</span>{label}</span>;
}

export function StatTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return <div className="stat-tile">
    <span className="stat-label">{label}</span>
    <strong className="stat-value">{value}</strong>
    {hint && <span className="stat-hint">{hint}</span>}
  </div>;
}
