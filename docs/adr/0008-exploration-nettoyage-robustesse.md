# ADR-0008 — Explorer et nettoyer avant d'entraîner, choisir un modèle robuste (Gold ML DMA)

- **Statut** : adopté
- **Date** : 2026-12-14
- **Remplace en partie** : [ADR-0006](0006-modele-sequence-attention.md) (versions épinglées,
  grille de réglage)
- **Lié à** : runbook [Gold ML DMA](../runbooks/gold-ml-dma.md) (section « Explorer et nettoyer
  avant d'entraîner »), rapports `reports/eda/` et `reports/model-selection/`

## Contexte

Les modèles de l'ADR-0006 étaient entraînés sur les features horaires telles que le Silver les
produit, sans étude préalable de leur distribution. Avant une mise en production, deux questions
devaient être tranchées sur les données elles-mêmes :

- **Quelles valeurs sont physiquement impossibles** et faussent l'apprentissage (un navire ne
  file pas 2,6e7 nœuds) ?
- **Le modèle tient-il quand la donnée se dégrade** (bruit de mesure, heures manquantes), ce
  qui arrive tous les jours avec l'AIS ?

## Exploration (`cli explore`, année 2025)

365 jours, 730 000 heures tirées au hasard (2 000 par jour), 41 557 navires.

| Constat | Mesure | Conséquence |
|---|---|---|
| Navires à l'arrêt | 66 % des heures | le cap n'a pas de sens à l'arrêt |
| Écart cap / route | médiane 86° à l'arrêt, 3° en route | bruit pur à l'arrêt |
| Vitesse calculée entre positions > 80 nœuds | 7,14 % des heures (max 2,6e7) | sauts de position, pas des vitesses |
| Vitesse déclarée (SOG) > 60 nœuds | 0,05 % | valeurs impossibles |
| Heures dont tous les messages sont douteux | 0,4 % | à écarter de l'apprentissage |
| Navires vus moins de 24 h | 23 % des navires, 0,28 % des heures | gardés : peu de poids |
| Paires redondantes (Spearman) | SOG moy./max 0,98 ; vent/rafales 0,95 ; vitesse calc./incohérence 0,94 ; vitesse calc./distance 0,92 | gardées : l'Isolation Forest tire ses variables au hasard, l'autoencodeur compresse |

## Décision

1. **Nettoyage v1 (`ml/cleaning.py`), en deux temps.**
   - *Corrections*, appliquées à l'entraînement **et** à la notation (sinon le modèle verrait en
     production des valeurs qu'il n'a jamais apprises) : SOG > 60 nœuds → manquant ; vitesse
     calculée et incohérence de vitesse plafonnées à 80 nœuds, distance horaire à 80 milles ;
     à l'arrêt (SOG max < 0,5 nœud), taux et maximum de changement de cap à 0 et écart
     cap/route manquant. Idempotentes, versionnées (`params.cleaning`), elles ne s'appliquent
     qu'aux modèles entraînés avec elles : `v2`/`v4` se notent comme avant.
   - *Exclusions*, à l'entraînement seulement : les heures dont plus de la moitié des messages
     sont signalés douteux (`quality_flag_rate` > 0,5). 0,43 % des heures de la forêt, 0,39 %
     des fenêtres du modèle de séquences. En notation elles restent notées et sont rangées
     à part comme alertes de qualité (ADR-0006).
2. **Test de robustesse dans la sélection.** Sur le dernier pli, chaque finaliste note aussi une
   copie dégradée (chaque valeur AIS multipliée par 1 + N(0 ; 0,05), 10 % des heures passées retirées, la dernière heure gardée). Un modèle
   dont le classement bouge trop (Spearman < 0,8) est **fragile** et écarté, comme un modèle
   instable.
3. **Grille élargie à 52 configurations** : taille cachée 128 pour le LSTM et l'attention, et un
   entraînement débruiteur (bruit 0 ou 0,1 sur les entrées) ; 30 passes au plus, arrêt après 3
   sans progrès.
4. **Modèles épinglés** : Isolation Forest `v3` (100 arbres, échantillon 1 024, toutes les
   variables) et encodeur à attention `v5` (taille 64, taux 3e-4, sans bruit), avec leurs
   empreintes SHA-256 dans `DMA_IFOREST_SHA256` / `DMA_SEQUENCE_SHA256`.

## Résultats (validation croisée, données nettoyées)

| Meilleure configuration | AP | Rappel à 1 % | Arrêt brutal | Manœuvre | Coupure AIS | Stabilité Spearman / Jaccard | Robustesse Spearman / Jaccard |
|---|---|---|---|---|---|---|---|
| Isolation Forest (100, 1 024, 100 %) | 0,507 ± 0,005 | 0,41 | 0,02 | 0,49 | 0,32 | 0,98 / 0,77 | 1,00 / 0,91 |
| LSTM (128, 3e-3) | 0,599 ± 0,018 | 0,39 | 0,25 | 0,61 | 0,45 | 0,96 / 0,32 | 0,97 / 0,58 |
| LSTM multimodal (64) | 0,583 ± 0,032 | 0,39 | 0,25 | 0,57 | 0,45 | 0,95 / 0,24 | 0,97 / 0,54 |
| **Attention (64, 3e-4)** | **0,683 ± 0,016** | **0,51** | **0,58** | **0,78** | 0,28 | 0,88 / 0,59 | 0,98 / 0,91 |

- L'attention reste seule dans l'erreur-type de la meilleure AP ; aucun finaliste n'est
  instable ni fragile.
- **La taille 128 et le débruitage n'apportent rien de décisif** : un LSTM 128 et une attention
  128 débruitée passent en finale, mais restent derrière l'attention 64 sans bruit. La règle
  « le plus simple dans l'erreur-type » garde le petit modèle.
- **Robustesse** : les alertes du top 1 % de l'attention restent à 91 % les mêmes sur la copie
  dégradée, contre 58 % pour le LSTM. C'est l'argument qui manquait à l'ADR-0006 pour la
  production.
- **Météo** : ratio d'alertes gros temps / calme de 1,05 pour l'attention (0,88 après
  croisement) ; le multimodal ne fait toujours pas mieux que l'AIS seul.

### Effet du nettoyage

Les AP sont plus basses que dans l'ADR-0006 (attention 0,705 → 0,683, forêt 0,616 → 0,507).
Les deux séries ne se comparent pas directement : le jeu de test est lui aussi nettoyé, et le
plafond à 80 nœuds écrase une partie des pics de vitesse et des sauts de position injectés,
qui dépassaient souvent cette valeur. La référence sur données brutes avec la même grille
(`cli evaluate-models --raw`) mesure l'effet propre du nettoyage :

| Meilleure configuration, données brutes | AP | Rappel à 1 % | Arrêt brutal | Manœuvre | Coupure AIS | Stabilité Spearman / Jaccard | Robustesse Spearman / Jaccard |
|---|---|---|---|---|---|---|---|
| Isolation Forest (100, 512, 100 %) | 0,616 ± 0,009 | 0,56 | 0,02 | 0,87 | 0,49 | 0,98 / 0,84 | 1,00 / 0,94 |
| LSTM (128, 3e-3) | 0,683 ± 0,013 | 0,54 | 0,27 | 0,83 | 0,56 | 0,96 / 0,31 | 0,98 / 0,60 |
| LSTM multimodal (32, 3e-3) | 0,689 ± 0,014 | 0,57 | 0,27 | 0,82 | 0,54 | 0,96 / 0,24 | 0,98 / 0,59 |
| Attention (128, 1e-3, bruit 0,1) | 0,729 ± 0,015 | 0,65 | 0,71 | 1,00 | 0,24 | 0,86 / 0,37 | 0,97 / 0,71 |

Sur ces chiffres, les modèles bruts semblent meilleurs. **Ce banc ne peut pas trancher entre
brut et nettoyé**, pour deux biais du test lui-même, trouvés en lisant ces résultats :

- **Manœuvres injectées à l'arrêt** (corrigé). L'évaluation écrivait la manœuvre brusque dans
  la dernière heure de fenêtres tirées au hasard, dont 66 % à l'arrêt. Côté nettoyé, la
  correction « à l'arrêt » remet les changements de cap à 0 : deux manœuvres sur trois étaient
  effacées avant d'atteindre le modèle. Une manœuvre d'un navire immobile n'existe pas ; elle
  n'est plus injectée que dans les heures en route (`evaluation.inject`, comme l'arrêt brutal
  qui ne vise que les fenêtres en route). Les chiffres des deux tableaux datent d'avant ce
  correctif.
- **Niveaux d'injection pris sur les heures brutes** (non corrigé). Les pics de vitesse et les
  sauts de position sont injectés à 1,5 à 3 fois le centile 99,5 des heures d'entraînement
  brutes. 7,1 % de ces heures dépassent 80 nœuds de vitesse calculée, donc ce centile aussi :
  côté nettoyé, le plafond ramène l'anomalie injectée à 80 nœuds, au niveau des erreurs de
  récepteur déjà plafonnées. Ces anomalies synthétiques ressemblent précisément à ce que le
  nettoyage neutralise : le banc pénalise le nettoyage par construction.

Ce que le banc mesure quand même, parce que le biais n'y joue pas, va dans le sens du
nettoyage : à configuration comparable, **les alertes des modèles nettoyés sont plus stables
et plus robustes**. Le top 1 % de l'attention nettoyée reste à 59 % le même d'une graine à
l'autre (37 % en brut) et à 91 % sur la copie dégradée (71 % en brut).

**Décision maintenue : en production, les modèles nettoyés** (`v3` / `v5`). Un modèle brut
apprend les erreurs de récepteur comme un comportement normal, ou les remonte comme alertes :
c'est le bruit que la catégorie « qualité des données AIS » met déjà à part.

## Conséquences

- Tout modèle futur passe par `cli explore` puis l'entraînement nettoyé ; changer une règle de
  nettoyage = nouvelle `CLEANING_VERSION`, nouvel entraînement, nouvelle épingle.
- La notation applique les corrections du modèle épinglé : renoter l'historique (`rescore`)
  après chaque changement de version.
- La sélection dure ~8 h sur le poste (contre ~2 h) à cause des modèles de taille 128 ; elle
  ne tient pas en mémoire à côté d'un entraînement de séquences (12 Go) ni d'un `rescore` :
  les lancer l'un après l'autre.
- Historique renoté avec `v3` / `v5` le 2026-12-15 : 710 jours (2025-01-01 → 2026-12-11), profil
  de risque recalculé (14 836 navires).
- **Suites** : comparer brut et nettoyé sur les alertes réelles plutôt que sur des anomalies
  injectées (part du top 1 % due à la qualité des données : heures signalées, vitesses
  calculées > 80 nœuds, bruit à l'arrêt ; revue manuelle d'un échantillon) ; injecter les
  pics de vitesse et les sauts à des niveaux physiquement plausibles (40 à 60 nœuds) plutôt
  qu'au centile des heures brutes, puis refaire la sélection.
