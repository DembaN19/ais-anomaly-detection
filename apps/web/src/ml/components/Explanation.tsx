import { fmtCount, fmtDecimal } from '../../analytics/format';
import { parseTopFeatures } from '../api';
import { FEATURE_LABELS } from '../types';

type Props = {
  title: string;
  /** What the bar measures, e.g. "contribution SHAP" or "erreur de reconstruction". */
  measure: string;
  raw: string | null | undefined;
  alertHours: number;
  weatherHours: number | null | undefined;
  empty: string;
};

/**
 * Why one model finds the vessel unusual: its features, worst first, each with its value and a
 * bar of its weight (one series), and how many of its alert hours the rough weather explains.
 */
export function Explanation({ title, measure, raw, alertHours, weatherHours, empty }: Props) {
  const features = parseTopFeatures(raw);
  const max = Math.max(...features.map(f => f.weight), Number.EPSILON);
  return <section className="explain-card" aria-label={title}>
    <div className="explain-head">
      <h3>{title}</h3>
      <WeatherShare alertHours={alertHours} weatherHours={weatherHours} />
    </div>
    {features.length === 0 ? <p className="empty">{empty}</p> : <>
      <p className="sub">Variables les plus inhabituelles à l'heure du score maximal · barre = {measure}</p>
      <ul className="feature-list">
        {features.map(f => {
          const meta = FEATURE_LABELS[f.feature];
          return <li key={f.feature} title={`${meta?.label ?? f.feature} · ${measure} ${fmtDecimal(f.weight)}`}>
            <span className="feature-name">
              {meta?.weather && <span className="weather-mark" aria-label="variable météo">☁︎</span>}
              {meta?.label ?? f.feature}
            </span>
            <span className="feature-value">{featureValue(f.value, meta?.unit)}</span>
            <span className="bar-track"><span className="bar" style={{ width: `${(f.weight / max) * 100}%` }} /></span>
          </li>;
        })}
      </ul>
    </>}
  </section>;
}

/** A feature value with its unit; durations in seconds read as minutes, hours or days. */
export function featureValue(value: number | null, unit: string | undefined): string {
  if (value == null) return '—';
  if (unit === 's') {
    if (value >= 86400) return `${fmtDecimal(value / 86400)} j`;
    if (value >= 3600) return `${fmtDecimal(value / 3600)} h`;
    if (value >= 60) return `${fmtDecimal(value / 60)} min`;
  }
  return `${fmtDecimal(value)}${unit ? ` ${unit}` : ''}`;
}

/** "2 h sur 5 expliquées par le gros temps", or nothing without alert. */
function WeatherShare({ alertHours, weatherHours }: { alertHours: number; weatherHours: number | null | undefined }) {
  if (!alertHours) return <span className="pill">aucune alerte</span>;
  if (weatherHours == null) return <span className="pill">{fmtCount(alertHours)} h d'alerte</span>;
  const unexplained = alertHours - weatherHours;
  return <span className={unexplained > 0 ? 'pill pill-strong' : 'pill pill-weather'}>
    {weatherHours > 0 && <span aria-hidden="true">☁︎ </span>}
    {weatherHours > 0
      ? `${fmtCount(weatherHours)} h sur ${fmtCount(alertHours)} expliquées par la météo`
      : `${fmtCount(alertHours)} h d'alerte, aucune expliquée par la météo`}
  </span>;
}
