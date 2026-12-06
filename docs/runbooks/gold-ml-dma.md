# Gold ML DMA : historique puis enrichissement quotidien

Jeu de données **séparé** du temps réel Corne de l'Afrique : archives AIS de l'autorité maritime
danoise (eaux danoises) pour le ML. Plan et décisions : `docs/architecture/gold-ml-audit-et-plan.md`.

## Ce qui est livré (sans météo)

Bronze (ZIP d'origine + checksum) -> Silver (Parquet typé UTC, drapeaux qualité, doublons retirés)
-> Gold ML (Parquet par jour : features cinématiques, coupures, sauts de position)
-> événements (coupures AIS, candidats STS, indicateurs d'identité)
-> Postgres (`ml.gold_vessel_day`, `ml.dark_events`, `ml.sts_candidates`, `ml.identity_events`).
La table `ml.dma_ingestion_manifest` suit chaque jour et chaque couche.

Pas encore couvert : jointure météo, rapprochement de sanctions, score de risque, modèles et SHAP
(étapes 1 pour la météo et les référentiels, puis 5 à 7 du cahier des charges).

## Si le manifeste existe déjà (premier déploiement avant l'ajout des événements)

`ensure()` ne modifie pas une table existante. Dans ce cas, exécuter une fois :

```sql
alter table ml.dma_ingestion_manifest
  add column if not exists events_status varchar(16) not null default 'pending',
  add column if not exists rows_events bigint;
```

Puis relancer `ais_dma_backfill` : les jours dont la couche `events` n'est pas `ok` sont
retraités à partir du Gold, sans retéléchargement.

## Avant le premier lancement : vérifier la source

Les URL et le nommage des archives n'ont **pas** été vérifiés. Renseigner dans l'environnement :

```bash
DMA_BASE_URL=<répertoire des archives, vérifié dans le listing>
DMA_ARCHIVE_PATTERN=aisdk-{day:%Y-%m-%d}.zip   # à ajuster (sous-dossier par année, etc.)
DMA_START_DATE=2025-01-01
```

Puis, depuis le conteneur Airflow ou en local :

```bash
python -m services.dma_pipeline.src.ais_dma.cli verify-source --day 2025-01-01   # HEAD, sans téléchargement
python -m services.dma_pipeline.src.ais_dma.cli process-day --day 2025-01-01     # 1 jour complet : benchmark
```

Relever sur ce premier jour : durée de chaque couche, taille du ZIP, du Silver et du Gold, mémoire
maximale, dialecte du CSV (délimiteur, nombre de colonnes), fuseau des horodatages
(`DMA_SOURCE_TZ`, UTC par défaut, à confirmer dans la documentation de la source), nombre
d'événements par jour (en particulier les candidats STS, voir les limites).

## Exploitation

1. Déclencher le DAG `ais_dma_backfill` (manuel). Il traite jour après jour, saute les jours
   terminés, s'arrête au premier échec ; le relancer reprend à ce jour.
2. Suivre : `cli status` (état par jour et premier jour incomplet).
3. Quand le backfill est terminé, **activer** `ais_dma_daily` (créé en pause). Il traite la veille
   chaque jour avec les mêmes tâches, avec 6 reprises espacées de 2 h si l'archive n'est pas publiée.
4. Si l'historique a un trou, `ais_dma_daily` échoue avec `ContinuityError` et ne traite rien :
   corriger avec `cli backfill`, puis relancer.
5. Rejouer un jour : `cli process-day --day AAAA-MM-JJ --force` (les partitions sont remplacées,
   aucun doublon). Les états de passage (dernier message, dernière identité) étant calculés jour
   après jour, rejouer un jour ancien impose de rejouer les suivants (`cli backfill --start ... --force`).

## Réglages (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `DMA_STORAGE_BACKEND` / `DMA_STORAGE_URI` | `minio` / `s3://ais` | Stockage (`bronze_dma/`, `silver_dma/`, `gold_ml/`) |
| `DMA_GAP_THRESHOLD_SECONDS` | 3600 | Silence à partir duquel un message est marqué coupure AIS |
| `DMA_JUMP_SPEED_KNOTS` | 50 | Vitesse calculée à partir de laquelle un saut de position est marqué |
| `DMA_STS_BIN_SECONDS` | 600 | Résolution temporelle du détecteur de candidats STS |
| `DMA_STS_MAX_DISTANCE_M` | 500 | Distance maximale entre deux navires « proches » |
| `DMA_STS_MAX_SOG_KNOTS` | 3 | Vitesse maximale des deux navires « lents » |
| `DMA_STS_MIN_DURATION_SECONDS` | 3600 | Durée minimale de proximité pour un candidat |
| `DMA_SOURCE_TZ` | UTC | Fuseau des horodatages du CSV |
| `DMA_TMP_DIR` | système | Dossier du téléchargement temporaire (prévoir la taille d'un ZIP) |

Les seuils sont des réglages de détection, pas des preuves : une coupure, une proximité ou un
changement de nom n'établit ni intention ni infraction (cahier des charges, §2). Chaque événement
porte son détecteur, sa version, ses paramètres et sa source.

## Les événements

- **`dark_events`** : un navire silencieux au moins `DMA_GAP_THRESHOLD_SECONDS` entre deux de ses
  messages. Rattaché au jour du message qui met fin à la coupure. Grâce à l'état du dernier message
  de chaque navire, une coupure de plusieurs jours est détectée à la réapparition.
- **`sts_candidates`** : deux navires lents et proches de façon prolongée. Un candidat n'est pas un
  transfert de cargaison.
- **`identity_events`** : `changed` (une valeur diffère de la dernière connue pour le même MMSI),
  `multiple_values_same_day`, `imo_shared_by_several_mmsi`. Comparaison insensible à la casse.

## Limites connues

- Les messages sans position valide ou au MMSI invalide sont conservés en Silver
  (`is_quarantined`) mais exclus du Gold ; les lignes illisibles sont comptées
  (`rows_malformed`) et non stockées.
- Les messages dont l'horodatage sort du jour de l'archive sont gardés dans la partition de
  l'archive et marqués (`quality_flags`, bit 2).
- Une coupure peut refléter la couverture des récepteurs, pas le comportement du navire ; une
  coupure de plusieurs mois (navire sorti de la zone) est aussi un événement : filtrer sur `duration_s`.
- Les candidats STS incluent les navires au mouillage, au port ou en file d'attente : aucune zone
  d'exclusion (ports, mouillages) n'est encore appliquée, attendre un grand nombre de faux positifs
  à filtrer. Une proximité qui traverse minuit est coupée en deux candidats.
- Un changement d'identité peut être une erreur de saisie ou un renommage légitime.
- Un jour est traité en mémoire (Arrow, jamais pandas) : à valider par le benchmark d'un jour.
