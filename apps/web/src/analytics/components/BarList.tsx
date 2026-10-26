import type { Bar } from '../transform';

/** Horizontal bars of one series (one color), value at the tip. */
export function BarList({ bars, unit = '', empty }: { bars: Bar[]; unit?: string; empty: string }) {
  if (bars.length === 0) return <p className="empty">{empty}</p>;
  const max = Math.max(...bars.map(b => b.value), 1);
  return <ul className="bar-list">
    {bars.map(bar => <li key={bar.label} title={`${bar.label} : ${bar.value}${unit}`}>
      <span className="bar-label">{bar.label}</span>
      <span className="bar-track"><span className="bar" style={{ width: `${(bar.value / max) * 100}%` }} /></span>
      <span className="bar-value">{bar.value}{unit}</span>
    </li>)}
  </ul>;
}
