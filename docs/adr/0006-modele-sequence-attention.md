# ADR-0006 — Choix du modèle de détection d'anomalies (Gold ML DMA)

- **Statut** : adopté
- **Date** : 2026-12-13
- **Lié à** : runbook [Gold ML DMA](../runbooks/gold-ml-dma.md) (section « Régler et choisir un
  modèle sans vérité terrain »), rapport `ml_artifacts/danish_waters/reports/model-selection/`

## Contexte

Le Gold ML note chaque heure de chaque navire des eaux danoises (historique DMA depuis 2025)
avec deux modèles épinglés : une Isolation Forest (l'heure seule) et un autoencodeur de
séquences (les 24 h qui précèdent). Il fallait choisir l'architecture du second, et décider si
la météo entre dans le modèle (multimodal) ou sert à expliquer ses alertes après coup.

Contraintes :

- **Aucune vérité terrain** : pas d'anomalies étiquetées. Le choix ne peut pas reposer sur une
  précision mesurée sur des cas réels.
- **La météo est un contexte, pas une anomalie** : un changement de cap ou de vitesse par gros
  temps peut être légitime. Il doit rester visible, marqué « expliqué par la météo ».
- **Exploitation sur un poste** (VM de 12 Go) : entraînement et notation quotidienne doivent
  tenir en mémoire et en quelques minutes par jour.

## Options

| Famille | Entrées | Hyperparamètres réglés |
|---|---|---|
| Isolation Forest | AIS de l'heure | arbres 100/300, échantillon 256/512/1 024, variables 50/70/100 % |
| LSTM-autoencodeur | AIS des 24 h | taille cachée 16/32/64, taux d'apprentissage 1e-3/3e-3 |
| LSTM multimodal | AIS + météo des 24 h (AIS reconstruit) | idem |
| Encodeur à attention | AIS des 24 h | taille cachée 32/64, taux d'apprentissage 3e-4/1e-3 |

Les réseaux sont entraînés avec Adam, l'écrêtage du gradient et l'arrêt anticipé (10 passes au
plus, 2 passes sans progrès).

## Méthode (`cli evaluate-models`)

1. Validation croisée temporelle à fenêtre croissante, 4 plis (2025-09-16 → 2026-05-31) ; la
   période de test n'est jamais lue.
2. Réglage par *successive halving* : les 34 configurations sur le dernier pli, les 2
   meilleures de chaque famille sur tous les plis.
3. Anomalies injectées dans 10 % des fenêtres, au 99,5e centile : pic de vitesse, saut de
   position, coupure AIS, manœuvre brusque, arrêt brutal en pleine route. Mesures : AUC,
   précision moyenne (AP), rappel à 1 % de fausses alertes.
4. Météo : taux d'alerte par gros temps rapporté au calme, avant et après le croisement.
5. Stabilité : réentraînement avec une autre graine (Spearman, Jaccard du top 1 %).

Règle fixée avant les résultats : parmi les modèles stables (Spearman ≥ 0,8) dont l'AP est à
moins d'une erreur-type de la meilleure, le plus simple.

## Résultats (2026-12-13)

| Meilleure configuration | AP | Rappel à 1 % | Arrêt brutal (AP) | Coupure AIS (AP) | Gros temps / calme, brut → croisé | Spearman / Jaccard |
|---|---|---|---|---|---|---|
| Isolation Forest (100 arbres, 512, 70 %) | 0,616 ± 0,009 | 0,56 | 0,02 | 0,49 | 1,32 → 1,13 | 0,98 / 0,84 |
| LSTM (64, 3e-3) | 0,682 ± 0,012 | 0,56 | 0,27 | 0,53 | 0,65 → 0,35 | 0,95 / 0,27 |
| LSTM multimodal (64, 3e-3) | 0,668 ± 0,014 | 0,53 | 0,24 | 0,53 | 0,71 → 0,35 | 0,96 / 0,30 |
| **Attention (64, 1e-3)** | **0,705 ± 0,013** | **0,59** | **0,50** | 0,32 | 1,01 → 0,72 | 0,90 / 0,58 |

## Décision

1. **Le modèle de séquences est l'encodeur à attention** (taille cachée 64, taux
   d'apprentissage 1e-3), version `v4` de `sequence`, épinglée par `DMA_SEQUENCE_VERSION`. Il
   est le seul dans l'erreur-type de la meilleure AP, il est stable, et il voit deux fois mieux
   que le LSTM l'arrêt brutal, l'anomalie que seul un modèle de séquences peut voir.
2. **L'Isolation Forest reste en place** (`v2`, 300 arbres) à côté : 100 arbres font jeu égal,
   l'écart est dans le bruit. Les deux scores restent des colonnes séparées.
3. **La météo n'entre pas dans le modèle.** Le multimodal fait jeu égal avec l'AIS seul, et le
   croisement après coup donne le même ratio gros temps / calme. Les alertes menées par une
   manœuvre par gros temps (au-delà du 95e centile du vent, des rafales, des vagues ou de la
   houle) sont marquées `*_weather_explained`, gardées et affichées, jamais supprimées.

## Conséquences

- La notation des séquences passe les fenêtres par lots (`SCORING_CHUNK`) : l'attention
  dépassait la mémoire sur une période complète.
- Les coupures AIS, moins bien vues par l'attention, restent couvertes par les événements
  « coupures » calculés par règles.
- Les réseaux ont presque tous fait les 10 passes et 64 est le bord de la grille : une grille
  plus longue ou plus large peut encore gagner. Toute nouvelle architecture passe par la même
  comparaison avant d'être épinglée.
- Les anomalies injectées sont celles qu'on sait décrire. Un bon score sur elles ne garantit
  pas la détection de comportements inconnus. Les alertes restent des indicateurs, jamais des
  preuves.
