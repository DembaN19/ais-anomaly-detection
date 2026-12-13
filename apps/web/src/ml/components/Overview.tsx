import { fmtCount } from '../../analytics/format';
import { modelVersions, type ListCard } from '../overview';
import { NATURE_LABELS, type MlStatus } from '../types';

/** A small line of the period under a headline number: shape only, values in the tooltip. */
export function Sparkline({ values, label }: { values: (number | null)[]; label: string }) {
  const points = values.map((v, i) => [i, v] as const).filter((p): p is readonly [number, number] => p[1] != null);
  if (points.length < 2) return null;
  const W = 140, H = 32, P = 3;
  const min = Math.min(...points.map(p => p[1])), max = Math.max(...points.map(p => p[1]));
  const x = (i: number) => P + (i / (values.length - 1)) * (W - 2 * P);
  const y = (v: number) => H - P - (max === min ? 0.5 : (v - min) / (max - min)) * (H - 2 * P);
  const d = points.map(([i, v], k) => `${k ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
  const [li, lv] = points[points.length - 1];
  return <svg className="sparkline" width={W} height={H} role="img" aria-label={label} viewBox={`0 0 ${W} ${H}`}>
    <path d={d} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
    <circle cx={x(li)} cy={y(lv)} r={3.5} fill="var(--series-1)" stroke="var(--surface)" strokeWidth={2} />
  </svg>;
}

/** Headline number of the last day with its trend over the period. */
export function TrendTile({ label, value, hint, trend, trendLabel }: { label: string; value: string; hint: string; trend: (number | null)[]; trendLabel: string }) {
  return <div className="trend-tile">
    <span className="stat-label">{label}</span>
    <div className="trend-body">
      <strong className="stat-value">{value}</strong>
      <Sparkline values={trend} label={trendLabel} />
    </div>
    <span className="stat-hint">{hint}</span>
  </div>;
}

/** Progress of the pipeline and pinned models, as one quiet line of facts. */
export function StatusStrip({ status }: { status: MlStatus }) {
  const models = modelVersions(status.model_versions);
  return <ul className="status-strip" aria-label="État du pipeline">
    <li><span className="fact-label">Historique</span>{fmtCount(status.days_complete)} / {fmtCount(status.days_total)} jours
      <span className="muted"> · {status.first_day ?? '—'} → {status.last_complete_day ?? '—'}</span></li>
    <li><span className="fact-label">Modèles</span>
      {models.length === 0 ? 'aucun épinglé' : models.map(m => <span key={m.name} className="pill">{m.name} <b>{m.version}</b></span>)}</li>
    <li><span className="fact-label">Notés</span>{fmtCount(status.days_scored)} jours</li>
    <li><span className="fact-label">Météo en attente</span>{fmtCount(status.days_weather_partial)} jours
      <span className="muted"> (ERA5 publié avec retard)</span></li>
  </ul>;
}

const GUIDE = [
  {
    title: 'Isolation Forest',
    question: 'Cette heure est-elle bizarre ?',
    body: "Compare chaque heure d'un navire (vitesse, cap, coupures, sauts, qualité des messages) à des millions d'heures normales. Une combinaison rare s'isole vite : score élevé.",
    strong: 'Combinaisons inhabituelles, coupures AIS',
    weak: 'Ne voit pas la suite des heures',
  },
  {
    title: 'Séquence (attention, 24 h)',
    question: 'Cette heure colle-t-elle avec la journée ?',
    body: "Reconstruit la dernière heure à partir des 23 précédentes. Une grosse erreur de reconstruction signale une rupture de rythme propre au navire.",
    strong: 'Arrêts soudains, changements de régime',
    weak: 'Un navire bizarre en permanence alerte toutes les heures',
  },
  {
    title: 'Règles et listes',
    question: "Que s'est-il passé, que sait-on déjà ?",
    body: "Faits mesurés sans apprentissage : coupures, sauts impossibles, rencontres côte à côte (STS), changements d'identité, correspondances avec les listes de sanctions.",
    strong: 'Lisibles, vérifiables',
    weak: 'Ne trouvent que ce qu\'on leur demande',
  },
  {
    title: 'Météo (contexte)',
    question: 'Le gros temps peut-il l\'expliquer ?',
    body: "N'entre pas dans les modèles. Une alerte de manœuvre pendant une heure de gros temps (au-delà du 95ᵉ centile) est marquée « expliquée par la météo », jamais effacée.",
    strong: 'Écarte les manœuvres dues à la mer',
    weak: 'Ne juge pas les autres variables',
  },
];

/** How to read each detector, folded by default. */
export function ModelGuide() {
  return <details className="guide panel-card wide">
    <summary><h2>Comment lire les signaux</h2><span className="sub">Deux modèles, des règles, la météo en contexte : chacun répond à une autre question</span></summary>
    <div className="guide-grid">
      {GUIDE.map(g => <section key={g.title} className="guide-card">
        <h3>{g.title}</h3>
        <p className="guide-question">« {g.question} »</p>
        <p>{g.body}</p>
        <dl><dt>Fort sur</dt><dd>{g.strong}</dd><dt>Limite</dt><dd>{g.weak}</dd></dl>
      </section>)}
    </div>
    <p className="sub">Un navire mérite d'être regardé quand plusieurs colonnes s'allument en même temps. Aucun signal ne dit « illicite ».</p>
  </details>;
}

const METHOD_LABELS: Record<string, string> = { imo: 'par IMO', mmsi: 'par MMSI', name: 'par nom' };

/** One card per nature (never summed): vessels per match method as bars, pending reviews apart. */
export function ListCards({ cards }: { cards: ListCard[] }) {
  if (cards.length === 0) return <p className="empty">Aucune correspondance (lancer le DAG ais_referentials).</p>;
  const max = Math.max(1, ...cards.flatMap(c => c.methods.map(m => m.vessels)));
  return <div className="list-cards">
    {cards.map(card => <section key={card.nature} className="list-card">
      <h3>{NATURE_LABELS[card.nature]}</h3>
      <ul className="bar-list">
        {card.methods.map(m => <li key={m.method} title={`${m.vessels} navires ${METHOD_LABELS[m.method]}, ${m.pending} à revoir`}>
          <span className="bar-label">{METHOD_LABELS[m.method] ?? m.method}</span>
          <span className="bar-track"><span className="bar" style={{ width: `${(m.vessels / max) * 100}%` }} /></span>
          <span className="bar-value">{fmtCount(m.vessels)}</span>
        </li>)}
      </ul>
      <p className="sub">
        {card.nature === 'sanction' && card.russia > 0 && <>dont régime russe : {fmtCount(card.russia)} · </>}
        sur une flotte de {fmtCount(card.fleet)} navires{card.snapshot ? ` · snapshot ${card.snapshot}` : ''}
      </p>
    </section>)}
  </div>;
}
