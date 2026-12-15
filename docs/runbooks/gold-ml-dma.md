# Gold ML DMA : historique puis enrichissement quotidien

Jeu de données **séparé** du temps réel Corne de l'Afrique : archives AIS de l'autorité maritime
danoise (eaux danoises) pour le ML. Plan et décisions : `docs/architecture/gold-ml-audit-et-plan.md`.

Mention obligatoire de la source (conditions DMA) : *Contains data from the Danish Maritime
Authority that is used in accordance with the conditions for the use of Danish public data.*
Météo : Open-Meteo (CC BY 4.0), servi par une instance auto-hébergée (voir Météo).

## Lancer le Gold ML complet (données + modèles)

0. **Ressources Docker** : un jour DMA demande ~3,5 Go de RAM en pointe, en plus du reste de la
   pile. Avec Colima : `colima stop && colima start --cpu 6 --memory 10`. Prévoir ~1 Go libre dans
   la VM pour l'archive du jour (supprimée ensuite) ; le compact garde quelques Mo par jour.
1. **Démarrer** : `docker compose up -d --build` (ne pas utiliser `down -v`, qui efface MinIO et
   Postgres, ni `--no-cache`, qui retélécharge toutes les dépendances).
2. **Historique** : Airflow (`http://localhost:8080`) → DAG `ais_dma_backfill` → *Trigger* (paramètres
   `start` / `end` facultatifs). Il reprend seul après une interruption. Suivi :
   `docker compose exec airflow-scheduler bash -c "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli status"`
   ou `http://localhost:8000/api/v1/ml/status`. Durée : ~2 min de calcul par jour + le
   téléchargement (~630 Mo/jour) ; sur une connexion lente (VPN), c'est le téléchargement qui domine.
3. **Listes de sanctions** : DAG `ais_referentials` → *Trigger* (puis tous les jours à 07:00).
4. **Exploration, puis entraînement** : d'abord
   `python -m services.dma_pipeline.src.ais_dma.cli explore --zone <zone>` (rapport
   `ml_artifacts/<zone>/reports/eda/`, voir « Explorer et nettoyer avant d'entraîner ») ; puis
   DAG `ais_ml_training` → *Trigger* avec `zone`, `version` (ex. `v1`) et `arch`
   (`lstm` ou `attention`). Zone `danish_waters` : il faut l'historique jusqu'au 2026-11-30.
   Pour de premiers modèles rapides : backfill du 2025-01-01 au 2025-03-31 seulement, puis zone
   `danish_waters_q1_2025`. Résultats et comparaison des versions : MLflow `http://localhost:5000`.
5. **Mise en service des modèles** : dans `.env`, ajouter
   `DMA_MODEL_ZONE=<zone>`, `DMA_IFOREST_VERSION=<version>`, `DMA_SEQUENCE_VERSION=<version>`,
   et leurs empreintes `DMA_IFOREST_SHA256` / `DMA_SEQUENCE_SHA256` (affichées par la commande
   `models` ; avec `DMA_REQUIRE_MODEL_DIGEST=true`, un modèle sans empreinte épinglée est refusé),
   puis `docker compose up -d` (recharge Airflow) et noter l'historique :
   `docker compose exec airflow-scheduler bash -c "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli rescore --start 2025-01-01 && python -m services.dma_pipeline.src.ais_dma.cli risk-profile"`.
6. **Quotidien** : dans Airflow, activer `ais_dma_daily` (créé en pause) une fois le backfill fini.
7. **Résultats** : onglet « Gold ML » de `http://localhost:5173/#gold-ml`, API
   `http://localhost:8000/api/v1/ml/...`, fichiers dans MinIO (`http://localhost:9001`, bucket `ais`).
   Les navires sont triés par défaut par heures d'alerte **non expliquées par la météo**
   (`order=unexplained`) ; la colonne « Météo » donne les heures expliquées sur le total. La fiche
   d'un navire montre, pour chaque modèle, les variables qui le rendent inhabituel (contribution
   SHAP pour la forêt, erreur de reconstruction pour la séquence) avec leur valeur, et un
   graphique des heures d'alerte par jour (non expliquées / expliquées par la météo) avec les
   heures de gros temps, les rafales et les vagues maximales rencontrées (tableau en dessous).
   La liste a deux onglets (`category=behaviour|ais_quality`) : **Comportement**, et **Qualité
   des données AIS** pour les navires dont chaque modèle en alerte est mené, à son heure la plus
   haute, par la part de messages douteux (`ais_quality_driven`). Ces derniers alertent souvent
   toutes les heures : c'est un émetteur ou une saisie à corriger, pas un comportement. Leurs
   alertes restent comptées partout, elles sont seulement rangées à part.
   Ces colonnes viennent du profil version 3 : relancer `risk-profile` après une mise à jour.

## Ce qui est livré

Bronze (ZIP téléchargé en temporaire, vérifié puis supprimé ; empreintes au manifeste)
-> Silver (Parquet typé UTC, drapeaux qualité, doublons retirés)
-> Gold ML (Parquet par jour : features cinématiques, coupures, sauts de position)
-> événements (coupures AIS, candidats STS, indicateurs d'identité)
-> météo (Open-Meteo ERA5 + Marine jointe à chaque observation, sans fuite du futur)
-> Postgres (`ml.gold_vessel_day`, `ml.dark_events`, `ml.sts_candidates`, `ml.identity_events`).
La table `ml.dma_ingestion_manifest` suit chaque jour et chaque couche ; les colonnes ajoutées
par une nouvelle version sont créées automatiquement au démarrage (aucun `ALTER` manuel), et les
jours déjà traités ne calculent que les nouvelles couches, sans retéléchargement.

Puis `features` (une ligne par navire et par heure, `gold_ml/vessel_hour/`) et `score` (modèles
épinglés, `gold_ml/scores/`, résumé par navire et par jour dans `ml.vessel_scores_day`).

Puis, après chaque jour et chaque rapprochement (`cli risk-profile`, tâche `risk_profile` des DAGs
`ais_dma_daily` et `ais_referentials`), sur les `DMA_RISK_WINDOW_DAYS` derniers jours :

- `ml.vessel_risk_profile` : une ligne par navire, **dimensions séparées** — anomalie ML (max et
  heures en alerte par modèle, variables SHAP), coupures AIS, sauts de position, candidats STS
  gardés / exclus, événements d'identité, correspondances par nature (sanction avec autorités et
  confiance, signalement tiers, détention), régime russe, statut de revue, sources. Une
  correspondance rejetée en revue ne compte plus. Aucune colonne ne qualifie un navire d'illicite.
- `ml.kpi_daily` : navires observés et notés (dénominateurs), part en alerte ML, coupures, STS
  gardés / exclus, identité, sauts de position — historique conservé jour par jour.
- `ml.kpi_sanctions` : correspondances par nature × statut de revue × méthode, avec la taille de la
  flotte ; « sanction », « signalement tiers » et « régime russe » ne sont jamais additionnés.
(suivi : `docs/architecture/gold-ml-audit-et-plan.md` §5).

## Ce qui est conservé (décision du 2026-12-06)

Un jour complet (toutes les couches `ok` ou `disabled`) ne garde que le compact : `vessel_hour`,
événements, scores, agrégats `vessel_day`, états de passage et cache météo (quelques Mo/jour).
Le Silver, le Gold observation et la météo jointe (~490 Mo/jour mesurés) sont supprimés et le
manifeste passe `detail_status=purged`. Si une couche qui lit ce détail doit être refaite (nouveau
code de features, `--force`), le jour est rejoué depuis l'archive retéléchargée et vérifiée par son
SHA-256 ; une re-notation (`rescore`) n'en a pas besoin. Un jour dont la météo est `partial` garde
son détail jusqu'à ce qu'elle soit complète. `DMA_KEEP_DETAIL=true` garde tout.

## Source et conservation des archives

La source est vérifiée (`docs/cdc-v2/01-sources.md`) et configurée par défaut : bucket
`http://aisdata.ais.dk.s3.eu-central-1.amazonaws.com`, préfixe `2025/` jusqu'au 2025-02-26.
Le ZIP d'un jour est téléchargé dans `DMA_TMP_DIR` (prévoir ~1 Go), vérifié (taille, CRC de
chaque membre), transformé, puis **supprimé** (décision D3). Le manifeste garde l'URL, la taille,
le SHA-256, l'ETag et le CRC64NVME publiés par S3. Si Silver doit être reconstruit, l'archive est
retéléchargée et son SHA-256 comparé au manifeste : une différence arrête le jour (la source a
changé ; relancer avec `--force` après analyse). `DMA_KEEP_ARCHIVES=true` conserve les ZIP dans
`bronze_dma/` (455 Go pour 2025–2026).

Contrôle rapide, puis benchmark d'une journée :

```bash
python -m services.dma_pipeline.src.ais_dma.cli verify-source --day 2025-01-01   # HEAD, sans téléchargement
python -m services.dma_pipeline.src.ais_dma.cli process-day --day 2025-01-01     # 1 jour complet
```

Relever sur ce premier jour : durée de chaque couche, taille du ZIP, du Silver et du Gold, mémoire
maximale, nombre d'événements par jour (en particulier les candidats STS, voir les limites).

## Météo

Pour chaque observation Gold, la valeur horaire de la cellule de grille (`DMA_WEATHER_GRID_DEG`,
0,25° par défaut, la résolution d'ERA5) valide au début de son heure, donc jamais postérieure au
message. Seules les cellules de `DMA_WEATHER_BBOX` sont demandées (par défaut la bbox de la zone
`danish_waters` élargie de 0,5°, pour qu'une heure-navire retenue par le filtre de zone, sur sa
position moyenne, ait la météo de toutes ses observations) ; les observations hors bbox restent
`missing` sans rendre le jour `partial`. Jusqu'au 2025-06-30, la météo a été demandée pour toutes
les cellules : mêmes valeurs dans la zone. Chaque ligne de `gold_ml/weather/date=…` garde l'heure de validité, l'écart
(`weather_lag_s`), la distance au point de grille, la méthode, la version et un indicateur
`era5_missing` / `marine_missing`. Les valeurs sont mises en cache par source et par mois
(`bronze_weather/<source>/grid=<pas>/month=AAAA-MM/`) : une cellule n'est demandée qu'une fois
par mois. `DMA_WEATHER_CACHE_ONLY=true` rejoue la jointure à partir du cache seul, sans appel :
pour retraiter des jours déjà enrichis sans dépenser de quota.

- La visibilité n'existe pas en historique (étape 1) : elle n'est pas demandée.
- ERA5 est publié avec ~5 jours de retard : les heures non publiées ne sont pas mises en cache, le
  jour est marqué `partial` et le DAG quotidien le reprend pendant `DMA_WEATHER_REFRESH_DAYS`.
- Sur terre, Marine renvoie des valeurs nulles : la ligne n'est pas `missing`, la valeur est nulle.
- Quota gratuit (usage non commercial, 10 000 appels/jour, chaque point compte, une période de plus
  de 2 semaines compte plusieurs fois ; ~1 100 à 1 300 cellules par source dans la bbox,
  soit environ 5 000 appels par mois traité) :
  - quota journalier ou horaire épuisé : l'étape météo échoue (`failed`) et le backfill s'arrête,
    car un jour ancien `partial` serait définitif ; relancer après la remise à zéro (minuit UTC) ;
  - autre refus (panne, limite par minute après relances) : le jour reste `partial` sans bloquer
    le reste. Reprendre plus tard : `cli refresh-weather --start AAAA-MM-JJ --end AAAA-MM-JJ`.
- `DMA_WEATHER_SOURCES=` (vide) désactive la météo (statut `disabled`).

### Serveur Open-Meteo auto-hébergé (sans quota)

Dans la stack, la météo est demandée au service `open-meteo` (`DMA_WEATHER_API_URL=http://open-meteo:8080`,
défini dans `docker-compose.yml`) : le serveur officiel d'Open-Meteo, qui répond `/v1/archive` et
`/v1/marine` exactement comme l'API publique, sans quota. `open-meteo-sync`
(`docker/open-meteo/sync.sh`) le remplit depuis le bucket open-data d'Open-Meteo
(`s3://openmeteo`, CC BY 4.0) avec seulement ce que l'API publique utilise pour nos variables :

| Modèle | Variables stockées | Sert |
|---|---|---|
| `copernicus_era5` | vent u/v 10 m, rafales, pression, température 2 m | `models=era5` de `/v1/archive` |
| `meteofrance_wave` | hauteur, direction, période des vagues, houle | best match de `/v1/marine` |
| `meteofrance_currents` | courant u/v | best match de `/v1/marine` |
| `copernicus_dem90` (bandes `lat_52` à `lat_60`) | altitude 90 m | choix de la cellule et correction de température |

La synchro se limite à `OPEN_METEO_BBOX` (52,1.5,60.5,18.5 : bbox météo + 1°, sinon les cellules
du bord, que l'API va chercher chez le voisin, reviennent nulles) et aux fichiers des
`OPEN_METEO_PAST_DAYS` derniers jours (760 : depuis le début du backfill). Elle occupe ~1 Go (dont
0,9 Go de relief) et prend de 10 à 40 min au premier démarrage, puis vérifie les nouveaux fichiers
toutes les `OPEN_METEO_REPEAT_MINUTES` (360).

Vérifié le 2026-12-11 sur juillet 2025 : 300 cellules ERA5 et 150 cellules Marine prises au
hasard dans le cache de l'API publique, valeurs identiques à 100 % (écart maximal 0,0).

- **Attendre la fin de la première synchro** avant de lancer un traitement :
  `docker compose logs open-meteo-sync | grep "files completed"` doit lister les trois modèles.
  Sinon le serveur répond des valeurs nulles, et un jour ancien `partial` est définitif.
- `DMA_WEATHER_API_URL=` (vide, dans `.env`) revient à l'API publique et à son quota.
- Un départ du backfill avant `today - OPEN_METEO_PAST_DAYS` demande d'augmenter
  `OPEN_METEO_PAST_DAYS` (`--year` n'est pas utilisé : il télécharge des années entières).

## Référentiels et rapprochement de sanctions

DAG `ais_referentials` (07:00, indépendant des DAGs AIS) :

1. `cli refresh-referentials` : télécharge la liste britannique (FCDO), la liste SDN de l'OFAC et
   OpenSanctions `maritime`. Chaque fichier est conservé tel quel dans
   `referentials/<source>/date=AAAA-MM-JJ/` avec un `snapshot.json` (autorité, URL, date de
   récupération, date du rapport, SHA-256) et enregistré dans `ml.referential_snapshots`.
2. `cli match-sanctions` : rapproche l'état d'identité du dernier jour traité (tous les navires
   vus depuis le début de l'historique) du dernier snapshot → `ml.sanctions_matches` (table
   remplacée) et `gold_ml/sanctions_matches/`.

Règles (explicables, dans cet ordre) : IMO identique (confiance 0,95 si les noms concordent,
sinon 0,8 et revue) ; même MMSI (0,6, revue) ; même nom normalisé si le navire n'émet pas d'IMO
(0,3, revue). Chaque correspondance garde sa `nature` :

| `nature` | Sens | Origine |
|---|---|---|
| `sanction` | Désignation par une autorité nommée (`authority`) | UK, OFAC ; UE (JO), ONU 1718, Canada, Suisse via OpenSanctions |
| `shadow_fleet_flag` | Classement « flotte fantôme » fait par un tiers : **pas une sanction** | OpenSanctions (`mare.shadow`) |
| `port_state_detention` | Immobilisation par un contrôle de l'État du port | MoU de Tokyo, mer Noire, Abuja… |
| `context` | Autre mention (personne d'intérêt, avertissement) | OpenSanctions |

Le statut est celui de la date du snapshot (`snapshot_date`), pas un statut historique ; l'OFAC
ne publie pas de date de désignation. Les propriétaires / opérateurs / liens (`linked_entities`)
sont recopiés tels que publiés : aucune affiliation n'est déduite.

Revue humaine (historique en ajout seul, jamais écrasé ; un nouveau snapshot ne l'efface pas car
`match_id` est stable) :

```bash
python -m services.dma_pipeline.src.ais_dma.cli review --match-id <id> --status rejected \
  --reviewer <nom> --comment "coque différente"
```

Statuts : `confirmed`, `rejected`, `needs_information`, `pending`. La vue
`ml.sanctions_matches_reviewed` donne chaque correspondance avec sa dernière décision.

## Explorer et nettoyer avant d'entraîner

L'ordre est fixe : **exploration → nettoyage → entraînement**. La commande `explore` profile les
entrées des modèles sur une période (par défaut la période d'entraînement) et range un rapport
JSON à côté des versions : valeurs manquantes et nulles, quantiles, valeurs physiquement
impossibles, part des heures signalées par la qualité AIS et ce qui les distingue des heures
propres, heures à l'arrêt, couverture par navire, variables redondantes (Spearman ≥ 0,9).

```bash
docker compose exec airflow-scheduler bash -c "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli explore --zone danish_waters"
```

Ce que dit l'exploration de 2025 (730 000 heures-navire échantillonnées, 365 jours, 41 557 navires) :

| Constat | Chiffre | Conséquence (nettoyage v1, `ml/cleaning.py`) |
|---|---|---|
| Heures à l'arrêt (`sog_max` < 0,5 nd) | 66 % ; écart cap/route médian 86° à l'arrêt contre 3° en route | À l'arrêt, le cap GPS est du bruit : changements de cap mis à 0, écart cap/route manquant |
| Vitesse calculée entre deux positions > 80 nd | 7,1 % des heures (max 2,6·10⁷ nd) | Sauts de récepteurs : la taille est plafonnée à 80 nd (et la distance à 80 nd·1 h), le saut reste visible (`n_jumps`) |
| Vitesse déclarée > 60 nd | 0,05 % (surtout 102,3 = « non disponible ») | Valeur manquante |
| Heures dont plus de la moitié des positions sont signalées | 0,4 % | Exclues de l'apprentissage, toujours notées (catégorie « qualité des données AIS ») |
| Navires vus moins de 24 h | 23 % des navires, 0,3 % des heures | Gardés (fenêtres masquées) |
| Variables redondantes | `sog_mean`/`sog_max` 0,98, rafales/vent 0,95, vitesse calculée/incohérence 0,94 | Gardées (forêt et autoencodeur y sont peu sensibles), à surveiller |

Les corrections s'appliquent **à l'identique à l'entraînement et à la notation** (sinon le modèle
verrait en production des valeurs qu'il n'a jamais apprises) ; l'exclusion ne joue qu'à
l'apprentissage. Le modèle enregistre `params.cleaning` (version des règles) et
`metrics.cleaning` (lignes lues, gardées). Les versions antérieures (forêt v2, attention v4),
entraînées sur données brutes, restent notées sans correction.

**Bruit.** Les données réelles sont déjà bruitées ; on ne leur en ajoute pas pour les « salir ».
On s'en sert de deux façons :

- **Autoencodeur débruiteur** (`--noise`, ex. 0,1) : à l'entraînement, un bruit gaussien est
  ajouté aux entrées mises à l'échelle, la cible reste la fenêtre propre. Le réseau apprend la
  structure du comportement plutôt que le bruit.
- **Test de robustesse** (`evaluate-models`) : chaque candidat note aussi une copie plus bruitée
  des fenêtres d'évaluation (valeurs AIS ±5 %, 10 % des heures passées supprimées). Si son
  classement change trop (Spearman < 0,8), il est écarté comme « fragile », comme un modèle
  instable d'une graine à l'autre.

## Modèles (Isolation Forest, séquences, MLflow)

Configuration par zone : `config/ml/zones/<zone>.json` (source, emprise, périodes
train < validation < test sans chevauchement, échantillonnage, quantile d'alerte). Une nouvelle
zone ou source s'ajoute par un fichier, sans toucher au code.

Échantillonnage de `danish_waters` : 5 000 heures-navire par jour au plus (1,8 M en
entraînement, 0,76 M en validation, 0,92 M en test). Chaque jour est converti en matrice dès sa
lecture ; l'ajustement scikit-learn (imputation, mise à l'échelle, forêt) prend environ 5 fois
la matrice en pointe. À 20 000 par jour (7,3 M en entraînement), le worker dépassait la mémoire
de la VM (12 Go). Les arbres ne voient de toute façon que 256 à 1 024 lignes chacun.

Entraînement (DAG manuel `ais_ml_training`, ou CLI) — il ne change **jamais** ce que le pipeline
quotidien utilise :

```bash
cli evaluate-models --zone danish_waters                          # quel modèle ? (DAG ais_ml_model_selection)
cli train-iforest  --zone danish_waters --version if-2026-12-06   # AIS seul
cli train-sequence --zone danish_waters --version seq-2026-12-06 --arch lstm   # ou attention
cli models --zone danish_waters
```

- **La météo est un contexte, jamais une anomalie** (décision du 2026-12-13) : un changement de
  cap ou de vitesse par gros temps peut être un évitement légitime, alors qu'une tempête seule
  n'est pas un comportement de navire. En entrée de l'Isolation Forest, la météo faisait isoler
  les heures de tempête (pression, vagues et rafales en tête du SHAP global de la version `v1`).
- Isolation Forest : variables AIS seules (`--weather-input` pour comparer avec la météo en
  entrée) ; plusieurs réglages, gardé celui dont les scores de validation sont les plus
  stables entre deux graines ; seuil = quantile de validation ; SHAP global dans les métriques,
  SHAP local (3 variables) pour chaque heure en alerte.
- Gros temps : une heure dont le vent moyen, les rafales, les vagues ou la houle atteignent le
  95e centile de la période d'entraînement (seuils dans `params.weather_thresholds` de la
  version) ; `rough_weather` dans les scores. Une alerte dont la première variable SHAP est une
  manœuvre (vitesse, cap, écart cap/route, giration) par gros temps est marquée
  `iforest_weather_explained` : gardée et affichée, avec une priorité moindre, jamais supprimée
  (`iforest_weather_explained_hours` par navire et par jour). La destination déclarée n'est pas
  encore prise en compte (absente de Gold).
- Séquences : fenêtres de 24 h se terminant à l'heure notée (jamais d'heure future), heures
  absentes masquées ; LSTM-AE ou encodeur à attention, sur les variables AIS seules. Chaque
  alerte est expliquée par les 3 variables de sa dernière heure les plus mal reconstruites
  (`sequence_top_features`), puis croisée avec la météo comme celles de l'Isolation Forest :
  menée par une manœuvre par gros temps, elle est marquée `sequence_weather_explained`
  (`sequence_weather_explained_hours` par navire et par jour). La météo en entrée du modèle
  (version `v2`, `--weather-input` pour comparer) donnait une erreur plus haute que l'AIS seul.
- Fenêtres d'entraînement : les fins de fenêtre (500 par jour) sont tirées d'abord, puis seules
  leurs fenêtres sont construites (quelques minutes, contre 1 h 30 quand toutes les fenêtres du
  jour étaient construites puis tirées).
- **Aucune vérité terrain** : les métriques sont des stabilités, taux d'alerte et erreurs de
  reconstruction, jamais une précision. Un score élevé signifie « inhabituel », pas « illicite ».

### Régler et choisir un modèle sans vérité terrain (`evaluate-models`)

Quatre familles sont réglées puis comparées sur les **mêmes fenêtres** des périodes
d'entraînement et de validation (200 fenêtres par jour) ; la période de test n'est jamais lue
(elle ne sert qu'au rapport du modèle retenu, par `train-*`) :

| Famille | Entrées | Hyperparamètres essayés |
|---|---|---|
| `iforest` | AIS de l'heure | arbres 100/300, échantillon 256/512/1 024, variables 50/70/100 % |
| `lstm` | AIS des 24 h | taille cachée 16/32/64, taux d'apprentissage 1e-3/3e-3 |
| `lstm_weather` (multimodal) | AIS + météo des 24 h, AIS reconstruit | idem |
| `attention` | AIS des 24 h | taille cachée 32/64, taux d'apprentissage 3e-4/1e-3 |

Les réseaux utilisent Adam, l'écrêtage du gradient (norme 1) et l'arrêt anticipé (10 passes au
plus, arrêt après 2 passes sans progrès sur les 10 % derniers jours d'entraînement, meilleurs
poids gardés).

1. **Validation croisée temporelle à fenêtre croissante** (4 plis) : la première moitié de la
   période est toujours apprise, la seconde est coupée en blocs consécutifs ; chaque bloc est
   évalué par un modèle appris sur tous les jours d'avant, jamais sur le passé (pas de plis
   aléatoires : des heures voisines d'un même navire seraient des deux côtés).
2. **Réglage par « successive halving »** : chaque configuration est essayée sur le dernier pli
   (le plus de données, le plus proche de la production) ; les 2 meilleures de chaque famille
   passent tous les plis ; la meilleure en moyenne représente sa famille.
3. **Anomalies injectées** dans la dernière heure de 10 % des fenêtres du bloc, à hauteur du
   99,5e centile des heures d'entraînement : pic de vitesse, saut de position, coupure AIS,
   manœuvre brusque, et arrêt brutal en pleine route (normal pour une heure seule, anormal au
   vu des heures d'avant : seul un modèle de séquences peut le voir). Par type et en moyenne :
   AUC ROC, précision moyenne (AP) et rappel à 1 % de fausses alertes.
4. **Météo** : au seuil de 1 % d'alertes, taux d'alerte par gros temps divisé par le taux par
   temps calme, brut puis après le croisement (alertes expliquées par la météo mises de côté) ;
   proche de 1, le modèle n'alerte pas sur les tempêtes. C'est la mesure qui départage le
   multimodal et le croisement après coup.
5. **Stabilité** : le dernier pli est réappris avec une autre graine ; corrélation de rang des
   scores et recouvrement (Jaccard) du 1 % d'alertes.

Règle de choix : parmi les meilleurs de chaque famille, les stables (Spearman ≥ 0,8) dont l'AP
moyenne est à moins d'une erreur-type de la meilleure ; parmi eux, le plus simple (Isolation
Forest, LSTM, LSTM multimodal, attention). Rapport : `ml_artifacts/<zone>/reports/model-selection/
<date>.json` et MLflow (run `model-selection`). Puis entraîner la configuration retenue :

```bash
cli train-iforest  --zone danish_waters --version v3 --params '{"n_estimators": 100, "max_samples": 512, "max_features": 0.7}'
cli train-sequence --zone danish_waters --version v4 --arch attention --hidden 64 --lr 0.001
```

**Résultat du 2026-12-13** (`danish_waters`, 4 plis de 2025-09-16 à 2026-05-31, 34
configurations, 3 h 13 sur le Mac) — moyenne ± erreur-type sur les plis :

| Meilleure configuration | AP | AUC | Rappel à 1 % | Arrêt brutal (AP) | Coupure AIS (AP) | Gros temps / calme, brut → croisé | Spearman / Jaccard top 1 % |
|---|---|---|---|---|---|---|---|
| `iforest` 100 arbres, 512, 70 % | 0,616 ± 0,009 | 0,926 | 0,56 | 0,02 | 0,49 | 1,32 → 1,13 | 0,98 / 0,84 |
| `lstm` 64, 3e-3 | 0,682 ± 0,012 | 0,969 | 0,56 | 0,27 | 0,53 | 0,65 → 0,35 | 0,95 / 0,27 |
| `lstm_weather` 64, 3e-3 | 0,668 ± 0,014 | 0,970 | 0,53 | 0,24 | 0,53 | 0,71 → 0,35 | 0,96 / 0,30 |
| **`attention` 64, 1e-3** | **0,705 ± 0,013** | 0,960 | **0,59** | **0,50** | 0,32 | 1,01 → 0,72 | 0,90 / 0,58 |

- **Retenu : attention (taille 64, lr 1e-3)**, seul dans l'erreur-type de la meilleure AP et
  stable. Il voit deux fois mieux l'arrêt brutal (la raison d'être d'un modèle de séquences),
  mais moins bien la coupure AIS (que les événements « coupures » couvrent déjà à part).
- **Le multimodal n'apporte rien** : AIS + météo en entrée (`lstm_weather`) fait jeu égal avec
  le LSTM AIS seul, et le croisement après coup donne le même ratio gros temps / calme (0,35).
- **L'Isolation Forest alerte davantage par gros temps** (1,32) : le croisement le ramène à 1,13.
  100 arbres valent 300 (écart dans le bruit) : `v2` est gardée.
- Les réseaux ont presque tous fait les 10 passes : l'arrêt anticipé ne s'est pas déclenché, et
  la taille 64 est le bord de la grille. Une passe plus longue ou plus large peut encore gagner.

Limites : les anomalies injectées sont celles qu'on sait décrire (un modèle bon sur elles
n'est pas forcément bon sur des comportements inconnus) ; le réglage sur le dernier pli, qui
compte aussi dans la moyenne, avantage un peu les finalistes, de la même façon pour chaque
famille.

Artefacts : `ml_artifacts/<zone>/<modèle>/<version>/` (fichier du modèle + `metadata.json` :
ordre des features, seuil, périodes, empreinte des données, versions des bibliothèques,
prédiction de référence). Une version est immuable.

MLflow (`http://localhost:5000`, service `mlflow` du compose) : chaque entraînement y est
journalisé (paramètres, métriques, SHAP global, artefacts) et ajouté au modèle enregistré
`<zone>-<modèle>` (tag `pipeline_version`). C'est l'outil de comparaison des versions ; le
pipeline quotidien n'en dépend pas. Sans `MLFLOW_TRACKING_URI`, rien n'est journalisé.

Mise en production et retour arrière :

```bash
DMA_IFOREST_VERSION=if-2026-12-06      # épingler (variables d'environnement d'Airflow)
DMA_SEQUENCE_VERSION=seq-2026-12-06
cli rescore --start 2026-06-01         # renoter les jours voulus avec les versions épinglées
```

Revenir en arrière = remettre l'ancienne version dans la variable puis `rescore`. Au chargement,
la version est refusée si elle vient d'une autre zone, d'un autre jeu de features, ou si sa
prédiction de référence ne se reproduit pas (artefact corrompu, bibliothèque changée).

## Exploitation

1. Déclencher le DAG `ais_dma_backfill` (manuel). Il traite jour après jour, saute les jours
   terminés, s'arrête au premier échec ; le relancer reprend à ce jour.
2. Suivre : `cli status` (état de chaque couche par jour et premier jour incomplet).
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
| `DMA_STS_MAX_DISTANCE_M` | 300 | Distance maximale entre les deux navires |
| `DMA_STS_MAX_SOG_KNOTS` | 2 | Vitesse maximale de chacun des deux navires |
| `DMA_STS_MIN_DURATION_SECONDS` | 14400 | Durée minimale d'un candidat (4 h) |
| `DMA_STS_MAX_SYNC_SECONDS` | 300 | Écart maximal entre les deux positions réelles d'une tranche |
| `DMA_STS_MAX_HEADING_DIFF_DEG` | 20 | Écart maximal à des caps parallèles ou antiparallèles |
| `DMA_STS_MIN_ALIGNED_SHARE` | 0.8 | Part des tranches à caps connus qui doivent être alignés |
| `DMA_STS_MAX_DISTANCE_STD_M` | 50 | Écart-type maximal de la distance sur l'événement |
| `DMA_STS_MAX_BEARING_STD_DEG` | 20 | Écart-type circulaire maximal du relèvement relatif |
| `DMA_STS_MAX_JUMP_SHARE` | 0.05 | Part de sauts de position au-delà de laquelle un MMSI est tenu pour partagé |
| `DMA_STS_SERVICE_SHIP_TYPES` | Tug, Towing, Pilot, SAR, Fishing… | Types AIS déclarés jamais candidats (liste séparée par des virgules) |
| `DMA_STS_MAX_STATIONARY_SHARE` | 0.5 | Part de la durée déclarée « Moored » au-delà de laquelle un candidat est marqué exclu |
| `DMA_STS_BUNKER_MAX_LENGTH_M` / `DMA_STS_BUNKER_MAX_DURATION_SECONDS` | 100 / 43200 | Avitaillement : petit navire (≈ 5 000 GT) contre un navire deux fois plus long, 12 h au plus |
| `DMA_STS_DRAUGHT_CHANGE_M` | 0.3 | Changement de tirant d'eau compté comme preuve |
| `DMA_STS_DARK_WINDOW_SECONDS` | 21600 | Fenêtre autour du candidat où une coupure AIS compte comme preuve |
| `DMA_STS_PORT_CELL_DEG` / `DMA_STS_PORT_MIN_MOORED` | 0.01 / 3 | Zones portuaires déduites des navires amarrés |
| `DMA_SOURCE_TZ` | UTC | Fuseau des horodatages du CSV |
| `DMA_TMP_DIR` | système | Dossier du téléchargement temporaire (prévoir la taille d'un ZIP) |
| `DMA_BASE_URL` | bucket DMA vérifié | Répertoire des archives |
| `DMA_ARCHIVE_PATTERN` / `DMA_ARCHIVE_LEGACY_PATTERN` | `aisdk-{day:%Y-%m-%d}.zip` / `{day:%Y}/aisdk-…` | Nom d'une archive, récent / ancien |
| `DMA_ARCHIVE_LEGACY_UNTIL` | 2025-02-26 | Dernier jour publié sous l'ancien nom (vide : jamais) |
| `DMA_KEEP_DETAIL` | false | Garder Silver, Gold observation et météo jointe des jours complets |
| `DMA_KEEP_ARCHIVES` | false | Conserver les ZIP dans `bronze_dma/` |
| `DMA_WEATHER_SOURCES` | `era5,marine` | Sources météo jointes (vide : désactivé) |
| `DMA_WEATHER_GRID_DEG` | 0.25 | Pas de la grille des cellules météo |
| `DMA_WEATHER_BBOX` | 2.5,53,17.5,59.5 | lon_min,lat_min,lon_max,lat_max des cellules demandées ; vide = toutes |
| `DMA_WEATHER_CACHE_ONLY` | false | Jointure depuis le cache seul, sans appel Open-Meteo |
| `DMA_WEATHER_API_URL` | (public) ; `http://open-meteo:8080` dans la stack | Serveur Open-Meteo interrogé |
| `OPEN_METEO_BBOX` | 52,1.5,60.5,18.5 | lat_min,lon_min,lat_max,lon_max synchronisés par `open-meteo-sync` |
| `OPEN_METEO_PAST_DAYS` | 760 | Ancienneté maximale des fichiers synchronisés |
| `OPEN_METEO_REPEAT_MINUTES` | 360 | Intervalle de vérification des nouveaux fichiers |
| `DMA_WEATHER_LAG_DAYS` | 10 | Heures entièrement nulles plus récentes : considérées non publiées |
| `DMA_RISK_WINDOW_DAYS` | 30 | Fenêtre du profil par navire et des KPI |
| `DMA_MODEL_ZONE` | `danish_waters` | Zone des modèles qui notent les jours |
| `DMA_IFOREST_VERSION` / `DMA_SEQUENCE_VERSION` | vide | Versions épinglées (vide : couche `score` désactivée) |
| `DMA_IFOREST_SHA256` / `DMA_SEQUENCE_SHA256` | vide | Empreintes des versions épinglées, vérifiées avant chargement |
| `DMA_REQUIRE_MODEL_DIGEST` | `false` | `true` en production : refuse un modèle sans empreinte épinglée |
| `DMA_ALLOW_HTTP` | `false` | Autorise une source d'archives en HTTP (serveur de test seulement) |
| `MLFLOW_TRACKING_URI` | `http://mlflow:5000` (compose) | Serveur MLflow ; vide : pas de journalisation |
| `DMA_REFERENTIAL_SOURCES` | `uk_fcdo,us_ofac_sdn,opensanctions_maritime` | Listes téléchargées |
| `DMA_WEATHER_REFRESH_DAYS` | 14 | Fenêtre de ré-enrichissement des jours `partial` par le DAG quotidien |

Les seuils sont des réglages de détection, pas des preuves : une coupure, une proximité ou un
changement de nom n'établit ni intention ni infraction (cahier des charges, §2). Chaque événement
porte son détecteur, sa version, ses paramètres et sa source.

## Les événements

- **`dark_events`** : un navire silencieux au moins `DMA_GAP_THRESHOLD_SECONDS` entre deux de ses
  messages. Rattaché au jour du message qui met fin à la coupure. Grâce à l'état du dernier message
  de chaque navire, une coupure de plusieurs jours est détectée à la réapparition.
- **`sts_candidates`** (module `sts`, détecteur version 3) : deux navires amarrés l'un à l'autre
  bougent ensemble ; deux voisins au mouillage non, chacun pivote autour de son ancre. La détection
  (`detect`) puis l'évaluation (`assess`) sont séparées :
  1. qualité AIS : positions marquées en Silver, sauts de position et MMSI dont plus de
     `DMA_STS_MAX_JUMP_SHARE` des positions sautent (MMSI partagé) écartés ; seules des positions
     réelles comptent : une tranche n'est retenue que si les deux navires y ont émis à moins de
     `DMA_STS_MAX_SYNC_SECONDS` l'un de l'autre, jamais de position interpolée ;
  2. signature cinématique : distance, vitesse et durée (table ci-dessus), caps parallèles ou
     antiparallèles, distance stable (écart-type) et relèvement de l'autre navire vu de l'étrave
     stable (écart-type circulaire) ; sans cap connu, seule la stabilité de la distance décide ;
  3. contexte : types de service jamais candidats ; `category` = `bunkering` pour l'avitaillement,
     `sts` sinon ; une zone portuaire ou un amarrage déclaré baisse le score et marque `excluded`,
     sans supprimer le candidat (un mouillage déclaré ne compte pas : les vrais STS s'y font) ;
  4. preuves : changement de tirant d'eau entre avant l'événement et la fin de la journée
     (`draught_change_a_m`, `draught_change_b_m`, sens opposés = la preuve la plus forte),
     coupure AIS d'un des deux dans `DMA_STS_DARK_WINDOW_SECONDS` autour (`dark_nearby`) ;
  5. `score` dans [0, 1] : 0,4 pour la signature, + 0,15 caps vérifiés, + jusqu'à 0,15 pour une
     durée de 12 h, + 0,2 tirants d'eau opposés (0,1 pour un seul), + 0,1 coupure AIS ;
     − 0,2 zone portuaire, − 0,2 amarrage déclaré. Il ne juge que l'événement : le risque des
     navires (pavillon, sanctions, historique) est évalué à part (`risk`).

  Un candidat n'est pas un transfert de cargaison.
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
- Candidats STS : ceux qui passent la signature cinématique sont **tous conservés**, y compris
  les `excluded` (`declared_moored`, `port_area`), consultables par un analyste. Faute de liste de
  ports danois accessible, une zone portuaire est une cellule (`DMA_STS_PORT_CELL_DEG`, ~1 km) où
  au moins `DMA_STS_PORT_MIN_MOORED` navires distincts se déclarent amarrés dans la journée.
  Le 2025-01-01 : 524 candidats (73 non exclus) contre 14 341 avec la règle précédente ; le
  2025-05-08 : 570 (36 non exclus) contre 33 530. Pas encore couverts : registre (GT, DWT) au lieu
  du type et de la longueur déclarés, polygones de ports et de mouillages (World Port Index),
  seuils par zone, positions sur terre ou en cercles (spoofing), imagerie satellite, classifieur
  entraîné sur des événements tranchés par des analystes, mesure précision / rappel. Un événement
  qui traverse minuit est coupé en deux candidats ; le tirant d'eau « après » est celui de la fin
  de la journée.
- Un changement d'identité peut être une erreur de saisie ou un renommage légitime.
- Un jour est traité en mémoire (Arrow, jamais pandas) : à valider par le benchmark d'un jour.
